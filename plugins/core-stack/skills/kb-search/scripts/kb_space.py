"""Local authenticated snapshots of one complete Wiki space, independent of subtree history."""
import argparse
import collections
from concurrent.futures import ThreadPoolExecutor,as_completed
from contextlib import closing,contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import time
from xml.etree import ElementTree as ET
import zlib

sys.path.insert(0,str(Path(__file__).resolve().parent))
import kb_catalog as cat
import kb_search as kb
import kb_vault as vault
from kb_snapshot import checksum, encode, fingerprint, now, require

NODE = re.compile(r'[A-Za-z0-9_-]{1,160}')
SCHEMA = 'space-history/1'


def binding(src):
    cfg=src['space_backup']
    sid=str(cfg['space_id'])
    site=cfg['site']
    require(sid.isdigit() and sid in {str(x['id']) for x in src['spaces']} and
            site.endswith('/wiki/') and cat.valid_url(site+'probe'),'invalid space binding')
    return dict(schema=SCHEMA,space_id=sid,site=site)


def store(src):
    cfg=src['space_backup']
    v=vault.Vault(cfg['path'],cfg['keyfile'])
    if v.head()['seq']:
        require(v.choose('latest')['origin']==binding(src),'source changed')
    return v


def call(src,*args,**kw):
    transient={'feishu_network','feishu_server','feishu_api_error','feishu_timeout',
               'feishu_rate_limit','invalid_feishu_response'}
    for attempt in range(3):
        try:
            return kb.call_lark(src,*args,**kw)
        except kb.SearchError as exc:
            if str(exc) not in transient or attempt==2:
                exc.operation='/'.join(args[:2])
                exc.attempts=attempt+1
                raise
            time.sleep((60 if str(exc)=='feishu_rate_limit' else 2)*(attempt+1))


def record(origin,n):
    sid,site=origin['space_id'],origin['site']
    shortcut=n['node_type']=='shortcut'
    require(str(n['space_id'])==sid and n['node_type'] in ('origin','shortcut') and n['obj_type'] in ('docx','file'),
            'unhandled or external Wiki node')
    token=n['node_token']
    parent=n.get('parent_node_token') or ''
    require(NODE.fullmatch(token) and NODE.fullmatch(n['obj_token']) and
            (not parent or NODE.fullmatch(parent)) and isinstance(n['title'],str),'invalid node')
    item=dict(url=site+token,space_id=sid,parent=parent,node=token,kind=n['obj_type'],
              title=n['title'],obj=n['obj_token'],edit=str(n.get('obj_edit_time') or ''))
    if shortcut:
        target=n.get('origin_node_token') or ''
        require(n['obj_type']=='docx' and str(n.get('origin_space_id'))==sid
                and NODE.fullmatch(target) and target!=token and not n.get('has_child'),
                'unsupported or external shortcut')
        item.update(kind='shortcut',target=target)
    return item


def children(src,parent):
    origin=binding(src)
    result=[]
    seen=set()
    token=''
    while True:
        d=call(src,'wiki','nodes','list','--space-id',origin['space_id'],'--page-size','50',
               *(['--parent-node-token',parent] if parent else []),
               *(['--page-token',token] if token else []),timeout=65)
        require(isinstance(d.get('items'),list) and isinstance(d.get('has_more'),bool),
                'invalid list response')
        for n in d['items']:
            item=record(origin,n)
            require(item['parent']==parent and isinstance(n.get('has_child'),bool),'tree changed during scan')
            result.append((item,n['has_child']))
        if not d['has_more']:
            break
        token=d.get('page_token')
        require(token and token not in seen,'incomplete page sequence')
        seen.add(token)
    require(result or not parent,'empty subtree, retry')
    return result


def discover(src):
    workers=min(5,max(1,int(src['space_backup'].get('workers',3))))
    result={}
    todo=['']
    with ThreadPoolExecutor(workers) as pool:
        while todo:
            batch,todo=todo,[]
            for group in pool.map(lambda p:children(src,p),batch):
                for item,more in group:
                    require(item['node'] not in result,'duplicate or moved node')
                    result[item['node']]=item
                    if more:
                        todo.append(item['node'])
    require(result,'empty tree')
    return result



def node_at(src,token):
    require(NODE.fullmatch(token),'bad lookup token')
    d=call(src,'wiki','spaces','get_node','--token',token)
    return record(binding(src),d.get('node',d))


