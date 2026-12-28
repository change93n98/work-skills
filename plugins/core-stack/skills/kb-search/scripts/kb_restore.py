"""Verify a pinned Wiki snapshot and restore into a NEW directory. No execution or mirror access."""
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET
from urllib.parse import urlsplit
import argparse, hashlib, io, json, os, re, stat, sys, tempfile, time, zipfile
sys.path.insert(0,str(Path(__file__).resolve().parent))
import kb_cloud as cloud
import kb_search as kb

def digest(data):
    return hashlib.sha256(data).hexdigest()


def member(root,key):
    bits=key.split('/')
    if (len(bits)<2 or any(part in ('','.','..') or part.rstrip(' .')!=part or
        re.search(r'[\\:\x00-\x1f]',part) or re.fullmatch(r'(?i)(CON|AUX|NUL|PRN|COM\d|LPT\d)(\..*)?',part)
        for part in bits)):
        raise ValueError('unsafe archive destination')
    path=root.joinpath(*bits)
    if not path.resolve().is_relative_to(root.resolve()):raise ValueError('outside destination')
    return path


def extract(archive,layout,items,dest,seen):
    with zipfile.ZipFile(archive) as z:
        if len(z.namelist())!=len(set(z.namelist())):raise ValueError('duplicate zip entry')
        for part in z.infolist():
            if part.filename=='SHA256SUMS.txt':continue
            if stat.S_ISLNK(part.external_attr >> 16):raise ValueError('unexpected symbolic link')
            key=layout.get('rename',{}).get(part.filename,layout.get('prefix','')+part.filename)
            p=member(dest,key)
            if key in seen or key not in items:raise ValueError('unlisted or duplicate item')
            h,size,kind=items[key]
            if size!=part.file_size or not 0<=size<=256*1024*1024:raise ValueError('invalid member size')
            b=z.read(part)
            if digest(b)!=h:raise ValueError('item checksum mismatch')
            p.parent.mkdir(parents=True,exist_ok=True)
            with p.open('xb') as f:f.write(b)
            if digest(p.read_bytes())!=h:raise ValueError('failed restored file check')
            seen.add(key)


def getfile(src,work,sha,args):
    if not re.fullmatch('[a-f0-9]{64}',sha):raise ValueError('bad digest')
    final=work/(sha+'.zip')
    if final.is_file() and not final.is_symlink() and digest(final.read_bytes())==sha:return final
    for attempt in range(3):
        tmp=work/(sha+'.'+str(time.time_ns())+'.zip')
        try:
            kb.call_lark(src,*args,'--output','./'+tmp.name,cwd=work,timeout=150)
            if not tmp.is_file() or digest(tmp.read_bytes())!=sha:
                raise ValueError("received package did not match manifest")
            os.replace(tmp,final)
            return final
        except kb.SearchError as e:
            if str(e) not in ('feishu_rate_limit','feishu_timeout','invalid_feishu_response','feishu_api_error') or attempt==2:raise
            time.sleep((61 if str(e)=='feishu_rate_limit' else 2)*2**attempt)


def trusted(src,url,space,kind):
    if not kb.kb_catalog.valid_url(url):raise ValueError('unexpected URL')
    info=cloud.get(src,'wiki','+node-get','--node-token',url,'--space-id',space)
    n=info.get('node',info)
    if (n['obj_type']!=kind or n['node_type']!='origin' or n['node_token']!=url.rsplit('/',1)[1]
            or str(n['space_id'])!=space):raise ValueError('unexpected object')
    return n


def attached(src,work,n,url,sha,filename=None):
    d=cloud.get(src,'docs','+fetch','--doc',url,'--doc-format','xml','--detail','with-ids')['document']
    if d['document_id']!=n['obj_token']:raise ValueError('unconfirmed document')
    media=[v for v in ET.fromstring('<r>'+d['content']+'</r>').iter('source')
           if (filename is None or v.get('name')==filename) and v.get('name','').endswith('.zip')]
    if len(media)!=1:raise ValueError('ambiguous attachment')
    token=media[0].get('token')
    if not token or not re.fullmatch(r'[\w-]+',token):raise ValueError('invalid attachment')
    return getfile(src,work,sha,['docs','+media-download','--token',token])


