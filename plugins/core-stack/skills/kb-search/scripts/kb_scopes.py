"""Scope filters and live or versioned evidence for authorized Wiki roots."""
from pathlib import Path
from contextlib import closing
from xml.etree import ElementTree as ET
from collections import defaultdict
import tempfile,sqlite3,os,re
import kb_catalog as cat


def sources(config):
    resolved=dict(config['sources'])
    for name,src in config['sources'].items():
        if src.get('type')!='feishu':continue
        space=src.get('space_backup',{})
        alias=space.get('alias') if space.get('enabled') else None
        if alias:
            if (alias in resolved or alias in ('local','all') or not re.fullmatch(r'[\w.-]+',alias)
                    or str(space['space_id']) not in {str(r['id']) for r in src['spaces']}):
                raise ValueError('invalid or duplicate space alias')
            resolved[alias]=dict(src,space_scope=str(space['space_id']),primary=name)
        for alias,url in src.get('roots',{}).items():
            if alias in resolved or alias in ('local','all') or not cat.valid_url(url):
                raise ValueError('invalid or duplicate root alias')
            resolved[alias]=dict(src,root_alias=alias,primary=name)
    return resolved


def memberships(src,version=None,stale=None):
    alias=src.get('root_alias')
    if not alias:return None
    path=Path(src['catalog']).expanduser().resolve()
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        if db.execute('PRAGMA application_id').fetchone()[0]!=0x4B425331:
            raise ValueError('wrong catalog')
        if version:
            if stale is not None:
                stale.update(u for (u,) in db.execute("""SELECT s.url FROM cloud_scope s
                    JOIN page_origin o USING(url) JOIN pages p USING(url)
                    WHERE root=? AND root_url=? AND lower(o.version)=lower(?) AND o.revision<>p.revision""",
                    (alias,src['roots'][alias],version)))
            sql="""SELECT s.url FROM cloud_scope s JOIN page_origin o USING(url)
                   JOIN pages p USING(url) WHERE root=? AND root_url=? AND o.revision=p.revision
                   AND lower(o.version)=lower(?)"""
            args=(alias,src['roots'][alias],version)
        else:
            sql="SELECT url FROM cloud_scope WHERE root=? AND root_url=?"
            args=(alias,src['roots'][alias])
        return {r[0] for r in db.execute(sql,args)}


def add_metadata(src,path,records):
    """Bind common metadata only when a volume has one unambiguous source scope."""
    origins=defaultdict(set)
    for item in records:
        for url in item['urls']:
            if not cat.valid_url(url):raise ValueError('invalid record URL')
            origins[url].add((str(item['manual'])[:100],str(item['version'])[:100]))
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=rw',uri=True)) as db,db:
        if db.execute('PRAGMA application_id').fetchone()[0]!=0x4B425331:raise ValueError('catalog')
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS page_origin(url TEXT PRIMARY KEY,manual TEXT,version TEXT,revision TEXT)')
        db.execute('DELETE FROM page_origin')
        for url,labels in origins.items():
            if len(labels)!=1:continue
            manual,version=next(iter(labels))
            db.execute('INSERT INTO page_origin SELECT url,?,?,revision FROM pages WHERE url=?',(manual,version,url))
        return db.execute('SELECT count(*) FROM page_origin').fetchone()[0]


def hydrate(src,path):
    import kb_restore
    if not src.get('recovery'):return 0
    with tempfile.TemporaryDirectory(dir=Path(path).resolve().parent) as tmp:
        _,spec=kb_restore.manifest(src,Path(tmp))
        return add_metadata(src,path,spec.get('sections',[]))