def stamp(origin,item):
    return fingerprint([origin,item['node'],item['obj'],item['kind'],item['edit'],item['title'],item['parent']])


def staged(v,tag,read):
    """Resume only from authenticated intermediate objects tied to the same source and generation."""
    (v.root/'pending').mkdir(exist_ok=True,mode=0o700)
    key='pending/'+tag+'.bin'
    if (v.root/key).is_file():
        return v.read(key)
    data=read()
    v.write(key,data)
    return data


def load_doc(src,item):
    res=call(src,'docs','+fetch','--doc',item['url'],'--doc-format','xml','--detail','with-ids',timeout=80)
    doc=res['document']
    require(doc['document_id']==item['obj'] and str(doc['revision_id']).isdigit()
            and isinstance(doc.get('content'),str) and doc['content'].strip(),'incomplete document')
    xml=doc['content']
    require(not re.search(r'<!DOCTYPE|<!ENTITY',xml,re.I),'unsafe XML')
    ET.fromstring('<r>'+xml+'</r>')
    require(not res.get('warnings'),'document export warnings')
    return dict(xml=xml,revision=str(doc['revision_id']),warnings=[])


def cached_doc(src,v,item,force=False):
    if force or not item['edit']:
        return load_doc(src,item)
    key=stamp(binding(src),item)
    def request():
        result=load_doc(src,item)
        require(not result.get('warnings'),'document export warnings')
        return zlib.compress(encode(result),2)
    data=json.loads(zlib.decompress(staged(v,key,request)))
    if data.get('warnings'):
        raw=request()
        v.write('pending/'+key+'.bin',raw)
        data=json.loads(zlib.decompress(raw))
    return data



def references(item,xml=''):
    """A citation to another document is a link, not an instruction to leave the space."""
    if item['kind']=='file':
        return [dict(kind='file',token=item['node'],name=item['title'])]
    result=[]
    for block in ET.fromstring('<r>'+xml+'</r>').iter():
        if block.tag=='file' and block.find('.//source') is not None:
            continue
        if block.tag in ('img','source','file','whiteboard','sheet'):
            token=block.get('token') or block.get('src')
            require(token and NODE.fullmatch(token),'unsupported resource address')
            kind='source' if block.tag=='file' else block.tag
            name=block.get('name','')
            result.append(dict(kind=kind,token=token,name=name))
            if kind=='whiteboard':
                result.append(dict(kind='preview',token=token,name='board.png'))
        elif block.tag in ('synced_reference','bitable','slides','video','canvas','iframe','html5-block','unknown'):
            raise ValueError('unsupported embedded object')
    return result


def binary(src,kind,token):
    """Only a caller-selected space is crawled. All downloads run in the user's private spool."""
    import uuid,io,zipfile
    require(NODE.fullmatch(token),'invalid token')
    directory=Path.home()/'.codex/kb-vault/spool'
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    stem=uuid.uuid4().hex
    target='./'+stem
    if kind=='sheet':
        args=['drive','+export','--token',token,'--doc-type','sheet','--file-extension','xlsx',
              '--file-name',stem+'.xlsx','--output-dir','.']
    elif kind=='whiteboard':
        args=['whiteboard','+export','--whiteboard-token',token,'--output-type','raw','--output',target+'.json']
    elif kind=='file':
        args=['drive','+download','--wiki-token',token,'--output',target+'.bin']
    elif kind in ('img','source','preview'):
        args=['docs','+media-download','--token',token,'--output',target+'.bin']
        if kind=='preview':
            args+=['--type','whiteboard']
    else:
        raise ValueError('unknown asset type')
    try:
        result=call(src,*args,cwd=directory,timeout=200)
        require(result.get('ready',True) and not result.get('timed_out'),'incomplete export')
        matches=list(directory.glob(stem+'*'))
        require(len(matches)==1 and matches[0].is_file() and not matches[0].is_symlink(),'missing downloaded object')
        size=matches[0].stat().st_size
        require(0<size<=512*1024**2,'invalid object size')
        data=matches[0].read_bytes()
        if kind=='whiteboard':
            require(isinstance(json.loads(data), (dict,list)),'invalid board')
        if kind=='sheet':
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                require('xl/workbook.xml' in z.namelist() and z.testzip() is None,'invalid spreadsheet')
        return data
    finally:
        for path in directory.glob(stem+'*'):
            if path.is_file() and not path.is_symlink():
                path.unlink()


