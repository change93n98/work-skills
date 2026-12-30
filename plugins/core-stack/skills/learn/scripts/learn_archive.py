"""Explicitly review and archive a single knowledge candidate. No automatic publication."""
from contextlib import closing
from pathlib import Path
from xml.etree import ElementTree as ET
import argparse
import hashlib
import json
import re
import sqlite3
import tempfile
import time
import unicodedata
from html import escape
from urllib.parse import urlsplit

from learn_input import rsi, phrase, require
import kb_search as kb
import kb_catalog as catalog
import kb_delta
import learn_curation

DEFAULT=Path.home()/'.codex/kb-search/automation.json'
ROUTES={'fix':'fix','optimization':'optimization','method':'method','gap':'pending','conflict':'conflict'}
RESULTS={'verified','conflict','pending','resolved','retired'}
TAG='learn-archive/0.2'


def folded(text):
    return re.sub(r'[\s·|，。:：、]+','',unicodedata.normalize("NFKC",text).casefold())


def checked_bundle(folder):
    folder=folder.resolve()
    for name in ('proposals.json','manifest.json'):
        p=folder/name
        require(not p.is_symlink() and p.is_file() and p.stat().st_size<12*1024**2,'invalid bundle member')
    manifest=rsi.read(folder/'manifest.json')
    content=folder/'proposals.json'
    require(manifest.get("schema")=="learn-bundle/0.1" and
            rsi.digest(content.read_bytes())==manifest['files']['proposals.json'],'bundle changed')
    data=rsi.read(content)
    require(data.get('mode')=='propose_only' and data['schema'] in ('learn-proposals/0.1','learn-proposals/0.2','learn-proposals/0.3','learn-proposals/0.4','learn-proposals/0.5','learn-proposals/0.6','learn-proposals/0.7')
            and rsi.fingerprint(data)==manifest['fingerprint'],'invalid review bundle')
    return data


def config(rules,sources):
    routing=rsi.read(rules)['learn']
    src=rsi.read(sources)['sources'][routing['source']]
    sid=str(routing['space_id'])
    require(src['type']=='feishu' and sid.isdigit() and sid in {str(r['id']) for r in src['spaces']},
            "unconfigured target")
    src=dict(src,spaces=[dict(x,id=str(x['id'])) for x in src['spaces']])
    require(src.get('catalog') and Path(src['catalog']).is_file(),'local catalog unavailable')
    return src,sid,routing


def xml_info(xml):
    require(len(xml.encode())<=96000 and not re.search(r'<!|<\?',xml),'unsupported XML')
    root=ET.fromstring('<doc>'+xml+'</doc>')
    require(len(root)>=3 and root[0].tag=='title' and len(list(root.iter('title')))==1
            and len(root[0])==0 and not (root.text or '').strip(),'expected a title and a substantive draft')
    for node in root.iter():
        require(node.tag in ('doc','title','p','h1','h2','h3','ul','ol','li','b','a'),
                'unexpected content type')
        if node.tag=='a':
            require(set(node.attrib)=={'href'} and catalog.valid_url(node.get('href')),
                    'only wiki citations may be embedded')
        else:
            require(not node.attrib or node.tag in ('h1','h2','h3') and node.attrib=={'seq':'auto'},
                    'unexpected attributes')
    require(any(node.tag in ('p','li') and ''.join(node.itertext()).strip() for node in root.iter()),
            'empty body')
    title=phrase(root[0].text,100)
    for part in root.itertext():
        if part.strip():
            phrase(part.strip(),1200)
    return title,root


def default_xml(row):
    title=escape(phrase(row['title'],100))
    draft=['<title>'+title+'</title>']
    for key,name in [('basis','观察和条件'),('action','方法与结果'),('test','如何复验'),('limit','适用边界')]:
        draft.append('<h1 seq="auto">'+name+'</h1><p>'+escape(phrase(row[key],1200))+'</p>')
    return '\n'.join(draft)


