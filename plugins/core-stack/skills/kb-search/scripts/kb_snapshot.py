"""Append-only Wiki snapshots. The head selects a recovery point, not the live Wiki."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET
import argparse,hashlib,io,json,os,re,shutil,sqlite3,sys,tempfile,time,zipfile
sys.path.insert(0,str(Path(__file__).resolve().parent))
import kb_cloud as cloud
import kb_restore as original
import kb_catalog as catalog
import kb_search as kb

SCHEMA='wiki-history/1'
MAX=14*1024*1024
SHA=re.compile('[0-9a-f]{64}')
NODE=re.compile('[A-Za-z0-9_-]{1,128}')
def require(value,why):
    if not value:raise ValueError(why)
def checksum(b):
    return hashlib.sha256(b).hexdigest()
def encode(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
def fingerprint(v):
    return checksum(encode(v))
def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')
def bundle(name,b):
    s=io.BytesIO()
    with zipfile.ZipFile(s,'w') as z:
        h=zipfile.ZipInfo(name,date_time=(2026,1,1,0,0,0))
        h.compress_type=zipfile.ZIP_DEFLATED
        z.writestr(h,b,compresslevel=6)
    return s.getvalue()
def unpack(raw,sha,name,limit):
    require(SHA.fullmatch(sha) and checksum(raw)==sha,'bad package digest')
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        require(z.namelist()==[name] and z.getinfo(name).file_size<=limit,'unexpected archive')
        return z.read(name)
def scope(src):
    return fingerprint([src['snapshots']['url'],src['roots'],src.get('recovery',{}).get('sha256')])
def version_name(sha):
    require(SHA.fullmatch(sha),'invalid version digest')
    return 'kb8-'+sha+'.zip'
def pointer(xml):
    tree=ET.fromstring('<root>'+xml+'</root>')
    matches=[p for p in tree if p.tag=='p' and ''.join(p.itertext()).startswith('恢复指针')]
    require(len(matches)==1 and matches[0].get('id'),'ambiguous control block')
    el=matches[0];s=' '.join(''.join(el.itertext()).split())
    if s=='恢复指针 未初始化':return (0,None,None,el.get('id'))
    m=re.fullmatch(r'恢复指针 V(\d+) · 最新 ([a-f0-9]{64}) · 默认 (跟随最新|[a-f0-9]{64})',s)
    require(m,'unrecognized control record')
    return (int(m[1]),m[2],None if m[3]=='跟随最新' else m[3],el.get('id'))


class Remote:
    def __init__(self,src,work,write=False):
        self.src=src; self.work=Path(work);self.work.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.url=src['snapshots']['url'];self.space=str(src['snapshots']['space_id'])
        self.writable=write and src['snapshots'].get('enabled') is True
        require(self.space in {s['id'] for s in src['spaces']} and self.url not in src['roots'].values(),'invalid scope')
        n=cloud.node(src,self.url,self.space)
        require(n['obj_type']=='docx','not a snapshot control document')
        self.token=n['node_token'];self.obj=n['obj_token']
        require(self.url.rsplit('/',1)[0] in {u.rsplit('/',1)[0] for u in src['roots'].values()},'mismatched tenant')
        if write:
            require(self.writable,'publishing is not enabled')
            self.guard()
        self.files=self.listing()
    def guard(self):
        info=cloud.get(self.src,'wiki','+space-list','--page-all')
        own=[s for s in info['spaces'] if str(s['space_id'])==self.space]
        require(len(own)==1 and own[0].get('visibility')=='private' and own[0].get('open_sharing')=='closed',
                'snapshot publishing requires the configured private space')
        n=cloud.node(self.src,self.url,self.space)
        require(n['obj_token']==self.obj,'snapshot control document changed')
        # Never recursively back up the backup store.
        for _ in range(32):
            parent=n.get('parent_node_token')
            if not parent:return
            path=self.url.rsplit('/',1)[0]+'/'+parent
            require(path not in self.src['roots'].values(),'control page lies within a source root')
            n=cloud.node(self.src,path,self.space)
        raise ValueError('ancestry not verifiable')
    def listing(self):
        result=cloud.get(self.src,'wiki','+node-list','--space-id',self.space,
                         '--parent-node-token',self.token,'--page-all','--page-limit','0')
        require(result.get('has_more') is False and isinstance(result.get('nodes'),list),'incomplete snapshot listing')
        files={}
        for n in result['nodes']:
            if not re.fullmatch(r'kb8-[0-9a-f]{64}\.zip',n['title']):continue
            require(n['title'] not in files and n.get('node_type')=='origin' and n.get('obj_type')=='file'
                    and str(n['space_id'])==self.space and n.get('parent_node_token')==self.token,
                    'foreign or duplicate package')
            files[n['title']]=n['node_token']
        return files
    def head(self):
        d=cloud.get(self.src,'docs','+fetch','--doc',self.url,'--detail','with-ids','--doc-format','xml')['document']
        require(d['document_id']==self.obj,'control page moved')
        seq,tip,pin,block=pointer(d['content'])
        return dict(seq=seq,tip=tip,pin=pin,block=block,revision=str(d['revision_id']))
    def command(self,*args):
        require(self.writable,'read only')
        kb.call_lark(self.src,*args,'--dry-run',cwd=self.work,timeout=100)
        return kb.call_lark(self.src,*args,cwd=self.work,timeout=190)
    def get(self,sha):
        name=version_name(sha)
        require(name in self.files,'required snapshot package missing')
        path=original.getfile(self.src,self.work,sha,['drive','+download','--wiki-token',self.files[name]])
        return path.read_bytes()
    def put(self,raw):
        sha=checksum(raw); name=version_name(sha)
        require(len(raw)<=MAX,'package too large')
        if name not in self.files:
            with (self.work/name).open('xb') as f:f.write(raw)
            self.command('drive','+upload','--wiki-token',self.token,'--file','./'+name,'--name',name)
            for w in (1,3,6):
                time.sleep(w);self.files=self.listing()
                if name in self.files:break
        require(self.get(sha)==raw,'cloud write did not verify')
        return sha
    def select(self,old,seq,tip,pin):
        require(self.writable and self.head()==old,'concurrent head change')
        require(SHA.fullmatch(tip) and (pin is None or SHA.fullmatch(pin)),'invalid target')
        self.guard()
        label='恢复指针 V%05d · 最新 %s · 默认 %s'%(seq,tip,pin or '跟随最新')
        result=self.command('docs','+update','--doc',self.url,'--doc-format','xml','--command','block_replace',
                       '--block-id',old['block'],'--revision-id',old['revision'],'--content','<p>'+label+'</p>')
        new=self.head()
        require(not result.get('warnings') and (new['seq'],new['tip'],new['pin'])==(seq,tip,pin),'head verification failed')
        return new


def check_record(src,key,item):
    require(catalog.valid_url(key) and key==item['url'] and item['root'] in src['roots'],'invalid root or URL')
    require(key.rsplit('/',1)[0]==src['roots'][item['root']].rsplit('/',1)[0],'foreign host')
    require(str(item['space_id'])==str(src['snapshots']['space_id']) and NODE.fullmatch(item['node'])
            and item['node']==key.rsplit('/',1)[1] and NODE.fullmatch(item['parent']),'invalid origin')
    require(item['kind'] in ('docx','file') and str(item['revision']).isdigit(),'unsupported type')
    if item['kind']=='docx':
        require(checksum(item['xml'].encode())==item['xml_sha'],'XML integrity failure')
        require(not re.search(r'<!DOCTYPE|<!ENTITY',item['xml'],re.I),'not a document fragment')
        ET.fromstring('<r>'+item['xml']+'</r>')
    for x in item.get('assets',[]):require(SHA.fullmatch(x['sha']),'invalid asset address')


def history(remote,old=None):
    old=old or remote.head()
    tip=old['tip'];seq=old['seq'];seen=set();steps=[]
    while tip:
        require(tip not in seen and len(steps)<2048,'version cycle or chain limit')
        seen.add(tip)
        info=json.loads(unpack(remote.get(tip),tip,'commit.json',128*1024*1024))
        require(info.get('schema')==SCHEMA and info['scope']==scope(remote.src)
                and info['seq']==seq and seq>0,'invalid parent or snapshot scope')
        for k,v in info['changes'].items():check_record(remote.src,k,v)
        steps.append((tip,info));tip=info['parent'];seq-=1
    require(seq==0 and (not old['pin'] or old['pin'] in seen),'broken version chain')
    anchor=remote.src['snapshots'].get('base_sha256')
    if anchor:require(steps and steps[-1][0]==anchor,'untrusted baseline')
    return list(reversed(steps))


def fold(steps,version=None):
    pages={};objects={}
    for ident,c in steps:
        for k in c['retire']:pages.pop(k,None)
        pages.update(c['changes'])
        for h,v in c['objects'].items():
            require(SHA.fullmatch(h) and h not in objects,'invalid or duplicate object')
            objects[h]=v
        require(all(i['sha'] in objects for p in pages.values() for i in p['assets']),'missing asset reference')
        require(c['state']==state_hash(pages,objects),'materialized state differs')
        if ident==version:return pages,objects
    require(not version,'unknown recovery version')
    return pages,objects


def state_hash(pages,objects):
    return fingerprint([sorted((k,fingerprint(v)) for k,v in pages.items()),objects])


def base_objects(remote):
    if not remote.src.get('recovery'):return {}
    _,spec=original.manifest(remote.src,remote.work)
    index={}
    for k,(h,size,kind) in sorted(spec['items'].items()):
        index.setdefault(h,dict(type='source',key=k,size=size))
    for item in spec['packages']:
        index.setdefault(item['sha'],dict(type='package',size=item['size']))
    return index


def read_binary(src,work,token,kind):
    require(NODE.fullmatch(token),'invalid attachment')
    args=['docs','+media-download','--token',token] if kind=='media' else ['drive','+download','--wiki-token',token]
    dest=work/('asset-'+os.urandom(10).hex()+'.bin')
    kb.call_lark(src,*args,'--output','./'+dest.name,cwd=work,timeout=180)
    require(dest.is_file() and 0<dest.stat().st_size<=256*1024**2,'bad asset size')
    return dest.read_bytes()


def materialize(record,reader,previous=None):
    item={key:record[key] for key in ('url','root','space_id','parent','node','kind','title','obj')}
    item.update(revision=str(record.get('revision',0)),assets=[])
    assets={}
    if record['kind']=='docx':
        require(not re.search(r'(?i)(?:sk-|ghp_|AKIA|hf_)[a-z0-9_-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY|bearer\s+[a-z0-9_-]{25,}',record['xml']),
                'potential secret needs human review')
        item['xml']=record['xml']
        item['xml_sha']=checksum(record['xml'].encode())
        refs=cloud.metadata(record)['assets']
        for block in ET.fromstring('<r>'+item['xml']+'</r>').iter('file'):
            if block.get('token') and block.find('.//source') is None:
                refs.append(dict(media=block.get('token'),kind='source',name=block.get('name','')))
    elif record['kind']=='file':
        refs=[dict(media=record['node'],name=record['title'],kind='file')]
    else:raise ValueError('unsupported object in snapshot')
    for ref in refs:
        kind='file' if ref['kind']=='file' else 'media'
        raw=reader(ref['media'],kind);h=checksum(raw)
        assets[h]=raw
        item['assets'].append(dict(sha=h,kind=ref['kind'],name=ref['name']))
    return item,assets


def commit(remote,records,reader,retire=(),first=False):
    old=remote.head()
    steps=history(remote,old)
    if first:require(not steps,'base already exists')
    else:require(steps,'initialize snapshot first')
    require(len(steps)<2048,'active chain full; seal a new baseline before further publications')
    pages,objs=fold(steps)
    changed={};fresh={};deleted={};lookup=None
    for record in records:
        url=record['url'];prev=pages.get(url)
        if prev and prev['kind']=='docx' and int(record['revision'])<int(prev['revision']):
            raise ValueError('refusing stale update')
        if prev and record['kind']=='docx' and prev['revision']==str(record['revision']) and prev['parent']==record['parent'] and prev['title']==record['title']:
            require(prev['xml_sha']==checksum(record['xml'].encode()),'same revision has a different body')
            continue
        item,assets=materialize(record,reader,prev)
        check_record(remote.src,url,item)
        if item==prev:continue
        require(url not in changed,'duplicate revision in batch')
        for h,raw in assets.items():
            if h in objs or h in fresh:continue
            if lookup is None:lookup=base_objects(remote)
            if h in lookup:
                require(lookup[h]['size']==len(raw),'source asset size mismatch')
                fresh[h]=lookup[h]
            else:
                parts=[]
                for i in range(0,len(raw),MAX-1024*1024):
                    parts.append(remote.put(bundle('content.bin',raw[i:i+MAX-1024*1024])))
                require(parts,'empty object')
                fresh[h]=dict(type='chunks',parts=parts,size=len(raw))
        changed[url]=item
    for url,revision in retire:
        if url not in pages:continue
        require(url not in changed and int(revision)>=int(pages[url]['revision']),'conflicting retirement')
        deleted[url]=str(revision)
    if not changed and not deleted:return dict(changed=0,tip=old['tip'],seq=old['seq'],objects=0)
    require(not first or changed,'empty baseline')
    pages.update(changed);objs.update(fresh)
    for key in deleted:pages.pop(key)
    info=dict(schema=SCHEMA,seq=old['seq']+1,parent=old['tip'],created=now(),scope=scope(remote.src),
              changes=changed,retire=deleted,objects=fresh,state=state_hash(pages,objs))
    raw=bundle('commit.json',encode(info))
    sha=remote.put(raw)
    test=json.loads(unpack(remote.get(sha),sha,'commit.json',128*1024*1024))
    require(test==info,'manifest failed readback')
    fold(steps+[(sha,test)],sha)
    selected=remote.select(old,info['seq'],sha,old['pin'])
    return dict(seq=info['seq'],tip=sha,pin=selected['pin'],parent=old['tip'],changed=len(changed),retired=len(deleted),
                objects=len(fresh),bytes=len(raw),total=len(pages),time=info['created'])


def log(remote):
    state=remote.head()
    return dict(tip=state['tip'],selected=state['pin'] or state['tip'],pinned=state['pin'] is not None,
                versions=[dict(seq=r['seq'],id=h,parent=r['parent'],created=r['created'],
                    changed=len(r['changes']),retired=len(r['retire']),objects=len(r['objects']))
                    for h,r in history(remote,state)])


def resolve(steps,version):
    if version=='latest':return steps[-1][0]
    matches=[sha for sha,record in steps if sha==version or str(record['seq'])==str(version)]
    require(len(matches)==1,'select one existing sequence or full checksum')
    return matches[0]


def choose(remote,version):
    old=remote.head();steps=history(remote,old)
    require(steps,'no versions')
    target=resolve(steps,version)
    pages,objects=fold(steps,target)
    for h in {a['sha'] for p in pages.values() for a in p['assets']}:
        o=objects[h]
        for chunk in o.get('parts',[]):
            unpack(remote.get(chunk),chunk,'content.bin',MAX)
    if remote.src.get('recovery'):original.manifest(remote.src,remote.work)
    pin=None if version=='latest' else target
    if pin!=old['pin']:remote.select(old,old['seq'],old['tip'],pin)
    return dict(selected=target,tip=old['tip'],pinned=pin is not None,pages=len(pages))


def fetch_changed(src,url,sid,root):
    import kb_scopes
    require(root in src['roots'] and sid==str(src['snapshots']['space_id']),'outside configured scope')
    n=kb_scopes.live_scope(dict(src,root_alias=root),url,sid,kinds=('docx','file'))
    item=dict(root=root,url=url,space_id=sid,node=n['node_token'],obj=n['obj_token'],kind=n['obj_type'],
              parent=n['parent_node_token'],title=n['title'])
    return cloud.load(src,item) if n['obj_type']=='docx' else dict(item,revision='0')


def enqueue(db,src,record,known_scope=None):
    # Called inside the same write transaction as the corresponding index change.
    if not (src or {}).get('snapshots',{}).get('enabled'):return
    cfg=src['snapshots'];url=record['url']
    if url==cfg['url'] or str(record['space_id'])!=str(cfg['space_id']):return
    root=known_scope
    if not root or root not in src.get('roots',{}):return
    db.execute("""CREATE TABLE IF NOT EXISTS snapshot_queue(url TEXT PRIMARY KEY,space TEXT,root TEXT,
             revision INTEGER NOT NULL,deleted INTEGER NOT NULL,attempts INTEGER DEFAULT 0,problem TEXT)""")
    db.execute("""INSERT INTO snapshot_queue(url,space,root,revision,deleted) VALUES(?,?,?,?,?)
                  ON CONFLICT(url) DO UPDATE SET root=excluded.root,revision=excluded.revision,
                  deleted=excluded.deleted,attempts=0,problem=NULL WHERE excluded.revision>=snapshot_queue.revision""",
               (url,str(record['space_id']),root,int(record['revision']),int(bool(record.get('deleted')))))


def pending(src,limit=20):
    path=Path(src['catalog']).expanduser().resolve()
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='snapshot_queue'").fetchone():return []
        return [dict(r) for r in db.execute("SELECT * FROM snapshot_queue ORDER BY attempts,url LIMIT ?",(limit,))]


def flush(src,limit=20):
    if not src.get('snapshots',{}).get('enabled'):return dict(disabled=True)
    todo=pending(src,limit)
    if not todo:return dict(changed=0,pending=0)
    import kb_delta
    change=[];retire=[];ready=[]
    def failure(batch,err):
        with closing(kb_delta.connect(src['catalog'])) as db,db:
            for row in batch:
                db.execute("UPDATE snapshot_queue SET attempts=attempts+1,problem=? WHERE url=? AND revision=?",
                           (type(err).__name__,row['url'],row['revision']))
    for r in todo:
        try:
            if r['deleted']:retire.append((r['url'],r['revision']))
            else:
                item=fetch_changed(src,r['url'],r['space'],r['root'])
                require(item['kind']=='file' or int(item['revision'])==r['revision'],'page changed after indexing; refresh first')
                change.append(item)
            ready.append(r)
        except Exception as err:failure([r],err)
    result=dict(changed=0)
    if ready:
        try:
            with tempfile.TemporaryDirectory() as tmp:
                repo=Remote(src,tmp,True)
                result=commit(repo,change,lambda token,kind:read_binary(src,repo.work,token,kind),retire)
            with closing(kb_delta.connect(src['catalog'])) as db,db:
                db.executemany('DELETE FROM snapshot_queue WHERE url=? AND revision=? AND deleted=?',
                               [(x['url'],x['revision'],x['deleted']) for x in ready])
        except Exception as err:
            failure(ready,err)
            result=dict(error=type(err).__name__,changed=0)
    result['pending']=len(pending(src,-1))
    return result


def restore_object(store,meta,h,dest):
    kind=meta['type']
    if kind=='source':
        path=original.member(dest,meta['key'])
    else:
        assetdir=dest/'wiki-current'/'assets'
        assetdir.mkdir(parents=True,exist_ok=True)
        path=assetdir/h
        if kind=='package':
            source=dest.with_name(dest.name+'.packages')/(h+'.zip')
            require(source.is_file() and not source.is_symlink(),'unavailable source archive')
            shutil.copyfile(source,path)
        elif kind=='chunks':
            require(len(meta['parts'])<=32,'unexpected attachment extent')
            with path.open('xb') as f:
                for obj in meta['parts']:
                    f.write(unpack(store.get(obj),obj,'content.bin',MAX))
        else:raise ValueError('invalid object origin')
    require(path.is_file() and path.stat().st_size==meta['size'] and checksum(path.read_bytes())==h,
            'restored object does not match')
    return path.relative_to(dest).as_posix()


def preview(xml):
    """Convenience reading copy. XML is canonical, including code, tables and formulas."""
    elem=ET.fromstring('<r>'+re.sub(r'<br\s*/>', '\n',xml)+'</r>')
    lines=[]
    for block in elem:
        value=''.join(block.itertext())
        if block.tag=='table':
            for row in block.iter('tr'):
                lines.append(' | '.join(''.join(c.itertext()).strip() for c in row))
        elif block.tag=='pre':lines.extend(['~~~',value,'~~~'])
        elif block.tag=='title':lines.append('# '+value)
        elif re.fullmatch('h[1-9]',block.tag):lines.append('#'*min(int(block.tag[1])+1,6)+' '+value)
        elif value.strip():lines.append(value)
        lines.append('')
    return '\n'.join(lines)


def restore(src,dest,version=None,*,reader=None):
    """Use either a live store or a self-contained reader with the same verified format."""
    dest=Path(dest).absolute()
    require(not dest.exists() and not dest.is_symlink(),'new output directory required')
    dest.parent.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        work=Path(tmp)
        store=Remote(src,work/'chain') if reader is None else reader
        head=store.head();steps=history(store,head)
        require(steps,'empty snapshot store')
        vid=resolve(steps,version) if version else head['pin'] or head['tip']
        pages,objects=fold(steps,vid)
        output=work/'result'
        if src.get('recovery'):
            restored=original.restore(src,output) if reader is None else reader.sources(output)
        else:
            output.mkdir();restored={'items':0,'redacted':0}
        view=output/'wiki-current'
        view.mkdir()
        refs={x['sha'] for p in pages.values() for x in p['assets']}
        local={h:restore_object(store,objects[h],h,output) for h in sorted(refs)}
        locator={};toc=['# Recovered Wiki', '', 'Version '+vid, '']
        doc_count=0;asset_count=0
        for url,page in sorted(pages.items()):
            dirname=view/'pages'/page['node']
            dirname.mkdir(parents=True)
            if page['kind']=='docx':
                xml=page['xml']
                (dirname/'document.xml').write_bytes(xml.encode())
                require(checksum((dirname/'document.xml').read_bytes())==page['xml_sha'],'invalid recovered page')
                (dirname/'reading.md').write_bytes(preview(xml).encode())
                doc_count+=1
            info={k:v for k,v in page.items() if k not in ('xml','assets')}
            info['assets']=[dict(asset,path=local[asset['sha']]) for asset in page['assets']]
            asset_count+=len(info['assets'])
            (dirname/'page.json').write_bytes(encode(info))
            locator[url]=info
            link='reading.md' if page['kind']=='docx' else 'page.json'
            toc.append('- ['+page['root']+' · '+page['title'].replace(']','）')+'](pages/'+page['node']+'/'+link+')')
        (view/'index.md').write_bytes('\n'.join(toc).encode())
        result=dict(version=vid,seq=next(c['seq'] for d,c in steps if d==vid),
                    original=restored['items'],redacted=restored['redacted'],pages=len(pages),documents=doc_count,
                    assets=asset_count,distinct_assets=len(refs),checksum=state_hash(pages,objects))
        (view/'inventory.json').write_bytes(encode(dict(summary=result,pages=locator)))
        require(not dest.exists() and not dest.is_symlink(),'output changed')
        output.rename(dest)
        return result


def initialize(src):
    """Explicit one-time baseline from live scoped roots."""
    with tempfile.TemporaryDirectory() as tmp:
        remote=Remote(src,tmp,True)
        require(not remote.head()['tip'],'already initialized')
        def entries():
            for entry in cloud.discover(src):
                yield cloud.load(src,entry) if entry['kind']=='docx' else entry
        return commit(remote,entries(),lambda t,k:read_binary(src,remote.work,t,k),first=True)


def reconcile(src):
    """Explicit catch-up for large external batches, including standalone files."""
    import kb_delta
    ids=[e['id'] for e in src['spaces']]
    with tempfile.TemporaryDirectory() as td:
        repo=Remote(src,td,True)
        pages,_=fold(history(repo))
        listing=cloud.discover(src,workers=2)
        seen=set()
        def read(row):
            return cloud.load(src,row) if row['kind']=='docx' else row
        with ThreadPoolExecutor(max_workers=2) as pool:
            for start in range(0,len(listing),20):
                batch=list(pool.map(read,listing[start:start+20]))
                changed=[]
                for r in batch:
                    key=r['url'];seen.add(key);old=pages.get(key)
                    if r['kind']=='file':
                        with closing(kb_delta.connect(src['catalog'])) as db,db:
                            enqueue(db,src,dict(r,revision=0),r['root'])
                        continue
                    if (not old or str(r['revision'])!=str(old['revision'])
                            or old['parent']!=r['parent'] or old['title']!=r['title']):
                        changed.append(dict(r,refresh_context=True))
                    elif old['xml_sha']!=checksum(r['xml'].encode()):
                        raise ValueError('same revision changed; inspect before publishing')
                if changed:kb_delta.apply(changed,src['catalog'],ids,source=src)
    rounds=[]
    while pending(src):
        outcome=flush(src)
        rounds.append(outcome)
        if outcome.get('error') or any(e['attempts'] for e in pending(src)):break
    return dict(nodes=len(seen),missing=sorted(set(pages)-seen),pending=len(pending(src,-1)),batches=rounds)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',type=Path,default=kb.CONFIG)
    p.add_argument('--source',required=True)
    sub=p.add_subparsers(dest='cmd',required=True)
    for cmd in ('list','pending','retry','init','reconcile'):sub.add_parser(cmd)
    roll=sub.add_parser('select');roll.add_argument('target')
    read=sub.add_parser('restore');read.add_argument('--output',type=Path,required=True);read.add_argument('--version')
    args=p.parse_args()
    src=json.loads(args.config.read_text(encoding='utf-8-sig'))['sources'][args.source]
    if args.cmd=='restore':r=restore(src,args.output,args.version)
    elif args.cmd=='pending':r=pending(src,-1)
    elif args.cmd=='init':r=initialize(src)
    elif args.cmd=='reconcile':r=reconcile(src)
    elif args.cmd=='retry':r=flush(src)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            remote=Remote(src,tmp,args.cmd=='select')
            r=choose(remote,args.target) if args.cmd=='select' else log(remote)
    if args.cmd in ('init','retry','reconcile') and src.get('vault',{}).get('enabled'):
        import kb_delta
        kb_delta.with_vault(src,r)
    print(json.dumps(r,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