def asset_tag(src,item,ref):
    return fingerprint([binding(src),'asset',ref['kind'],ref['token'],item['obj'],item['edit']])


def board_identity(data):
    """The API returns unordered top-level nodes. Geometry, IDs and z_index remain exact."""
    obj=json.loads(data)
    nodes=obj.get('nodes')
    require(isinstance(nodes,list),'invalid board')
    ids=[node.get('id') for node in nodes]
    if all(isinstance(k,str) and k for k in ids) and len(set(ids))==len(ids):
        obj['nodes']=sorted(nodes,key=lambda x:x['id'])
    return fingerprint(obj)


def workbook_identity(data):
    """An export can repack identical members under different ZIP timestamps."""
    import io,zipfile
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        names=book.namelist()
        require(len(names)==len(set(names)) and 'xl/workbook.xml' in names,'invalid workbook')
        return fingerprint([(name,checksum(book.read(name))) for name in sorted(names)])


def save_asset(src,v,item,ref,force=False,previous=None):
    key=asset_tag(src,item,ref)
    def transfer():
        data=binary(src,ref['kind'],ref['token'])
        identity={'sheet':workbook_identity,'whiteboard':board_identity}.get(ref['kind'])
        if previous and identity and identity(data)==identity(v.get(previous['sha'])):
            return encode(dict(sha=previous['sha'],size=previous['size']))
        h=checksum(data)
        v.put(h,lambda:data)
        return encode(dict(sha=h,size=len(data)))
    saved=json.loads(transfer() if force or not item['edit'] else staged(v,key,transfer))
    require((v.root/v.name(saved['sha'])).stat().st_size==saved['size']+28,'damaged staged resource')
    return dict(ref,**saved)



def nested_images(raw):
    board=json.loads(raw)
    require(isinstance(board,dict) and isinstance(board.get('nodes'),list),'invalid whiteboard data')
    result=[]
    def visit(obj):
        if isinstance(obj,dict):
            if obj.get('type')=='image':
                token=obj.get('image',{}).get('token')
                if isinstance(token,str) and token.lstrip().startswith('<svg'):
                    return  # vector is already embedded inside the retained native node
                require(token and NODE.fullmatch(token),'invalid board image')
                result.append(dict(kind='img',token=token,name='board image'))
            for value in obj.values():
                visit(value)
        elif isinstance(obj,list):
            for value in obj:
                visit(value)
    visit(board['nodes'])
    return result



def inventory(v,release):
    require(release['origin'].get('schema')==SCHEMA,'wrong history format')
    raw=v.get(release['tip'])
    require(release['objects'].get(release['tip'])==len(raw),'invalid manifest size')
    data=json.loads(zlib.decompress(raw))
    require(data['origin']==release['origin'] and data['seq']==release['seq']
            and data['parent']==release['parent'] and release['state']==fingerprint(data['pages']),
            'manifest binding mismatch')
    # Keep the authenticated original-page layout readable by previous clients.
    # The full compressed manifest (including shortcuts) is bound to release['tip'].
    links=data.get('shortcuts',{})
    require(isinstance(links,dict) and not links.keys() & data['pages'].keys()
            and all(x['kind']=='shortcut' for x in links.values()),'bad shortcut inventory')
    pages={**data['pages'],**links}
    validate_tree(data['origin'],pages)
    return pages


def shortcut_target(records,row):
    # Never fetch a target found in untrusted content or leave the approved space.
    target=records.get(row.get('target'))
    require(target and target['kind']=='docx' and target['obj']==row['obj']
            and target['space_id']==row['space_id'] and not row['assets']
            and 'xml_sha' not in row,'missing or inconsistent shortcut target')
    return target


def validate_tree(origin,records):
    require(bool(records),'empty inventory')
    for token,row in records.items():
        require(NODE.fullmatch(token) and row['node']==token and row['url']==origin['site']+token
                and row['space_id']==origin['space_id'] and row['kind'] in ('docx','file','shortcut')
                and NODE.fullmatch(row['obj']) and str(row['revision']).isdigit(),'invalid page')
        if row['kind']=='shortcut':
            require(shortcut_target(records,row)['revision']==row['revision'],'stale shortcut')
        require(not row['parent'] or records.get(row['parent'],{}).get('kind')!='shortcut',
                'unexpected shortcut children')
        seen=set()
        while token:
            require(token not in seen and token in records,'orphan or cyclic ancestry')
            seen.add(token)
            token=records[token]['parent']


