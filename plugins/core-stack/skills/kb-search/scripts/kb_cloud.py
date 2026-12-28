"""Rebuild a disposable hint index from authorized live Wiki trees. No local mirror required."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET
import argparse,hashlib,json,os,re,sqlite3,tempfile,time
import kb_search as kb
import kb_catalog as catalog


def get(src,*args):
    for attempt in range(4):
        try:
            return kb.call_lark(src,*args)
        except kb.SearchError as e:
            if src.get('failover',{}).get('enabled') and str(e) in ('feishu_rate_limit','feishu_timeout','feishu_api_error'):
                raise
            if str(e) not in ('feishu_timeout','invalid_feishu_response','feishu_rate_limit','feishu_api_error') or attempt==3:
                raise
            time.sleep((60 if str(e)=='feishu_rate_limit' else 2)*2**attempt)


def node(src,url,space=None):
    if not catalog.valid_url(url):raise ValueError('invalid wiki URL')
    ans=get(src,'wiki','+node-get','--node-token',url,*(('--space-id',space) if space else ()))
    n=ans.get('node',ans)
    if (n.get('node_type')!='origin' or n.get('node_token')!=url.rsplit('/',1)[1]
        or str(n.get('space_id')) not in {x['id'] for x in src['spaces']}
        or (space and str(n['space_id'])!=space)):
        raise ValueError('invalid node or scope')
    return n


def discover(src,workers=2):
    seen=set();children={};todo=[];result=[]
    for alias,url in sorted(src['roots'].items()):
        n=node(src,url)
        if n['obj_type']!='docx' or n['node_token'] in seen:raise ValueError('invalid root')
        todo.append((alias,url.rsplit('/',1)[0],n))
        seen.add(n['node_token'])
    def listing(entry):
        alias,site,n=entry
        reply=get(src,'wiki','+node-list','--space-id',str(n['space_id']),'--parent-node-token',
                  n['node_token'],'--page-all','--page-limit','0')
        if (not isinstance(reply.get('nodes'),list) or reply.get('has_more') is not False
                or not reply['nodes']):
            raise ValueError('empty or incomplete node list, retaining existing index')
        return reply['nodes']
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while todo:
            batch,todo=todo,[]
            for (alias,site,parent),sub in zip(batch,pool.map(listing,batch)):
                for n in sub:
                    if (n.get('node_type')!='origin' or n.get('parent_node_token')!=parent['node_token']
                            or str(n['space_id'])!=str(parent['space_id'])):
                        raise ValueError('foreign node, shortcut or changed parent')
                    if n['node_token'] in seen:raise ValueError('overlapping roots or duplicate node')
                    seen.add(n['node_token'])
                    u=site+'/'+n['node_token']
                    if not catalog.valid_url(u):raise ValueError('bad node token')
                    result.append(dict(root=alias,url=u,space_id=str(n['space_id']),node=n['node_token'],
                                       parent=parent['node_token'],context=parent['title'],kind=n['obj_type'],
                                       title=n['title'],obj=n['obj_token']))
                    if n.get('has_child'):todo.append((alias,site,n))
    if not result:raise ValueError('empty tree')
    return result


def load(src,record):
    reply=get(src,'docs','+fetch','--doc',record['url'],'--doc-format','xml','--detail','with-ids')
    doc=reply['document']
    if doc['document_id']!=record['obj'] or not doc.get('content') or reply.get('warnings'):
        raise ValueError('invalid or incomplete page')
    return dict(**record,revision=str(doc['revision_id']),xml=doc['content'])


def atomic_json(path,doc):
    with tempfile.NamedTemporaryFile('w',dir=path.parent,encoding='utf8',delete=False) as fh:
        json.dump(doc,fh,ensure_ascii=False)
    os.replace(fh.name,path)


def metadata(record):
    doc=ET.fromstring('<root>'+record['xml']+'</root>')
    assets=[]
    for item in doc.iter():
        if item.tag not in ('img','source'):continue
        asset=item.get('token') or item.get('src')
        if not asset or not re.fullmatch(r'[\w-]+',asset):raise ValueError('invalid asset')
        assets.append(dict(media=asset,name=item.get('name',''),kind=item.tag))
    return dict(url=record['url'],sha=hashlib.sha256(record['xml'].encode()).hexdigest(),
                revision=record['revision'],assets=assets)


def rebuild(src,path,workers=2,audit=None):
    if not 1<=workers<=4:raise ValueError('workers out of range')
    roots=src.get("roots")
    if src.get('type')!='feishu' or not roots:raise ValueError('expected scope-limited Feishu roots')
    path=Path(path).expanduser().resolve()
    if path.exists():
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as old:
            if old.execute("PRAGMA application_id").fetchone()[0]!=0x4B425331:
                raise ValueError('not a knowledge index')
            if (old.execute("SELECT 1 FROM sqlite_schema WHERE name='snapshot_queue'").fetchone()
                    and old.execute('SELECT 1 FROM snapshot_queue LIMIT 1').fetchone()):
                raise ValueError('pending snapshot updates; retry before rebuilding')
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    entries=discover(src,workers)
    pages=[x for x in entries if x['kind']=='docx']
    print('discovered',len(entries),'nodes',len(pages),'documents',file=sys.stderr,flush=True)
    if audit:
        audit=Path(audit);audit.mkdir(exist_ok=True,mode=0o700)
        atomic_json(audit/'tree.json',entries)
    def indexed():
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for group in range(0,len(pages),30):
                for r in pool.map(lambda x:load(src,x),pages[group:group+30]):
                    if audit:atomic_json(audit/(r['node']+'.json'),metadata(r))
                    yield r
                print('read',min(len(pages),group+30),'/',len(pages),file=sys.stderr,flush=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        dest=Path(tmp)/'fresh.sqlite'
        stats=catalog.build(indexed(),dest)
        if stats['pages']!=len(pages):raise ValueError('incomplete index')
        with closing(sqlite3.connect(dest)) as db,db:
            db.execute("CREATE TABLE cloud_scope(url TEXT PRIMARY KEY,root TEXT,root_url TEXT,parent TEXT)")
            db.executemany("INSERT INTO cloud_scope VALUES(?,?,?,?)",
                           ((r['url'],r['root'],roots[r['root']],r['parent']) for r in pages))
            if db.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('damaged index')
        if src.get('recovery'):
            import kb_scopes
            stats['bindings']=kb_scopes.hydrate(src,dest)
        os.replace(dest,path)
    return dict(stats,nodes=len(entries),other=len(entries)-len(pages))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',type=Path,default=kb.CONFIG)
    p.add_argument('--source',required=True)
    p.add_argument('--output',type=Path)
    p.add_argument('--workers',type=int,default=2)
    p.add_argument('--audit',type=Path,help="optional operator-only trace of node and media references")
    p.add_argument('--bind-only',action='store_true')
    a=p.parse_args()
    src=json.loads(a.config.read_text(encoding="utf-8-sig"))['sources'][a.source]
    if a.bind_only:
        import kb_scopes
        print('bound',kb_scopes.hydrate(src, a.output or src['catalog']))
        return
    print(json.dumps(rebuild(src,a.output or src['catalog'],a.workers,a.audit),ensure_ascii=False))


if __name__=='__main__':
    main()