def plan(data,uid,routing,status,basis,draft=None,previous=None):
    collection=data.get('curation')
    action=None
    if collection and status in ('verified','resolved','retired'):
        require(str(routing['space_id'])==collection['space_id'],'wrong archive space')
        matches=[r for r in collection['actions'] if r['id']==uid]
        if status=='verified':
            require(len(matches)==1 and matches[0]['action']=='create',
                    'only a new reviewed case group can be created')
            action=matches[0]
    else:
        matches=[]
    ids=matches[0]['members'] if len(matches)==1 else [uid]
    rows=[r for r in data['knowledge'] if r['id'] in ids]
    require(rows and sorted(r['id'] for r in rows)==sorted(ids),'incomplete knowledge group')
    require(not any(r.get('controlled_only') for r in rows),'controlled sample requires independent confirmation')
    row=rows[0]
    category=ROUTES[row['kind']]
    if action:
        require(action['bucket'] in learn_curation.BUCKETS and
                all(r['kind'] in learn_curation.BUCKETS and not r.get('archive')
                    and r['curation']['group']==uid and r['curation']['action']=='create'
                    and r['curation']['bucket']==action['bucket'] for r in rows),
                'unconfirmed category or existing case')
        category=action['bucket']
        if len(rows)>1:
            require(draft,'supply a reviewed combined draft')
            topics={n['key']:n for r in rows for n in r.get('relations',{}).get('topics',[])}
            row=dict(row,title=action['title'],relations=dict(status='proposed',topics=list(topics.values()))
                     if topics else {})
    route=category
    if status in ('resolved','retired'):
        require(previous and catalog.valid_url(previous) and draft,'supply the previous wiki record and a reviewed draft')
        route='verified' if status=='resolved' else 'retired'
    elif category in ('pending','conflict'):
        require(status==category,'unresolved evidence cannot be promoted directly')
    else:
        require(status=='verified','review the facts before publishing a practice note')
    parent=routing['parents'][route]
    require(catalog.valid_url(parent),'invalid archive folder')
    xml=draft or default_xml(row)
    targets={}
    proposal=row.get('relations',{})
    if status=='verified' and proposal.get('status')=='proposed':
        require(data['map']['space_id']==str(routing['space_id']),'subject map space changed')
        targets={x['key']:x['url'] for x in proposal['topics']}
        if targets and not draft:
            refs=' · '.join('<a href="'+escape(t['url'],quote=True)+'">'+escape(t['label'])+'</a>'
                            for t in proposal['topics'])
            xml+='<p><b>相关专题</b>　'+refs+'</p>'
    title,root=xml_info(xml)
    links=[a.get('href') for a in root.iter('a')]
    require(all(urlsplit(l).hostname==urlsplit(parent).hostname for l in links),'foreign citation')
    if previous:
        require(previous in links,'link to previous evidence is missing')
    request=dict(schema=TAG,source=routing['source'],space_id=str(routing['space_id']),
        parent=parent,route=route,item=uid,status=status,title=title,body=xml,
        category=category,basis=phrase(basis),previous=previous,bundle=rsi.fingerprint(data),
        title_key=catalog.digest(catalog.normalize(row['title'])).hex())
    included={k:url for k,url in targets.items() if url in links}
    if included:
        request['subjects']=dict(targets=included,map_sha=data['map']['fingerprint'])
    if action:
        request['claims']=[dict(item=x['id'],claim=learn_curation.claim(x)) for x in rows]
    return request


def normalized_xml(root):
    return [' '.join(''.join(node.itertext()).split()) for node in root if ''.join(node.itertext()).strip()]


def check_text(xml,document):
    _,before=xml_info(xml)
    after=ET.fromstring('<doc>'+document['content']+'</doc>')
    # Feishu may split lists/merge adjacent text runs. Compare every visible character in order.
    text=lambda r:re.sub(r'\s+','',''.join(normalized_xml(r)))
    require(text(before)==text(after),'content drift, review the existing page')
    require([a.get('href') for a in before.iter('a')]==[a.get('href') for a in after.iter('a')],
            'citation drift, review the existing page')