def manifest(src,work):
    cfg=src['recovery']
    url=cfg['url'];sha=cfg['sha256']
    n=cloud.node(src,url)
    path=attached(src,work,n,url,sha,'recovery-manifest.zip')
    with zipfile.ZipFile(path) as z:
        if z.namelist()!=['inventory.json'] or z.infolist()[0].file_size>50000000:raise ValueError('invalid manifest')
        spec=json.loads(z.read('inventory.json'))
    if spec['schema']!='wiki-recovery/1' or spec['roots']!=src['roots']:raise ValueError('manifest scope mismatch')
    return n,spec


def restore(src,dest):
    dest=Path(dest).expanduser().absolute()
    if dest.exists() or dest.is_symlink():raise ValueError('choose a new recovery directory')
    dest.parent.mkdir(parents=True,exist_ok=True)
    work=dest.with_name(dest.name+'.packages')
    work.mkdir(mode=0o700,exist_ok=True)
    if work.is_symlink() or work.resolve().parent!=dest.parent.resolve():raise ValueError('unsafe staging root')
    parent,spec=manifest(src,work)
    sid=str(parent['space_id'])
    listing=cloud.get(src,'wiki','+node-list','--space-id',sid,'--parent-node-token',
                      parent['node_token'],'--page-all','--page-limit','0')
    if listing.get('has_more'):raise ValueError('incomplete listing')
    items=spec['items'];seen=set();paths=[]
    if len(items)!=len({x.casefold() for x in items}) or sum(x[1] for x in items.values())>8*1024**3:
        raise ValueError('snapshot size or name conflict')
    for i,r in enumerate(spec['packages']):
        if r['type']=='attachment':
            n=trusted(src,r['url'],sid,'docx')
            f=attached(src,work,n,r['url'],r['sha'])
        else:
            if r['type']=='wiki':
                n=trusted(src,r['url'],sid,'file')
            elif r['type']=='child':
                n,=[v for v in listing['nodes'] if v['title']==r['name'] and v['obj_type']=='file' and
                    v['parent_node_token']==parent['node_token'] and str(v['space_id'])==sid and v['node_type']=='origin']
            else:raise ValueError('unsupported package')
            f=getfile(src,work,r['sha'],['drive','+download','--wiki-token',n['node_token']])
        if f.stat().st_size!=r['size']:raise ValueError('size mismatch')
        paths.append((f,r))
        print('verified package',i+1,'/',len(spec['packages']),file=sys.stderr,flush=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        new=Path(tmp)/'restored'
        new.mkdir()
        for f,r in paths:extract(f,r,items,new,seen)
        if set(items)!=seen or dest.exists() or dest.is_symlink():raise ValueError('incomplete or occupied')
        new.rename(dest)
    return dict(items=len(seen),packages=len(paths),redacted=len(spec.get('redacted',[])),output=str(dest))


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('--config',type=Path,default=kb.CONFIG)
    a.add_argument('--source',required=True)
    a.add_argument('--output',type=Path,required=True)
    a.add_argument('--base-only',action='store_true',help='restore only the original immutable file archive')
    a.add_argument('--version',help='optional snapshot number, digest or latest')
    args=a.parse_args()
    src=json.loads(args.config.read_text(encoding='utf-8-sig'))['sources'][args.source]
    if src.get('snapshots') and not args.base_only:
        import kb_snapshot
        result=kb_snapshot.restore(src,args.output,args.version)
    else:
        if args.version:a.error('use --version only with a snapshot store')
        result=restore(src,args.output)
    print(json.dumps(result,ensure_ascii=False))
