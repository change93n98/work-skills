"""Transactional deltas for the optional per-source Wiki catalog (Python 3.10+)."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kb_catalog as cat
import kb_search as kb


def connect(path):
    path = Path(path).expanduser()
    if not path.is_absolute() or not path.is_file():
        raise ValueError("missing catalog")
    db = sqlite3.connect(path.resolve().as_uri()+"?mode=rw", uri=True, timeout=12)
    db.execute("PRAGMA trusted_schema=OFF")
    if (db.execute("PRAGMA application_id").fetchone()[0] != 0x4B425331 or
            db.execute("PRAGMA user_version").fetchone()[0] != cat.VERSION):
        db.close()
        raise ValueError("unsupported catalog")
    db.executescript("""
        CREATE INDEX IF NOT EXISTS postings_page ON postings(page);
        CREATE INDEX IF NOT EXISTS context_page ON context(page);
        CREATE TABLE IF NOT EXISTS retired(url TEXT PRIMARY KEY,space TEXT,revision INTEGER);
        CREATE TABLE IF NOT EXISTS affected(url TEXT PRIMARY KEY,space TEXT,stamp INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS observed(url TEXT PRIMARY KEY,space TEXT,stamp INTEGER NOT NULL);
    """)
    return db


def apply(records, path, allowed, *, source=None):
    """Only explicit tombstones remove entries. Compare revisions inside one transaction."""
    summary = dict(inserted=0, updated=0, unchanged=0, stale=0, removed=0)
    allowed = set(map(str, allowed))
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        import kb_sections
        kb_sections.ensure(db)
        tracking=bool(source and source.get('snapshots',{}).get('enabled'))
        if tracking:
            db.execute("""CREATE TABLE IF NOT EXISTS unplaced(
                url TEXT PRIMARY KEY,ancestor TEXT,space TEXT,parent TEXT,revision TEXT)""")
        for r in records:
            space, url = str(r["space_id"]), r["url"]
            rev = str(r["revision"])
            if (space not in allowed or not space.isdigit() or not cat.valid_url(url)
                    or not rev.isdigit() or len(rev)>18):
                raise ValueError("invalid or out-of-scope delta")
            prior = db.execute("SELECT id,space,revision,family FROM pages WHERE url=?", (url,)).fetchone()
            retired = db.execute("SELECT space,revision FROM retired WHERE url=?", (url,)).fetchone()
            if (prior and prior[1]!=space) or (retired and retired[0]!=space):
                raise ValueError("space changed; review the source binding")
            delete = r.get("deleted", False)
            if not isinstance(delete, bool):
                raise ValueError("deleted must be a boolean")
            if ((prior and int(rev)<int(prior[2])) or (retired and int(rev)<=int(retired[1]))):
                summary["stale"] += 1
                continue
            if source and source.get("space_backup",{}).get("enabled"):
                import kb_space
                kb_space.enqueue(db,source,r)
            parent = r.get("parent") or url
            family = cat.digest(space+"/"+parent)
            if prior and not delete and int(rev)==int(prior[2]) and family==prior[3] and not r.get('refresh_context'):
                summary["unchanged"] += 1
                continue
            if prior:
                for table in ("postings","context","heading_stats"):
                    db.execute("DELETE FROM "+table+" WHERE page=?", (prior[0],))
                db.execute("DELETE FROM pages WHERE id=?", (prior[0],))
            scoped=db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='cloud_scope'").fetchone()
            if scoped:
                former=db.execute("SELECT root FROM cloud_scope WHERE url=?",(url,)).fetchone()
                prefix=url.rsplit('/',1)[0]+'/'
                ancestor=prefix+parent
                inherited=db.execute("SELECT root,root_url FROM cloud_scope WHERE url=? OR root_url=? LIMIT 1",
                                     (ancestor,ancestor)).fetchone()
                if source:
                    root_match=next(((alias,link) for alias,link in source.get('roots',{}).items() if link==ancestor),None)
                    inherited=root_match or inherited
                if not delete and inherited:
                    db.execute("INSERT OR REPLACE INTO cloud_scope VALUES(?,?,?,?)",(url,*inherited,parent))
                else:
                    db.execute("DELETE FROM cloud_scope WHERE url=?",(url,))
                # The outbox and the changed postings are inseparable, including explicit removals.
                if source and source.get('snapshots',{}).get('enabled'):
                    import kb_snapshot
                    root=(former[0] if former else None) if delete else (inherited[0] if inherited else None)
                    kb_snapshot.enqueue(db,source,r,root)
                    if root or delete:
                        db.execute('DELETE FROM unplaced WHERE url=?',(url,))
                    elif url!=source['snapshots']['url'] and url not in source.get('roots',{}).values():
                        db.execute('INSERT OR REPLACE INTO unplaced VALUES(?,?,?,?,?)',
                                   (url,ancestor,space,parent,rev))
                if delete and db.execute("SELECT 1 FROM sqlite_schema WHERE name='page_origin'").fetchone():
                    db.execute('DELETE FROM page_origin WHERE url=?',(url,))
            if delete:
                db.execute("INSERT OR REPLACE INTO retired VALUES(?,?,?)",(url,space,int(rev)))
                summary["removed"] += int(bool(prior))
                continue
            terms,context=cat.terms(r["xml"])
            context.update(cat.context_terms(r.get("context") or ""))
            db.execute("DELETE FROM retired WHERE url=?",(url,))
            page=db.execute("INSERT INTO pages(id,url,space,family,revision) VALUES(?,?,?,?,?)",
                            (prior[0] if prior else None,url,space,family,rev)).lastrowid
            db.executemany("INSERT INTO postings VALUES(?,?,?)",((key,page,v) for key,v in terms.items()))
            db.executemany("INSERT INTO context VALUES(?,?)",((cat.digest(w),page) for w in context))
            kb_sections.write(db,page,r["xml"])
            summary["updated" if prior else "inserted"]+=1
        if tracking and db.execute("SELECT 1 FROM sqlite_schema WHERE name='cloud_scope'").fetchone():
            import kb_snapshot
            # Child events can arrive in any order. Only resolve under an authorized ancestor.
            while True:
                ready=db.execute("""SELECT u.url,u.space,u.parent,u.revision,c.root,c.root_url
                    FROM unplaced u JOIN cloud_scope c ON c.url=u.ancestor
                    JOIN pages p ON p.url=u.url AND p.revision=u.revision""").fetchall()
                eligible=[item for item in ready if source.get('roots',{}).get(item[4])==item[5]]
                if not eligible:break
                for url,space,parent,rev,alias,root_url in eligible:
                    db.execute('INSERT OR REPLACE INTO cloud_scope VALUES(?,?,?,?)',(url,alias,root_url,parent))
                    db.execute('DELETE FROM unplaced WHERE url=?',(url,))
                    kb_snapshot.enqueue(db,source,dict(url=url,space_id=space,revision=rev),alias)
    return summary


def fetch(src, url, space):
    if not cat.valid_url(url) or space not in {s['id'] for s in src['spaces']}:
        raise ValueError("unconfirmed wiki scope")
    def get_node(address):
        info=kb.call_lark(src,"wiki","+node-get","--node-token",address,"--space-id",space)
        return info.get("node",info)
    n=get_node(url)
    if n.get('node_type')=='shortcut' and src.get('space_backup',{}).get('enabled'):
        import kb_space
        origin=kb_space.binding(src)
        if not url.startswith(origin['site']) or origin['space_id']!=space or n.get('node_token')!=url.rsplit('/',1)[1]:
            raise ValueError("unconfirmed shortcut")
        # The compact response can omit origin_space_id. Recheck the native record.
        row=kb_space.node_at(src,n['node_token'])
        if row['kind']!='shortcut' or row['url']!=url or row['obj']!=n.get('obj_token'):
            raise ValueError('shortcut changed')
        return dict(url=url,space_id=space,parent=row['parent'],kind='shortcut',revision=0)
    if ((src.get('snapshots',{}).get('enabled') or src.get('space_backup',{}).get('enabled')) and n.get('obj_type')=='file'
            and n.get('node_type')=='origin' and str(n.get('space_id'))==space
            and n.get('node_token')==url.rsplit('/',1)[1]):
        return dict(url=url,space_id=space,parent=n.get('parent_node_token'),kind='file',revision=0)
    if (str(n.get('space_id'))!=space or n.get('node_type')!='origin'
            or n.get('node_token')!=url.rsplit('/',1)[1] or n.get('obj_type')!='docx'):
        raise ValueError("unconfirmed wiki node")
    parent=n.get("parent_node_token")
    name=""
    if parent:
        p=get_node(parent)
        if str(p.get('space_id'))!=space or p.get('node_token')!=parent:
            raise ValueError("unconfirmed parent")
        name=p['title']
    d=kb.call_lark(src,"docs","+fetch","--doc",url,"--doc-format","xml","--detail","with-ids")['document']
    if not d.get('document_id') or d['document_id']!=n.get('obj_token'):
        raise ValueError("unexpected remote identity")
    return dict(url=url,space_id=space,parent=parent or url,revision=d['revision_id'],
                context=name,xml=d["content"])


def apply_live(src,item):
    if item.get('kind')=='shortcut':
        import kb_space
        with closing(connect(src['catalog'])) as db,db:
            kb_space.enqueue(db,src,item)
        return dict(inserted=0,updated=0,stale=0,unchanged=1)
    if item.get('kind')!='file':
        return apply([item],src['catalog'],[t['id'] for t in src['spaces']],source=src)
    import kb_snapshot
    ancestor=item['url'].rsplit('/',1)[0]+'/'+(item.get('parent') or '')
    with closing(connect(src['catalog'])) as db,db:
        if src.get("space_backup",{}).get("enabled"):
            import kb_space
            kb_space.enqueue(db,src,item)
        if src.get('snapshots',{}).get('enabled'):
            found=db.execute("SELECT root FROM cloud_scope WHERE url=? OR root_url=? LIMIT 1",
                             (ancestor,ancestor)).fetchone()
            alias=next((k for k,v in src.get('roots',{}).items() if v==ancestor),None)
            kb_snapshot.enqueue(db,src,item,alias or (found[0] if found else None))
    return dict(inserted=0,updated=0,stale=0,unchanged=1)


def recent(src, limit=3, seed=False, *, catch_up=False):
    """A bounded sweep per task. Pending revisions survive network or process failures."""
    ids={e['id']:e['name'] for e in src['spaces']}
    if not ids or not all(i.isdigit() for i in ids):
        raise ValueError('invalid wiki spaces')
    path=src['catalog']
    discovered={}
    cursor=""
    if catch_up:
        with closing(connect(path)) as db,db:
            db.execute("CREATE TABLE IF NOT EXISTS sweep(id INTEGER PRIMARY KEY,cursor TEXT)")
            row=db.execute("SELECT cursor FROM sweep WHERE id=1").fetchone()
            if row:cursor=row[0]
    more=False
    for _ in range(3):
        try:
            data=kb.call_lark(src,"drive","+search","--query","","--space-ids",",".join(ids),
                              "--sort","edit_time","--page-size","15",*(["--page-token",cursor] if cursor else []))
        except kb.SearchError as exc:
            if cursor and catch_up and str(exc) in ("feishu_validation","feishu_api_error"):
                with closing(connect(path)) as db,db:
                    db.execute("DELETE FROM sweep WHERE id=1")
            raise
        if not isinstance(data.get("results"),list):
            raise kb.SearchError("invalid_search_results")
        for item in data['results']:
            hit=kb.cloud_hit(item,ids)
            if not hit or hit['kind']!='DOCX' and not (
                    hit['kind']=='FILE' and (src.get('space_backup',{}).get('enabled') or
                       src.get('snapshots',{}).get('enabled') and not hit['title'].startswith('kb8-'))):
                continue
            meta=item['result_meta']
            space=kb.parse_qs(kb.urlsplit(meta['url']).query)['visible_space_id'][0]
            stamp=int(meta.get('update_time') or 0)
            if stamp>0:
                discovered[hit['url']]=(space,stamp)
        more=bool(data.get("has_more"))
        cursor=data.get('page_token')
        with closing(connect(path)) as db:
            known=any(db.execute("SELECT 1 FROM observed WHERE url=? AND space=? AND stamp>=?",
                                 (url,space,stamp)).fetchone() for url,(space,stamp) in discovered.items())
        if not more or not cursor or known:
            break
    result=dict(pages_seen=len(discovered),changed=0,unchanged=0,failed=0,more=more,
                window_limited=more and not known)
    with closing(connect(path)) as db:
        with db:
            if catch_up:
                if result['window_limited'] and cursor:
                    db.execute("INSERT OR REPLACE INTO sweep VALUES(1,?)",(cursor,))
                else:
                    db.execute("DELETE FROM sweep WHERE id=1")
            for url,(space,stamp) in discovered.items():
                if seed:
                    # Explicit initialization only, for a freshly built local index.
                    exists=db.execute("SELECT 1 FROM pages WHERE space=? AND url=?",(space,url)).fetchone()
                    if exists:
                        db.execute("INSERT OR IGNORE INTO observed VALUES(?,?,?)",(url,space,stamp))
                db.execute("""INSERT INTO affected SELECT ?,?,? WHERE NOT EXISTS(
                    SELECT 1 FROM observed WHERE url=? AND space=? AND stamp>=?)
                    ON CONFLICT(url) DO UPDATE SET stamp=max(affected.stamp,excluded.stamp),space=excluded.space""",
                    (url,space,stamp,url,space,stamp))
        todo=db.execute("SELECT url,space,stamp FROM affected ORDER BY stamp DESC LIMIT ?",(limit,)).fetchall()
        for url,space,stamp in todo:
            try:
                item=fetch(src,url,space)
                counts=apply_live(src,item)
                if counts['stale']:
                    raise ValueError("stale remote data")
                with db:
                    db.execute("INSERT OR REPLACE INTO observed VALUES(?,?,?)",(url,space,stamp))
                    db.execute("DELETE FROM affected WHERE url=? AND stamp<=?",(url,stamp))
                result['changed']+=counts['inserted']+counts['updated']
                result['unchanged']+=counts['unchanged']
            except (kb.SearchError,ValueError,TypeError,KeyError,OSError,sqlite3.Error,cat.ET.ParseError) as exc:
                result['failed']+=1
                if isinstance(exc,kb.SearchError) and src.get('failover',{}).get('enabled'):
                    import kb_failover
                    if str(exc) in kb_failover.TRANSIENT:
                        result['unavailable']=str(exc)
                        break
        result['pending']=db.execute("SELECT count(*) FROM affected").fetchone()[0]
    return result


def with_vault(src,result,*,force=False):
    """A local replica can lag without interrupting live search, snapshot commits or review."""
    if src.get('vault',{}).get('enabled'):
        try:
            import kb_vault
            result['vault']=kb_vault.update(src,result.get('snapshot'),force=force)
        except Exception as exc:
            result['vault']=dict(status='pending',problem=type(exc).__name__,retry=True)
    if src.get('space_backup',{}).get('enabled'):
        try:
            import kb_space
            result['space_backup']=kb_space.update(src)
        except Exception as exc:
            result['space_backup']=dict(status='pending',reason=type(exc).__name__,retry=True)
    return result


def with_snapshot(src,result,*,force=False):
    """A snapshot failure cannot undo a successful index transaction."""
    if src.get('snapshots',{}).get('enabled'):
        try:
            import kb_snapshot
            result['snapshot']=kb_snapshot.flush(src)
        except Exception as exc:
            result['snapshot']=dict(error=type(exc).__name__,retry=True)
    return with_vault(src,result,force=force)


def refresh(config, names, seed=False):
    sources=json.loads(Path(config).read_text(encoding="utf-8-sig"))["sources"]
    results={}
    for name in names:
        try:
            src=sources[name]
            if src['type']!='feishu' or not src.get('catalog'):
                raise ValueError('no catalog')
            import kb_failover
            if not seed and kb_failover.enabled(src):
                results[name]=kb_failover.route(src)
            else:
                results[name]=with_snapshot(src,recent(src,seed=seed))
        except Exception as exc:
            results[name]=dict(error=type(exc).__name__,failed=1)
    return results