class Wiki:
    def __init__(self,src,sid):
        self.src=src
        self.sid=sid

    def call(self,*args,**kwargs):
        return kb.call_lark(self.src,*args,**kwargs)

    def node(self,url):
        require(catalog.valid_url(url),'invalid wiki URL')
        d=self.call("wiki","+node-get","--node-token",url,"--space-id",self.sid)
        n=d.get("node",d)
        require(str(n['space_id'])==self.sid and n['node_token']==url.split('/')[-1]
                and n.get('node_type')=='origin' and n['obj_type']=='docx','unconfirmed wiki origin')
        return n

    def guard(self,request):
        spaces=self.call("wiki","+space-list","--page-all","--page-limit","0")["spaces"]
        require(any(str(x['space_id'])==self.sid and x.get('visibility')=='private' and
                    x.get('open_sharing')=='closed' for x in spaces),'private closed space required')
        self.node(request['parent'])
        for a in xml_info(request['body'])[1].iter('a'):
            self.node(a.get('href'))

    def find(self,request):
        parent=request['parent'].split('/')[-1]
        response=self.call("wiki","+node-list","--space-id",self.sid,"--parent-node-token",parent,
                           "--page-all","--page-limit","0")
        require(response.get('has_more') is False,'incomplete directory')
        matches=[n for n in response['nodes'] if folded(n['title'])==folded(request['title'])]
        require(len(matches)<=1,'ambiguous title')
        if not matches:
            return None
        n=matches[0]
        require(n.get('parent_node_token')==parent and str(n['space_id'])==self.sid
                and n['node_type']=='origin' and n['obj_type']=='docx','unexpected object')
        return request['parent'].rsplit('/',1)[0]+'/'+n['node_token']

    def preflight(self,request):
        self._create(request,True)

    def create(self,request):
        return self._create(request,False)

    def _create(self,request,dry):
        # WSL can retain a working-directory handle after the CLI returns. Use the
        # persistent private spool as cwd and only remove our own closed draft file.
        directory=Path.home()/'.codex/rsi-state/learn'
        directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(suffix='.xml',dir=directory,delete=False) as tmp:
            path=Path(tmp.name)
            tmp.write(request['body'].encode('utf8'))
        try:
            args=('docs','+create','--parent-token',request['parent'].split('/')[-1],
                  '--doc-format','xml','--content','@./'+path.name)
            if dry:
                self.call(*args,'--dry-run',cwd=directory)
                return None
            result=self.call(*args,cwd=directory,timeout=120)
            require(not result.get('warnings'),'check creation warnings before retrying')
            return result["document"]["document_id"]
        finally:
            path.unlink(missing_ok=True)

    def verify(self,request,url,expected=None):
        node=self.node(url)
        require(node['parent_node_token']==request['parent'].split('/')[-1]
                and (not expected or expected==node['obj_token']),'created object mismatch')
        doc=self.call('docs','+fetch','--doc',url,'--doc-format','xml','--detail','with-ids')['document']
        require(doc['document_id']==node['obj_token'] and str(doc['revision_id']).isdigit(),'invalid read-back')
        check_text(request['body'],doc)
        return str(doc['revision_id'])

    def bind(self,request,url,revision):
        import kb_alias
        kb_alias.bind(self.src,request['title_key'],url,revision,request['parent'],request['title'])

    def index(self,url,revision):
        row=kb_delta.fetch(self.src,url,self.sid)
        require(str(row['revision'])==revision,'page changed before indexing')
        counts=kb_delta.apply_live(self.src,row)
        require(not counts.get('stale'),'stale page revision')
        return counts


def history(path):
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    db=sqlite3.connect(path,timeout=10)
    db.row_factory=sqlite3.Row
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("""CREATE TABLE IF NOT EXISTS journal(
        pin TEXT PRIMARY KEY,space TEXT,parent TEXT,item TEXT,caption TEXT,content TEXT,
        state TEXT,url TEXT,revision TEXT,status TEXT,updated INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS space_receipts(
        pin TEXT PRIMARY KEY,revision TEXT,seq INTEGER,checked INTEGER)""")
    db.commit()
    return db


