"""Reviewed alternate titles. A pointer is never evidence of current access."""
from contextlib import closing
from pathlib import Path
import sqlite3
import re
import kb_catalog as cat


def key(title):
    return cat.digest(cat.normalize(title)).hex()


def bind(src,alias,url,revision,parent,title):
    if (not re.fullmatch(r"[a-f0-9]{64}",alias) or not cat.valid_url(url)
            or not cat.valid_url(parent) or url.rsplit("/",1)[0]!=parent.rsplit("/",1)[0]):
        raise ValueError("invalid alias target")
    path=Path(src["catalog"]).resolve()
    with closing(sqlite3.connect(path.as_uri()+"?mode=rw",uri=True)) as db,db:
        db.execute("PRAGMA trusted_schema=OFF")
        if db.execute("PRAGMA application_id").fetchone()[0]!=0x4B425331:
            raise ValueError('untrusted index')
        db.execute("BEGIN IMMEDIATE")
        match=db.execute("SELECT space,family FROM pages WHERE url=? AND revision=?",
                         (url,str(revision))).fetchone()
        if (not match or match[0] not in {s["id"] for s in src['spaces']}
                or match[1]!=cat.digest(match[0]+"/"+parent.split('/')[-1])):
            raise ValueError("unconfirmed page or revision")
        db.execute("""CREATE TABLE IF NOT EXISTS title_aliases (
            alias TEXT,url TEXT,parent TEXT,title TEXT,revision TEXT,PRIMARY KEY(alias,url))""")
        db.execute("INSERT OR REPLACE INTO title_aliases VALUES(?,?,?,?,?)",
                   (alias,url,parent.split('/')[-1],key(title),str(revision)))


def lookup(src,q,spaces,allowed):
    """Return only a unique in-scope alias at its indexed revision."""
    path=Path(src["catalog"]).resolve()
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        if (db.execute('PRAGMA application_id').fetchone()[0]!=0x4B425331 or not
            db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='title_aliases'").fetchone()):
            return None
        rows=db.execute("""SELECT a.url,p.space,a.parent,a.title,a.revision,p.family
            FROM title_aliases a JOIN pages p ON p.url=a.url AND p.revision=a.revision
            WHERE alias=?""",(key(q),))
        entries=[r[:5] for r in rows if r[1] in spaces and cat.valid_url(r[0]) and
                 (allowed is None or r[0] in allowed) and cat.digest(r[1]+"/"+r[2])==r[5]]
        return entries[0] if len(entries)==1 else None


def verify(src,entry,spaces):
    import kb_search as kb
    import kb_scopes
    url,space,parent,title,rev=entry
    if src.get('root_alias'):
        n=kb_scopes.live_scope(src,url,space)
    else:
        import kb_cloud
        n=kb_cloud.node(src,url,space)
    if (n['obj_type']!='docx' or n.get("parent_node_token")!=parent
            or n['node_type']!='origin' or key(n['title'])!=title):
        raise kb.SearchError('stale_title_alias')
    doc=kb.call_lark(src,"docs","+fetch","--doc",url,"--scope","outline",
                     "--max-depth","1","--doc-format","xml")["document"]
    if doc.get("document_id")!=n["obj_token"] or str(doc.get('revision_id'))!=rev:
        raise kb.SearchError('stale_title_alias')
    return dict(title=n["title"],url=url,space=spaces[space],kind='DOCX',revision=rev,
                via='verified_title_alias',match='title',excerpt=n['title'])