def label(src,hit):
    if not src.get('recovery') or not hit.get('revision'):return
    with closing(sqlite3.connect(Path(src['catalog']).resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='page_origin'").fetchone():return
        row=db.execute('SELECT manual,version FROM page_origin WHERE url=? AND revision=?',
                       (hit['url'],hit['revision'])).fetchone()
        if row:
            if row[0]:hit['manual']=row[0]
            if row[1]:hit['version']=row[1]


def live_scope(src,url,space,kinds=('docx',)):
    """Re-resolve ancestry for catalog-only reads. Reject shortcuts or moved documents."""
    import kb_cloud
    alias=src['root_alias'];root=src['roots'][alias]
    prefix=root.rsplit('/',1)[0]+'/'
    if not url.startswith(prefix):raise ValueError('tenant mismatch')
    first=n=kb_cloud.node(src,url,space)
    if n['obj_type'] not in kinds:raise ValueError('wrong object type')
    for depth in range(32):
        parent=n.get('parent_node_token')
        if not parent:break
        if prefix+parent==root:return first
        n=kb_cloud.node(src,prefix+parent,space)
    raise ValueError('outside selected root')


def check_connection(src):
    """Probe without user terms when no local hint would trigger a live read."""
    import kb_failover
    from kb_search import SearchError, call_lark
    if not kb_failover.enabled(src) or os.environ.get('KB_REVIEW_OFFLINE'):return
    ids=[s['id'] for s in src['spaces']]
    if not ids or not all(i.isdigit() for i in ids):raise ValueError('invalid wiki spaces')
    data=call_lark(src,'drive','+search','--query','','--space-ids',','.join(ids),
                   '--sort','edit_time','--page-size','1')
    if not isinstance(data.get('results'),list):raise SearchError('invalid_search_results')


def inspect_topic(src,topic,limit):
    """Use the same circuit as search. Producer terms remain on this computer."""
    import kb_failover
    return kb_failover.search(src,topic,limit,lambda: _inspect_live(src,topic,limit))


def _inspect_live(src,topic,limit):
    """Review without sending producer terms to a search provider. Check live page text locally."""
    import kb_cloud
    from kb_search import clip,compact,SearchError
    import kb_failover
    empty=dict(hits=[],more=False,coverage='indexed_terms')
    if os.environ.get('KB_REVIEW_OFFLINE'):return dict(empty,status='partial',warnings=['offline'])
    if src.get('space_scope'):
        src=dict(src,spaces=[x for x in src['spaces'] if str(x['id'])==src['space_scope']])
    ids={x['id']:x['name'] for x in src['spaces']}
    try:
        allowed=memberships(src)
        hints=cat.lookup(src['catalog'],ids,topic)
    except (KeyError,ValueError,sqlite3.Error,OSError):
        check_connection(src)
        raise
    if not allowed and not src.get('space_scope'):
        check_connection(src)
        return dict(empty,status='partial',warnings=['empty_scope'])
    import kb_sections
    visible={u:h for u,h in hints.items() if src.get('space_scope') or u in allowed}
    first=kb_sections.representatives(visible)
    candidates=[(u,visible[u]) for u in dict.fromkeys([*first,*visible])]
    if not candidates:check_connection(src)
    hits=[];errors=[]
    for url,entry in candidates[:limit]:
        try:
            if src.get('space_scope'):
                if entry[0]!=src['space_scope'] or not url.startswith(src['space_backup']['site']):
                    raise ValueError('unbound space')
                n=kb_cloud.node(src,url,entry[0])
                if n['obj_type']!='docx':raise ValueError('unexpected document type')
            else:
                n=live_scope(src,url,entry[0])
            doc=kb_cloud.get(src,'docs','+fetch','--doc',url,'--detail','with-ids','--doc-format','xml')['document']
            if doc.get('document_id')!=n['obj_token'] or str(doc['revision_id'])!=entry[2]:
                errors.append('stale_scope')
                continue
            root=ET.fromstring('<r>'+doc['content']+'</r>')
            term=topic.casefold()
            options=[]
            for block in root:
                if block.tag=='title':continue
                s=compact(''.join(block.itertext()))
                if term in s.casefold():
                    options.append((block.tag in ('p','table','pre'),s,block.get('id')))
            if options:
                part=next((r for r in options if r[0]),options[0])
                hit=dict(title=n['title'],kind='DOCX',space=ids[entry[0]],url=url,revision=entry[2],
                         match='body',excerpt=clip(part[1],[term]),block=part[2])
            else:
                title=compact(root.findtext('title',''))
                if cat.normalize(title)!=cat.normalize(topic) or cat.normalize(title)!=cat.normalize(n['title']):
                    errors.append('unconfirmed_heading')
                    continue
                # A page title confirms the source only. Never use it for a polarity claim.
                hit=dict(title=n['title'],kind='DOCX',space=ids[entry[0]],url=url,revision=entry[2],
                         match='title',excerpt=title)
            label(src,hit)
            hits.append(hit)
        except SearchError as exc:
            if str(exc) in kb_failover.TRANSIENT or str(exc) in kb_failover.DENIED:raise
            errors.append(str(exc))
        except Exception as exc:
            errors.append(type(exc).__name__)
    if len(candidates)>limit:errors.append('review_limit')
    return dict(hits=hits,more=len(candidates)>limit,status='partial' if errors else 'ok',
                coverage='indexed_terms',warnings=errors)
