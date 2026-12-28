"""Authenticated local, append-only mirror of a configured knowledge history.
Restoring/listing/checking out a version does not need credentials, services, or the live index.
"""
from pathlib import Path
import argparse, contextlib, hashlib, io, json, os, re, sqlite3, sys, tempfile, time, zipfile
sys.path.insert(0,str(Path(__file__).resolve().parent))
try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except ModuleNotFoundError:
    # Optional, operator-managed dependency directory for isolated Python installations.
    sys.path.insert(0,str(Path.home()/'.codex/kb-vault/vendor'))
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import kb_snapshot as stream
import kb_restore as raw
import kb_catalog as catalog
import kb_scopes
from kb_snapshot import require, encode, checksum, now

MAGIC=b'KBVAULT09'
CONFIG=Path.home()/'.codex/kb-search/sources.json'


def replace_file(path,data):
    path=Path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
        tmp.write(data);tmp.flush();os.fsync(tmp.fileno())
    os.replace(tmp.name,path)
    if os.name!='nt':
        fd=os.open(path.parent,os.O_RDONLY)
        try:os.fsync(fd)
        except OSError:pass
        finally:os.close(fd)


def generate_key(file):
    file=Path(file).expanduser()
    file.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
    fd=os.open(file,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_BINARY',0),0o600)
    with os.fdopen(fd,'wb') as out:
        out.write(AESGCM.generate_key(bit_length=256));out.flush();os.fsync(out.fileno())


class Vault:
    """Encrypt content and catalogs. The only clear names are content hashes and sequence numbers."""
    def __init__(self,folder,keyfile,initialize=False,*,rescue=False):
        self.root=Path(folder).expanduser().absolute()
        keypath=Path(keyfile).expanduser()
        require(not keypath.resolve().is_relative_to(self.root.resolve()),'key must live outside vault')
        key=keypath.read_bytes()
        require(len(key)==32,'invalid recovery key')
        self.cipher=AESGCM(key)
        if initialize and not (self.root/'format').exists():
            self.root.mkdir(parents=True,mode=0o700,exist_ok=True)
            require(not any(self.root.iterdir()),'destination must be empty')
            (self.root/'objects').mkdir(mode=0o700)
            (self.root/'versions').mkdir(mode=0o700)
            replace_file(self.root/'format',MAGIC+os.urandom(16))
            self.salt=(self.root/'format').read_bytes()
            self.write('current',encode(dict(tip=None,pin=None,seq=0)))
        self.salt=(self.root/'format').read_bytes()
        require(self.salt[:len(MAGIC)]==MAGIC and len(self.salt)==len(MAGIC)+16,'invalid vault format')
        self.rescue=rescue
        if not rescue:self.head()

    @contextlib.contextmanager
    def writer(self):
        lock=self.root/'writer.lock'
        try:lock.mkdir(mode=0o700)
        except FileExistsError:raise RuntimeError('vault in use; inspect lock before recovery') from None
        try:yield
        finally:lock.rmdir()

    def write(self,key,data):
        p=self.root/key
        require(p.resolve().is_relative_to(self.root.resolve()) and not p.is_symlink(),'bad object path')
        nonce=os.urandom(12)
        blob=self.cipher.encrypt(nonce,data,self.salt+key.encode())
        replace_file(p,nonce+blob)
        require(self.read(key)==data,'write verification failed')

    def read(self,key):
        p=self.root/key
        require(p.resolve().is_relative_to(self.root.resolve()) and not p.is_symlink(),'unsafe object')
        b=p.read_bytes()
        require(len(b)>=28,'truncated backup')
        return self.cipher.decrypt(b[:12],b[12:],self.salt+key.encode())

    def head(self):
        return json.loads(self.read('current'))

    def name(self,sha):
        require(stream.SHA.fullmatch(sha),'invalid object ID')
        return 'objects/'+sha+'.bin'

    def get(self,sha):
        content=self.read(self.name(sha))
        require(checksum(content)==sha,'invalid content hash')
        return content

    def put(self,sha,load):
        path=self.name(sha)
        if (self.root/path).exists():
            self.get(sha)
            return 0
        value=load()
        require(checksum(value)==sha,'bad input hash')
        self.write(path,value)
        return len(value)

    def manifest_key(self,n):
        require(isinstance(n,int) and 0<n<=2048,'invalid version')
        return f'versions/{n:06d}.bin'

    def version(self,n):
        d=json.loads(self.read(self.manifest_key(n)))
        require(d['seq']==n and d['schema']=='knowledge-vault/1','wrong sequence')
        return d

    def publish(self,d):
        current=self.head()
        require((current['seq']+1,current['tip'])==(d['seq'],d['parent']),'non-contiguous version')
        name=self.manifest_key(d['seq'])
        if (self.root/name).exists():
            saved=self.version(d['seq'])
            require(saved['tip']==d['tip'] and saved['parent']==d['parent'] and
                    saved['objects']==d['objects'] and saved['origin']==d['origin'],'orphan manifest conflict')
        else:self.write(name,encode(d))
        require(self.head()==current,'version changed concurrently')
        self.write('current',encode(dict(current,seq=d['seq'],tip=d['tip'])))

    def versions(self,stop=None):
        if self.rescue:
            require(stop is not None,'rescue requires an explicit historical version')
        head=None if self.rescue else self.head()
        previous=None;rows=[]
        end=2048 if self.rescue else head['seq']
        for n in range(1,end+1):
            d=self.version(n)
            require(d['parent']==previous and (n==1 or d['origin']==rows[0]['origin']),'chain changed')
            previous=d['tip'];rows.append(d)
            if stop in (str(n),previous):return rows
        require(head is not None and previous==head['tip'] and (not head['pin'] or head['pin'] in [x['tip'] for x in rows]),'invalid selection')
        return rows

    def choose(self,selector=None):
        if selector is None:selector=self.head()['pin'] or 'latest'
        rows=self.versions(None if selector=='latest' else str(selector))
        require(rows,'no published version')
        if selector=='latest':return rows[-1]
        result=[r for r in rows if str(r['seq'])==str(selector) or r['tip']==selector]
        require(len(result)==1,'unknown version')
        return result[0]


def descriptor(src):
    public=dict(roots=src['roots'],snapshots={k:src['snapshots'][k] for k in ('url','space_id','base_sha256') if k in src['snapshots']})
    if src.get('recovery'):public['recovery']={'sha256':src['recovery']['sha256']}
    return public


def unpack_manifest(b):
    with zipfile.ZipFile(io.BytesIO(b)) as f:
        require(f.namelist()==['inventory.json'] and f.infolist()[0].file_size<50000000,'invalid base manifest')
        result=json.loads(f.read('inventory.json'))
        require(result['schema']=='wiki-recovery/1','unsupported source version')
        return result


def get_package(remote,sid,children,pkg):
    src=remote.src;work=remote.work;h=pkg['sha']
    if pkg['type']=='attachment':
        n=raw.trusted(src,pkg['url'],sid,'docx')
        f=raw.attached(src,work,n,pkg['url'],h)
    else:
        if pkg['type']=='wiki':n=raw.trusted(src,pkg['url'],sid,'file')
        elif pkg['type']=='child':
            n,=[e for e in children if e['title']==pkg['name'] and e['obj_type']=='file' and e['node_type']=='origin']
        else:raise ValueError('invalid archive type')
        f=raw.getfile(src,work,h,['drive','+download','--wiki-token',n['node_token']])
    require(f.stat().st_size==pkg['size'],'base archive size differs')
    return f.read_bytes()


def base_objects(vault,remote):
    src=remote.src
    if not src.get('recovery'):return {},0
    h=src['recovery']['sha256']
    def load():
        raw.manifest(src,remote.work)
        return (remote.work/(h+'.zip')).read_bytes()
    size=vault.put(h,load)
    spec=unpack_manifest(vault.get(h))
    require(spec['roots']==src['roots'],'base scope changed')
    missing=[r for r in spec['packages'] if not (vault.root/vault.name(r['sha'])).is_file()]
    if missing:
        root=raw.cloud.node(src,src['recovery']['url'])
        sid=str(root['space_id'])
        listing=raw.cloud.get(src,'wiki','+node-list','--space-id',sid,'--parent-node-token',root['node_token'],
                              '--page-all','--page-limit','0')
        require(listing.get('has_more') is False,'incomplete listing')
        children=[n for n in listing['nodes'] if n.get('parent_node_token')==root['node_token'] and str(n['space_id'])==sid]
        for r in missing:
            size+=vault.put(r['sha'],lambda:get_package(remote,sid,children,r))
    lengths={h:len(vault.get(h))}
    for p in spec['packages']:
        require(len(vault.get(p['sha']))==p['size'],'inconsistent stored package')
        lengths[p['sha']]=p['size']
    return lengths,size



def check_base(reader,spec):
    """Verify every original before publication, including internal names, lengths and bytes."""
    items=spec['items'];seen=set()
    require(len({s.casefold() for s in items})==len(items),'path name collision')
    for layout in spec['packages']:
        blob=reader.get(layout['sha'])
        require(len(blob)==layout['size'],'incorrect source file size')
        with zipfile.ZipFile(io.BytesIO(blob)) as package:
            require(len(package.namelist())==len(set(package.namelist())),'duplicate archive member')
            for item in package.infolist():
                if item.filename=='SHA256SUMS.txt':continue
                path=layout.get('rename',{}).get(item.filename,layout.get('prefix','')+item.filename)
                require(path in items and path not in seen,'invalid source path')
                require((item.external_attr>>16)&0o170000 != 0o120000,'source symlink')
                # Use the recovery path validator without extracting any members.
                raw.member(Path.cwd(),path)
                h,n,_=items[path]
                require(n==item.file_size and 0<=n<=256*1024**2,'invalid member size')
                require(checksum(package.read(item))==h,'invalid member digest')
                seen.add(path)
    require(seen==set(items),'incomplete archive contents')


class ArchiveReader:
    """Minimal read interface shared with the live snapshot reader. Never calls a network provider."""
    def __init__(self,vault,release):
        self.vault=vault
        self.src=release['origin']
        self.item=release

    def head(self):
        return dict(seq=self.item['seq'],tip=self.item['tip'],pin=None)

    def get(self,sha):
        require(sha in self.item['objects'],'reference not part of selected version')
        b=self.vault.get(sha)
        require(len(b)==self.item['objects'][sha],'object size changed')
        return b

    def source_spec(self):
        if not self.src.get('recovery'):return None
        spec=unpack_manifest(self.get(self.src['recovery']['sha256']))
        require(spec['roots']==self.src['roots'],'recovery scope changed')
        return spec

    def sources(self,output):
        spec=self.source_spec()
        if not spec:
            output.mkdir()
            return dict(items=0,redacted=0)
        ref=spec['items']
        require(len(ref)==len({x.casefold() for x in ref}),'duplicate recovery path')
        require(sum(x[1] for x in ref.values())<=8*1024**3,'unexpected recovery size')
        work=output.with_name(output.name+'.packages')
        work.mkdir(mode=0o700)
        seen=set()
        for pkg in spec['packages']:
            h=pkg['sha']
            b=self.get(h)
            require(len(b)==pkg['size'],'wrong archive size')
            store=work/(h+'.zip')
            replace_file(store,b)
            raw.extract(store,pkg,ref,output,seen)
        require(seen==set(ref),'incomplete recovery')
        return dict(items=len(seen),redacted=len(spec.get('redacted',[])))

    def verify(self,deep=True):
        history=stream.history(self)
        pages,objects=stream.fold(history)
        spec=self.source_spec()
        if spec:
            if deep:check_base(self,spec)
            for part in spec['packages']:
                require(part['sha'] in self.item['objects'],'missing reference archive')
        for h,n in self.item['objects'].items():
            if deep:
                require(len(self.get(h))==n,'verification failed')
            else:
                p=self.vault.root/self.vault.name(h)
                require(p.stat().st_size==n+28,'missing or truncated object')
        for h,o in objects.items():
            if o['type']=='chunks':
                if deep:
                    value=b''.join(stream.unpack(self.get(s),s,'content.bin',stream.MAX) for s in o['parts'])
                    require(checksum(value)==h and len(value)==o['size'],'asset mismatch')
                else:require(all(s in self.item['objects'] for s in o['parts']),'missing chunk')
            elif o['type']=='package':
                require(spec and h in self.item['objects'],'missing original package')
            elif o['type']=='source':
                require(spec and spec['items'][o['key']][0]==h,'wrong original reference')
            else:raise ValueError('unknown asset type')
        require(self.item['state']==stream.state_hash(pages,objects),'incorrect recovery state')
        return dict(seq=self.item['seq'],pages=len(pages),objects=len(self.item['objects']),state=self.item['state'])


def mirror(vault,remote,through=None,*,incremental=False):
    """Import only missing immutable artifacts, including every intervening version."""
    with vault.writer():
        previous=vault.versions()
        source=descriptor(remote.src)
        require(not previous or previous[-1]['origin']==source,'vault belongs to a different source')
        state=remote.head()
        stop=state['seq'] if through is None else min(through,state['seq'])
        require(stop>=len(previous) and stop>0,'upstream shorter than vault or invalid limit')
        if len(previous)==state['seq']:
            require(previous[-1]['tip']==state['tip'],'upstream history diverged')
            reader=ArchiveReader(vault,previous[-1])
            if incremental:
                # A published manifest has already passed deep verification.
                # Authenticate every immutable object without unzipping it again.
                for sha in previous[-1]['objects']:
                    reader.get(sha)
            else:
                reader.verify()
            return dict(imported=[],tip=state['tip'],new_bytes=0,new_objects=0)
        cached={}
        class Combined:
            src=remote.src
            def get(self,k):
                if (vault.root/vault.name(k)).exists():return vault.get(k)
                if k not in cached:cached[k]=remote.get(k)
                return cached[k]
        upstream=Combined()
        steps=stream.history(upstream,state)
        require(all(steps[i][0]==m['tip'] for i,m in enumerate(previous)),'cannot replace local history')
        sizes,stored=base_objects(vault,remote)
        start_count=len(sizes) if previous else 0
        new=[]
        if previous:sizes.update(previous[-1]['objects'])
        for index in range(len(previous),stop):
            tip,commit=steps[index]
            old_count=len(sizes) if index else 0
            old_bytes=stored if index else 0
            needed=[tip]+[h for o in commit['objects'].values() for h in o.get('parts',[])]
            for h in dict.fromkeys(needed):
                if h in sizes:continue
                b=upstream.get(h)
                stored+=vault.put(h,lambda:b)
                sizes[h]=len(b)
                cached.pop(h,None)
            item=dict(schema='knowledge-vault/1',seq=index+1,origin=source,tip=tip,parent=commit['parent'],
                      created=commit['created'],stored=now(),state=commit['state'],
                      objects=dict(sizes),changed=len(commit['changes']),retired=len(commit['retire']))
            stats=ArchiveReader(vault,item).verify()
            vault.publish(item)
            new.append(dict(stats,added=len(sizes)-old_count,bytes=stored-old_bytes,tip=tip))
        return dict(imported=new,new_bytes=stored,new_objects=sum(x['added'] for x in new),tip=vault.head()['tip'])


def select(vault,target):
    """Local rollback never rolls back Feishu and never rewinds the replication cursor."""
    with vault.writer():
        release=vault.choose(target)
        stats=ArchiveReader(vault,release).verify()
        state=vault.head()
        state['pin']=None if target=='latest' else release['tip']
        vault.write('current',encode(state))
        require(vault.choose()['tip']==release['tip'],'pointer did not persist')
        return dict(stats,pinned=bool(state['pin']),tip=state['tip'])


def summary(vault):
    state=vault.head()
    rows=vault.versions()
    return dict(default=state['pin'] or state['tip'],pinned=bool(state['pin']),tip=state['tip'],
                versions=[{k:d[k] for k in ('seq','tip','parent','created','changed','retired')} |
                          dict(objects=len(d['objects']),bytes=sum(d['objects'].values())) for d in rows])


def sync(src,through=None,*,incremental=False):
    args=src['vault']
    require(args.get('enabled') is True,'local backup not enabled')
    store=Vault(args['path'],args['keyfile'])
    with tempfile.TemporaryDirectory() as temp:
        return mirror(store,stream.Remote(src,temp),through,incremental=incremental)


def paths(src):
    return Path(src['vault']['path']).expanduser(),Path(src['vault']['keyfile']).expanduser()


def update(src,signal=None,force=False):
    """Independently retry replication on a later online task, even without a new source edit."""
    if not src.get('vault',{}).get('enabled'):return None
    if os.environ.get('KB_REVIEW_OFFLINE') and not force:return dict(status='offline')
    import kb_delta
    result=None
    try:
        path=src['catalog']
        with contextlib.closing(kb_delta.connect(path)) as db,db:
            db.execute('CREATE TABLE IF NOT EXISTS vault_watch(id INTEGER PRIMARY KEY, wanted TEXT, last_ok INTEGER, problem TEXT)')
            db.execute('INSERT OR IGNORE INTO vault_watch VALUES(1,NULL,0,NULL)')
            if signal and signal.get('tip'):
                db.execute('UPDATE vault_watch SET wanted=? WHERE id=1',(signal['tip'],))
            desired,checked,problem=db.execute('SELECT wanted,last_ok,problem FROM vault_watch WHERE id=1').fetchone()
        v=Vault(*paths(src))
        current=v.head()
        if not force and not problem and (not desired or desired==current['tip']) and 0<=time.time()-checked<300:
            return dict(status='current',seq=current['seq'],new_objects=0)
        result=sync(src,incremental=src.get("failover",{}).get("enabled") is True)
        with contextlib.closing(kb_delta.connect(path)) as db,db:
            db.execute("UPDATE vault_watch SET last_ok=?,problem=NULL,wanted=CASE WHEN wanted=? THEN NULL ELSE wanted END WHERE id=1",
                       (int(time.time()),result['tip']))
        return dict(result,status='current',seq=v.head()['seq'])
    except Exception as exc:
        with contextlib.suppress(Exception):
            with contextlib.closing(kb_delta.connect(src['catalog'])) as db,db:
                db.execute("UPDATE vault_watch SET problem=? WHERE id=1",(type(exc).__name__,))
        return dict(status='pending',problem=type(exc).__name__,retry=True)



def restore(vault,output,version=None):
    """Recover without importing any accounts or accessing a provider."""
    import kb_offline
    release=vault.choose(version)
    reader=ArchiveReader(vault,release)
    reader.verify()
    output=Path(output).expanduser().absolute()
    require(not output.exists() and not output.is_symlink(),'choose an unused destination')
    require(not output.resolve().is_relative_to(vault.root.resolve()),'restore outside the vault')
    output.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        temp=Path(tmp)/'data'
        report=stream.restore(reader.src,temp,reader=reader)
        source=reader.source_spec() or {}
        replace_file(temp/'wiki-current/source-map.json',encode(dict(
            sections=source.get('sections',[]),roots=release['origin']['roots'])))
        report['index']=kb_offline.rebuild(temp)
        require(not output.exists() and not output.is_symlink(),'destination occupied')
        temp.rename(output)
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--vault',type=Path)
    p.add_argument('--key-file',type=Path)
    p.add_argument('--config',type=Path,default=CONFIG)
    p.add_argument('--source')
    cmds=p.add_subparsers(dest='cmd',required=True)
    cmds.add_parser('list')
    cmds.add_parser('sync')
    cmds.add_parser('init')
    cmds.add_parser('verify').add_argument('--version')
    cmds.add_parser('select').add_argument('version')
    r=cmds.add_parser('restore')
    r.add_argument('--rescue',action='store_true',help='recover an authenticated historical prefix without a healthy pointer')
    r.add_argument('--output',required=True,type=Path)
    r.add_argument('--version')
    cmds.add_parser('rebuild').add_argument('--root',required=True,type=Path)
    a=p.parse_args()
    if a.cmd=='rebuild':
        import kb_offline
        result=kb_offline.rebuild(a.root)
    else:
        if a.source:
            require(not a.vault and not a.key_file,'use source or explicit paths')
            src=json.loads(a.config.read_text(encoding='utf-8-sig'))['sources'][a.source]
            folder,key=paths(src)
        else:
            if not a.vault or not a.key_file:p.error('supply --source or --vault and --key-file')
            folder,key=a.vault,a.key_file
        if a.cmd=='init':
            require(not folder.exists() and not key.exists(),'new vault and key required')
            require(not key.resolve().is_relative_to(folder.resolve()),'key must be kept separately')
            generate_key(key)
            Vault(folder,key,True)
            result=dict(initialized=True)
        elif a.cmd=='sync':
            require(a.source,'sync needs a live configured source')
            result=update(src,force=True)
        else:
            rescue=getattr(a,'rescue',False)
            if rescue:require(a.version and a.version!='latest','--rescue requires sequence number or digest')
            vault=Vault(folder,key,rescue=rescue)
            if a.cmd=='list':result=summary(vault)
            if a.cmd=='select':result=select(vault,a.version)
            if a.cmd=='restore':result=restore(vault,a.output,a.version)
            if a.cmd=='verify':result=ArchiveReader(vault,vault.choose(a.version)).verify()
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if result.get('status')=='pending':return 1
    return 0


if __name__=='__main__':sys.exit(main())