def object_set(pages):
    sizes={}
    for item in pages.values():
        refs=list(item['assets'])
        if item['kind']=='docx':
            refs.append(dict(sha=item['xml_sha'],size=item['xml_size']))
        for obj in refs:
            key=obj['sha']
            require(re.fullmatch('[a-f0-9]{64}',key) and 0<obj['size']<=512*1024**2
                    and sizes.setdefault(key,obj['size'])==obj['size'],'invalid object binding')
    return sizes


def materialize(src,v,item,previous=None,force=False,mutable=False):
    row=dict(item,revision='0',assets=[])
    xml=''
    if item['kind']=='docx':
        if mutable and previous and not force:
            doc=dict(xml=v.get(previous['xml_sha']).decode('utf8'),revision=previous['revision'])
        else:
            doc=cached_doc(src,v,item,force=force)
        require(not doc.get('warnings'),'document export warnings')
        if previous and previous['obj']==item['obj']:
            require(int(doc['revision'])>=int(previous['revision']),'stale document revision')
        xml=doc['xml']
        data=xml.encode('utf8')
        row.update(xml_sha=checksum(data),xml_size=len(data),revision=doc['revision'])
        v.put(row['xml_sha'],lambda:data)
    known={(a['kind'],a['token']):a for a in (previous or {}).get('assets',[])}
    seen={}
    def resource(ref):
        key=(ref['kind'],ref['token'])
        old=known.get(key)
        if key in seen:
            obj=seen[key]
        elif old and ref['kind'] in ('img','source'):
            obj=old
        elif old and mutable and ref['kind']=='preview' and ('whiteboard',ref['token']) in seen and (
              seen['whiteboard',ref['token']]['sha']==known.get(('whiteboard',ref['token']),{}).get('sha')):
            obj=old
        else:
            obj=save_asset(src,v,item,ref,force=force or mutable,previous=old)
        seen[key]=obj
        return dict(obj,name=ref['name'])
    for ref in references(item,xml):
        asset=resource(ref)
        row['assets'].append(asset)
        if ref['kind']=='whiteboard':
            for inner in nested_images(v.get(asset['sha'])):
                row['assets'].append(dict(resource(inner),board=asset['token']))
    return row


def roots(src,pages):
    """Tag current ancestry without trusting stale aliases in an older search index."""
    origin=binding(src)
    label=next(x['name'] for x in src['spaces'] if str(x['id'])==origin['space_id'])
    aliases={url.split('/')[-1]:name for name,url in src.get('roots',{}).items()
             if url.startswith(origin['site'])}
    require(label not in aliases.values(),'space name collides with an alias')
    result={}
    for token,row in pages.items():
        parent=row['parent']
        while parent and parent not in aliases:
            parent=pages[parent]['parent']
        result[token]=aliases.get(parent,label)
    return result