def archive(request,pin,routing,wiki,path):
    """Pin first, reserve one write, verify, index. Never repeat an uncertain create."""
    require(request.get('schema')==TAG and rsi.fingerprint(request)==pin,'wrong plan fingerprint')
    require(request['source']==routing['source'] and request['space_id']==str(routing['space_id'])
            and request['parent']==routing['parents'][request['route']],'routing changed')
    title,root=xml_info(request['body'])
    require(title==request['title'] and request['status'] in RESULTS and request['basis'].strip(),
            'invalid reviewed content')
    require(request['route'] in routing['parents'] and catalog.valid_url(request['parent']),
            'bad archive root')
    if request['status'] in ('resolved','retired'):
        require(request['previous'] and request['previous'] in {a.get('href') for a in root.iter('a')}
                and request['route']==('verified' if request['status']=='resolved' else 'retired'),
                'invalid decision transition')
    else:
        require(not request['previous'] and request['route']==request['category']
                and request['status']==(request['category'] if request['category'] in ('pending','conflict') else 'verified'),
                'invalid initial status')
    wiki.guard(request)
    caption=folded(title)
    content=rsi.fingerprint(normalized_xml(root)[1:])
    url=wiki.find(request)
    expected=None
    created=False
    with closing(history(path)) as db:
        with db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT * FROM journal WHERE pin=?',(pin,)).fetchone()
            if not row and request.get('claims') and db.execute(
                    "SELECT 1 FROM sqlite_schema WHERE name='curated'").fetchone():
                for member in request['claims']:
                    require(not db.execute("SELECT 1 FROM curated WHERE space=? AND claim=? AND active=1",
                            (request['space_id'],member['claim'])).fetchone(),
                            'case already covered; repeat the lookup')
            related=db.execute("""SELECT * FROM journal WHERE space=? AND pin!=?
                AND (item=? OR (parent=? AND caption=?) OR content=?) ORDER BY rowid""",
                (request["space_id"],pin,request['item'],request['parent'],caption,content)).fetchall()
            if request['previous']:
                own=[r for r in related if r['item']==request['item']]
                require(own and own[-1]['url']==request['previous'] and own[-1]['state']=='indexed'
                        and own[-1]['status']!='retired','previous page must be the latest active record')
                require(not any(r['status']==request['status'] or r['content']==content for r in related),
                        'state or body already recorded')
            elif related:
                require(url and all(r['url']==url and r['state']=='indexed' and r['content']==content
                            for r in related),'possible duplicate, inspect prior records')
            if row:
                require(url and (not row["url"] or row["url"]==url),
                        'ambiguous create or missing page, inspect the wiki before retrying')
            else:
                # Nothing is reserved until all definite local failures and preflights pass.
                if url:
                    wiki.verify(request,url)
                else:
                    wiki.preflight(request)
                db.execute('INSERT INTO journal VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                    (pin,request['space_id'],request['parent'],request['item'],caption,content,
                     'reserved',url,None,request['status'],int(time.time())))
        if not url:
            expected=wiki.create(request)
            created=True
            for delay in (0.4,1,3):
                time.sleep(delay)
                url=wiki.find(request)
                if url:
                    break
            require(url,'created page not yet visible, recheck by the same plan')
        revision=wiki.verify(request,url,expected)
        with db:
            db.execute("UPDATE journal SET url=?,revision=?,state='verified' WHERE pin=?",(url,revision,pin))
        delta=wiki.index(url,revision)
        if request.get("title_key") and request['status']=='verified' and hasattr(wiki,'bind'):
            wiki.bind(request,url,revision)
        cfg=getattr(wiki,'src',{}).get("space_backup",{})
        if cfg.get("enabled") and str(cfg.get('space_id',request['space_id']))==request['space_id']:
            import kb_space
            delta["space_backup"]=kb_space.update(wiki.src)
            require(delta["space_backup"]["status"]=="current",
                    "page verified, space backup pending; retry with the same plan")
            if isinstance(wiki,Wiki):
                kb_space.confirm(wiki.src,url,revision,delta["space_backup"]["seq"])
        with db:
            if delta.get("space_backup"):
                db.execute("INSERT OR REPLACE INTO space_receipts VALUES(?,?,?,?)",
                           (pin,revision,delta["space_backup"]["seq"],int(time.time())))
            if request.get('claims'):
                learn_curation.record(db,request['space_id'],
                    [dict(x,url=url,revision=revision) for x in request['claims']],pin)
            if request.get('previous') and db.execute(
                    "SELECT 1 FROM sqlite_schema WHERE name='curated'").fetchone():
                db.execute('UPDATE curated SET active=0 WHERE space=? AND url=?',
                           (request['space_id'],request['previous']))
            # A read-back of an already indexed publication must not move its first-use boundary.
            indexed_at=row['updated'] if row and row['state']=='indexed' and row['revision']==revision else int(time.time())
            db.execute("UPDATE journal SET state='indexed',updated=? WHERE pin=?",(indexed_at,pin))
    return dict(pin=pin,url=url,created=created,revision=revision,status=request['status'],index=delta)