def bind_labels(src,pages):
    """Preserve revision-bound search metadata for recovery, without requiring it to exist."""
    catalog=Path(src['catalog']).expanduser().resolve()
    if not catalog.is_file():
        return
    with closing(sqlite3.connect(catalog.as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        require(db.execute('PRAGMA application_id').fetchone()[0]==0x4B425331,'bad catalog')
        tables={x[0] for x in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        if 'page_origin' in tables:
            for p in pages.values():
                p.pop('manual',None)
                p.pop('version',None)
            for url,manual,ver,rev in db.execute('SELECT url,manual,version,revision FROM page_origin'):
                page=pages.get(url.split('/')[-1])
                if page and page['url']==url and page['revision']==str(rev):
                    page['manual']=manual or ''
                    page['version']=ver or ''
        if 'title_aliases' in tables:
            for p in pages.values():
                p.pop('aliases',None)
            aliases=collections.defaultdict(set)
            for alias,url,par,title,rev in db.execute('SELECT * FROM title_aliases'):
                page=pages.get(url.split('/')[-1])
                if (page and page['url']==url and page['revision']==str(rev) and page['parent']==par
                        and cat.digest(cat.normalize(page['title'])).hex()==title):
                    aliases[page['node']].add(alias)
            for token,values in aliases.items():
                pages[token]['aliases']=sorted(values)


def verify(v,release,deep=True):
    pages=inventory(v,release)
    objects=object_set(pages)
    require(dict(objects,**{release['tip']:release['objects'][release['tip']]})==release['objects'],
            'incomplete object set')
    for key,size in objects.items():
        if deep:
            require(len(v.get(key))==size,'object read failed')
        else:
            require((v.root/v.name(key)).stat().st_size==size+28,'object missing or truncated')
    if deep:
        for page in pages.values():
            xml=v.get(page['xml_sha']).decode('utf8') if page['kind']=='docx' else ''
            expected=[]
            for ref in references(page,xml):
                expected.append(ref)
                if ref['kind']=='whiteboard':
                    board=page['assets'][len(expected)-1]
                    for inner in nested_images(v.get(board['sha'])):
                        expected.append(dict(inner,board=ref['token']))
            require(expected==[{k:x for k,x in a.items() if k not in ('sha','size')}
                               for a in page['assets']],'resource mapping mismatch')
    counts=collections.Counter(x['kind'] for p in pages.values() for x in p['assets'])
    return dict(seq=release['seq'],pages=len(pages),documents=sum(p['kind']=='docx' for p in pages.values()),
                shortcuts=sum(p['kind']=='shortcut' for p in pages.values()),
                folders=sum(not p['parent'] for p in pages.values()),resources=dict(counts),
                distinct_objects=len(objects),bytes=sum(objects.values()),state=release['state'])


def publish(src,v,previous,old,records):
    origin=binding(src)
    validate_tree(origin,records)
    diff=[t for t,p in records.items() if p!=old.get(t)]
    removed=set(old)-set(records)
    if not diff and not removed and previous and layout(src)==profile(v,previous):
        return dict(seq=previous['seq'],changed=0,removed=0,new_objects=0,new_bytes=0)
    seq=previous['seq']+1 if previous else 1
    parent=previous['tip'] if previous else None
    pages={k:p for k,p in records.items() if p['kind']!='shortcut'}
    data=dict(origin=origin,seq=seq,parent=parent,pages=pages,layout=layout(src))
    if len(pages)!=len(records):
        data['shortcuts']={k:p for k,p in records.items() if p['kind']=='shortcut'}
    raw=zlib.compress(encode(data),3)
    tip=checksum(raw)
    v.put(tip,lambda:raw)
    objects=object_set(records)
    objects[tip]=len(raw)
    record=dict(schema='knowledge-vault/1',origin=origin,seq=seq,tip=tip,parent=parent,
                created=now(),stored=now(),changed=len(diff),retired=len(removed),
                state=fingerprint(pages),objects=objects)
    new={h:n for h,n in objects.items() if h not in (previous or {}).get('objects',{})}
    for h,size in new.items():
        require(len(v.get(h))==size,'failed readback')
    verify(v,record,deep=False)
    v.publish(record)
    return dict(seq=seq,changed=len(diff),removed=len(removed),new_objects=len(new),
                new_bytes=sum(new.values()),pages=len(records))



def active(src):
    return src.get('space_backup',{}).get('enabled') is True


def tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS space_queue(
        node TEXT PRIMARY KEY,space TEXT,revision INTEGER,deleted INTEGER,ticket TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS space_watch(
        space TEXT PRIMARY KEY,checked INTEGER NOT NULL)""")


def enqueue(db,src,entry):
    """Insert the retry marker in the same transaction as the live index row."""
    if not active(src) or str(entry['space_id'])!=str(src['space_backup']['space_id']):
        return
    origin=binding(src)
    url=entry['url']
    require(url.startswith(origin['site']) and cat.valid_url(url),'unexpected space tenant')
    tables(db)
    db.execute("""INSERT INTO space_queue VALUES(?,?,?,?,?)
                  ON CONFLICT(node) DO UPDATE SET revision=excluded.revision,deleted=excluded.deleted,
                  ticket=excluded.ticket WHERE excluded.revision>=space_queue.revision""",
               (url.rsplit('/',1)[1],origin['space_id'],int(entry['revision']),
                int(bool(entry.get('deleted'))),os.urandom(12).hex()))


def db_for(src):
    path=Path(src['catalog']).expanduser().resolve()
    require(path.is_file(),'live index missing')
    db=sqlite3.connect(path.as_uri()+'?mode=rw',uri=True,timeout=18)
    db.execute('PRAGMA trusted_schema=OFF')
    if db.execute('PRAGMA application_id').fetchone()[0]!=0x4B425331:
        db.close()
        raise ValueError('unknown catalog')
    tables(db)
    db.commit()
    return db


def needs_refresh(src):
    origin=binding(src)
    with closing(db_for(src)) as db:
        t=db.execute('SELECT checked FROM space_watch WHERE space=?',(origin['space_id'],)).fetchone()
        count=db.execute('SELECT count(*) FROM space_queue WHERE space=?',(origin['space_id'],)).fetchone()[0]
    period=max(60,int(src['space_backup'].get('reconcile_seconds',21600)))
    return (not t or not 0<=time.time()-t[0]<period),count


def changes(src,old,jobs,whole,scan=None):
    """Only a confirmed tombstone retires a previously visible page."""
    tombstones={t for t,(_,deleted,_) in jobs.items() if deleted}
    require(all(int(old[t]['revision'])<=jobs[t][0] for t in tombstones if t in old),
            'old tombstone')
    found=scan if scan is not None else discover(src) if whole else {}
    if whole:
        require(not ((set(old)|set(jobs))-set(found)-tombstones),'missing nodes need visibility or removal review')
        require(not tombstones.intersection(found),'retirement conflicts with live inventory')
    else:
        for token in jobs:
            if token in tombstones:
                continue
            while token and token not in found:
                found[token]=node_at(src,token)
                require(found[token]['node']==token,'lookup returned a different node')
                token=found[token]['parent']
                # A new child can change its parent's document even when only
                # the child appeared in recent edits. Refresh through the root.
    return found,tombstones


def commit_space(src,v,previous,old,jobs,whole,scan=None,audit=False):
    found,removed=changes(src,old,jobs,whole,scan)
    records={t:dict(r) for t,r in old.items() if t not in removed}
    selected=[]
    for token,item in found.items():
        prev=old.get(token)
        if item['kind']=='shortcut':
            records[token]=dict(item,revision='0',assets=[])
            continue
        dirty=not prev or not item['edit'] or any(prev[k]!=val for k,val in item.items())
        embedded=audit and prev and any(a['kind'] in ('sheet','whiteboard') for a in prev['assets'])
        if dirty or token in jobs or embedded:
            selected.append((item,prev,not dirty and bool(embedded)))
    def prepare(args):
        item,prev,mutable=args
        token=item['node']
        # Never reuse an older capture for an explicitly signalled edit at the same timestamp.
        force=token in jobs or bool(prev and prev['edit']==item['edit'] and not mutable)
        row=materialize(src,v,item,prev,force,mutable)
        if token in jobs:
            require(int(row['revision'])>=jobs[token][0],'source revision not visible yet')
        return row
    workers=min(5,max(1,int(src['space_backup'].get('workers',3))))
    with ThreadPoolExecutor(workers) as pool:
        for row in pool.map(prepare,selected):
            records[row['node']]=row
    # Bind aliases only to independently inventoried originals, including on a target-only edit.
    for token,row in records.items():
        if row['kind']=='shortcut':
            row['revision']=shortcut_target(records,row)['revision']
            if token in jobs:
                require(int(row['revision'])>=jobs[token][0],'source revision not visible yet')
    bind_labels(src,records)
    if whole and records!=old:
        require(discover(src)==found,'tree changed; retry with checkpoints')
    elif not whole:
        for node,recorded in found.items():
            require(node_at(src,node)==recorded,'page changed during capture')
    result=publish(src,v,previous,old,records)
    return dict(result,mode='reconcile' if whole else 'incremental',read=len(selected))


@contextmanager
def writer(v,timeout=3):
    """Use a transaction lock so an interrupted worker cannot strand a directory lock."""
    require(not (v.root/'writer.lock').exists(),'legacy writer active')
    with closing(sqlite3.connect(v.root/'space-writer.sqlite',timeout=timeout)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('BEGIN IMMEDIATE')
        try:
            yield
        finally:
            db.rollback()


def sync(src,*,full=False,audit=False,initial=None,writer_timeout=3):
    require(active(src),'space backup disabled')
    require(not os.environ.get('KB_REVIEW_OFFLINE'),'offline mode')
    sid=binding(src)['space_id']
    v=store(src)
    with writer(v,writer_timeout):
        head=v.head()
        # Crash between a checked release record and its pointer: validate before adopting.
        if head['seq']<2048 and (v.root/v.manifest_key(head['seq']+1)).exists():
            orphan=v.version(head['seq']+1)
            require(orphan['origin']==binding(src) and orphan['parent']==head['tip'],'orphan mismatch')
            verify(v,orphan)
            v.publish(orphan)
        previous=v.choose('latest') if v.head()['seq'] else None
        due,count=needs_refresh(src)
        whole=bool(full or audit or not previous or due or initial is not None)
        if not whole and not count:
            return dict(status='current',seq=previous['seq'],pending=0,changed=0,new_objects=0,new_bytes=0,read=0)
        with closing(db_for(src)) as db:
            jobs={t:(r,bool(d),g) for t,r,d,g in db.execute(
                "SELECT node,revision,deleted,ticket FROM space_queue WHERE space=?",(sid,))}
        old=inventory(v,previous) if previous else {}
        result=commit_space(src,v,previous,old,jobs,whole,initial,bool(audit or due))
        if whole:
            result['live_index']=index_space(src,v,v.choose('latest'))
        with closing(db_for(src)) as db,db:
            db.executemany('DELETE FROM space_queue WHERE node=? AND ticket=?',
                           ((t,data[2]) for t,data in jobs.items()))
            if whole:
                db.execute('INSERT OR REPLACE INTO space_watch VALUES(?,?)',(sid,int(time.time())))
            remain=db.execute('SELECT count(*) FROM space_queue WHERE space=?',(sid,)).fetchone()[0]
        return dict(result,status='current' if not remain else 'pending',pending=remain)


def update(src):
    if not active(src):
        return None
    if os.environ.get('KB_REVIEW_OFFLINE'):
        return dict(status='deferred')
    try:
        return sync(src)
    except Exception as exc:
        return dict(status='pending',reason=type(exc).__name__,retry=True)



def layout(src):
    origin=binding(src)
    aliases={k:u for k,u in src.get('roots',{}).items() if u.startswith(origin['site'])}
    name=next(s['name'] for s in src['spaces'] if str(s['id'])==origin['space_id'])
    require(name not in aliases and all(cat.valid_url(u) for u in aliases.values()),'bad alias binding')
    return dict(name=name,roots=aliases,original=src.get('recovery',{}).get('sha256'))


def profile(v,release):
    raw=json.loads(zlib.decompress(v.get(release['tip'])))
    if raw.get('layout'):
        return raw['layout']
    # A pre-layout pilot can bind its separate authenticated metadata exactly once.
    obj=json.loads(v.read('profile-'+release['tip']))
    require(obj['tip']==release['tip'],'profile mismatch')
    return obj['layout']


def searchable(src,v,release):
    pages=inventory(v,release)
    groups=roots(src,pages)
    labels=collections.defaultdict(set)
    result={}
    for key,p in pages.items():
        result[p['url']]=dict(p,root=groups[key])
        if p.get('manual') or p.get('version'):
            labels[p['url']].add((p.get('manual',''),p.get('version','')))
    return result,labels


def index_space(src,v,release):
    """Incrementally refresh live hints only following a complete authenticated tree read."""
    import kb_delta
    pages=inventory(v,release)
    with closing(db_for(src)) as db:
        existing={u:(rev,family) for u,rev,family in db.execute('SELECT url,revision,family FROM pages')}
    records=[]
    for page in pages.values():
        if page['kind']!='docx':
            continue
        parent=page['parent'] or page['url']
        old=existing.get(page['url'])
        if old==(page['revision'],cat.digest(page['space_id']+'/'+parent)):
            continue
        records.append(dict(url=page['url'],space_id=page['space_id'],revision=page['revision'],
                            parent=parent,context=pages.get(parent,{}).get('title',''),
                            xml=v.get(page['xml_sha']).decode('utf8')))
    if not records:
        return dict(inserted=0,updated=0)
    # This is a read-back, not a new publication. Never feed the old snapshot outbox.
    return kb_delta.apply(records,src['catalog'],[binding(src)['space_id']])


def confirm(src,url,revision,version):
    """Do not issue an archive receipt for a version which lacks the exact indexed page."""
    v=store(src)
    r=v.choose(version)
    row=inventory(v,r).get(url.rsplit('/',1)[-1])
    require(row and row['url']==url and row['revision']==str(revision),'page absent from backup version')
    require(len(v.get(row['xml_sha']))==row['xml_size'],'page payload missing')
    return True


def select(v,target):
    with writer(v):
        r=v.choose(target)
        summary=verify(v,r)
        head=v.head()
        head['pin']=None if target=='latest' else r['tip']
        v.write('current',encode(head))
        require(v.choose()['tip']==r['tip'],'selection did not persist')
        return dict(summary,pinned=bool(head['pin']))


def summarize(v):
    active_release=v.choose()
    return dict(selected=active_release['seq'],pinned=bool(v.head()['pin']),
                versions=[dict(seq=r['seq'],tip=r['tip'],time=r['created'],changed=r['changed'],
                               removed=r['retired'],total_objects=len(r['objects']))
                          for r in v.versions()])



def scheduled(src):
    """For a local timer. Store compact outcomes, never credentials, URLs or content."""
    key=fingerprint(binding(src))[:16]
    receipt=Path(src['catalog']).resolve().parent/('space-watch-'+key+'.json')
    report=dict(at=now(),status='running')
    vault.replace_file(receipt,encode(report))
    try:
        report.update(sync(src,full=True,audit=True,writer_timeout=240))
        if report.get('status')=='current':
            import kb_backup_index
            selected,_,stats=kb_backup_index.index(src)
            report['standby']=dict(stats,seq=selected['seq'])
        return report
    except Exception as exc:
        report.update(status='pending',reason=type(exc).__name__)
        if isinstance(exc,kb.SearchError):
            report.update(operation=getattr(exc,'operation','provider'),attempts=getattr(exc,'attempts',1))
            if re.fullmatch('[a-z_]{2,50}',str(exc)):
                report['code']=str(exc)
        raise
    finally:
        report['finished']=now()
        vault.replace_file(receipt,encode(report))


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',type=Path,default=kb.CONFIG)
    p.add_argument('--source',help='configured primary source')
    p.add_argument('--vault',type=Path,help='standalone offline backup')
    p.add_argument('--keyfile',type=Path)
    commands=p.add_subparsers(dest='mode',required=True)
    commands.add_parser('list')
    cmd=commands.add_parser('check')
    cmd.add_argument('--version')
    cmd=commands.add_parser('restore')
    cmd.add_argument('--out',required=True,type=Path)
    cmd.add_argument('--version')
    cmd.add_argument('--originals',action='store_true')
    cmd=commands.add_parser('select')
    cmd.add_argument('version')
    cmd=commands.add_parser('sync')
    cmd.add_argument('--full',action='store_true')
    cmd.add_argument('--audit-embeds',action='store_true')
    commands.add_parser('init')
    commands.add_parser('scheduled')
    args=p.parse_args(argv)
    if args.source:
        require(not args.vault and not args.keyfile,'choose a single source')
        src=json.loads(args.config.read_text(encoding='utf-8-sig'))['sources'][args.source]
        require(active(src),'space backup disabled')
        if args.mode=='init':
            cfg=src['space_backup']
            key=Path(cfg['keyfile']).expanduser()
            folder=Path(cfg['path']).expanduser()
            require(not folder.exists() and not key.exists() and not key.resolve().is_relative_to(folder.resolve()),
                    'use new separate locations')
            binding(src)
            vault.generate_key(key)
            vault.Vault(folder,key,True)
            return dict(initialized=True)
        if args.mode=='scheduled':
            return scheduled(src)
        if args.mode=='sync':
            return sync(src,full=args.full,audit=args.audit_embeds)
        v=store(src)
    else:
        require(args.vault and args.keyfile and args.mode not in ('init','sync'),'specify source or vault with key')
        v=vault.Vault(args.vault,args.keyfile)
        require(v.choose()['origin'].get('schema')==SCHEMA,'wrong backup type')
    if args.mode=='list':
        return summarize(v)
    if args.mode=='select':
        return select(v,args.version)
    if args.mode=='check':
        return verify(v,v.choose(args.version))
    if args.mode=='restore':
        import kb_space_restore
        return kb_space_restore.restore(v,args.out,args.version,args.originals)


if __name__=='__main__':
    try:
        result=main()
        if sys.stdout is not None:
            print(json.dumps(result,ensure_ascii=True))
        if result.get('status')=='pending':
            sys.exit(2)
    except Exception as exc:
        if sys.stderr is not None:
            print(json.dumps(dict(status='failed',reason=type(exc).__name__)),file=sys.stderr)
        sys.exit(1)