def main(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--rules',type=Path,default=DEFAULT)
    p.add_argument('--sources',type=Path,default=kb.CONFIG)
    p.add_argument('--journal',type=Path,default=Path.home()/'.codex/rsi-state/learn/archive.sqlite3')
    sub=p.add_subparsers(dest='mode',required=True)
    a=sub.add_parser('plan')
    a.add_argument('--bundle',required=True,type=Path)
    a.add_argument('--item',required=True)
    a.add_argument('--basis',required=True)
    a.add_argument('--draft',type=Path)
    a.add_argument('--previous')
    a.add_argument('--status',required=True,choices=sorted(RESULTS))
    a.add_argument('--out',type=Path,required=True)
    a=sub.add_parser('publish')
    a.add_argument('--plan',required=True,type=Path)
    a.add_argument('--pin',required=True)
    a.add_argument('--execute',action='store_true',required=True)
    a=sub.add_parser('bind')
    a.add_argument('--plan',required=True,type=Path)
    a.add_argument('--pin',required=True)
    a.add_argument('--bundle',type=Path,required=True)
    a.add_argument('--execute',action='store_true',required=True)
    sub.add_parser('status')
    args=p.parse_args(argv)
    if args.mode=='status':
        result=[]
        if args.journal.exists():
            with closing(sqlite3.connect(args.journal.resolve().as_uri()+'?mode=ro',uri=True)) as db:
                db.row_factory=sqlite3.Row
                saved=dict(db.execute("SELECT pin,seq FROM space_receipts")) if db.execute(
                    "SELECT 1 FROM sqlite_schema WHERE name='space_receipts'").fetchone() else {}
                result=[dict(r,backup_seq=saved.get(r['pin'])) for r in db.execute(
                    "SELECT pin,item,state,url,revision,status FROM journal ORDER BY updated")]
    else:
        src,sid,rules=config(args.rules,args.sources)
        if args.mode=='plan':
            data=checked_bundle(args.bundle)
            draft=args.draft.read_text(encoding='utf-8-sig') if args.draft else None
            request=plan(data,args.item,rules,args.status,args.basis,draft,args.previous)
            with args.out.open('x',encoding='utf8') as f:
                json.dump(request,f,ensure_ascii=False,indent=2)
            result=dict(pin=rsi.fingerprint(request),title=request['title'],parent=request['parent'],wrote_cloud=False)
        else:
            import os
            require(not os.environ.get('KB_REVIEW_OFFLINE'),'offline, publishing disabled')
            request=rsi.read(args.plan)
            api=Wiki(src,sid)
            if args.mode=='publish':
                result=archive(request,args.pin,rules,api,args.journal)
                if request.get('subjects'):
                    result['backlinks']=dict(status='review_required',targets=request['subjects']['targets'],
                                             next='learn links plan --from-archive')
            else:
                data=checked_bundle(args.bundle)
                require(rsi.fingerprint(request)==args.pin and rsi.fingerprint(data)==request['bundle']
                        and request['status']=='verified' and request['space_id']==sid
                        and request['source']==rules['source'] and rules['parents'][request['route']]==request['parent'],
                        'archive and review mismatch')
                items=[item for item in data['knowledge'] if item['id']==request['item']]
                require(len(items)==1 and args.journal.is_file(),'unknown archive')
                with closing(history(args.journal)) as db:
                    row=db.execute("""SELECT * FROM journal WHERE item=? AND space=?
                                   ORDER BY rowid DESC LIMIT 1""",(request['item'],sid)).fetchone()
                require(row and row['pin']==args.pin and row['state']=='indexed','no current receipt')
                api.guard(request)
                url=api.find(request)
                require(url==row['url'] and api.verify(request,url)==row['revision'],'archive changed')
                request['title_key']=catalog.digest(catalog.normalize(items[0]['title'])).hex()
                api.index(url,row['revision'])
                api.bind(request,url,row['revision'])
                result=dict(item=request['item'],url=url,wrote_cloud=False,revision=row['revision'])
    print(json.dumps(result,ensure_ascii=False))
    return 0
