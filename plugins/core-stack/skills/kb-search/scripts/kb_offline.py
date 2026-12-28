"""Build a separate offline search index exclusively from a verified restoration."""
from pathlib import Path
from contextlib import closing
from xml.etree import ElementTree as ET
import hashlib
import json
import os
import re
import sqlite3
import tempfile

import kb_catalog as cat
import kb_scopes
import kb_sections


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def visible(title,xml):
    elem=ET.fromstring('<r>'+xml+'</r>')
    textblocks=[title]
    for block in elem:
        # Inline formatting must not split words, nor join neighboring table cells.
        if block.tag=='table':
            textblocks.extend(''.join(c.itertext()) for c in block.iter() if c.tag in ('td','th'))
        else:
            for br in block.iter('br'):br.text=' '
            textblocks.append(''.join(block.itertext()))
    return '\n'.join(textblocks)


def rank_document(url,alias,title,body,rev,snapshot,query,words,hint):
    from kb_search import clip,compact
    title_key=cat.normalize(title)
    matches=[s for s in body.splitlines() if query in cat.normalize(s)]
    line=next((s for s in matches if len(compact(s))>len(query)+12),None)
    line=line or next((s for s in matches),None) or next((s for s in body.splitlines() if words[0] in cat.normalize(s)),title)
    score=(hint[4] if hint else 0, max(hint[3] if hint else 0,6 if query==title_key else 3 if query in title_key else 0),
           bool(matches),min(len(matches),20))
    hit=dict(title=title,url=url,space=alias,
             match='body' if matches else 'document',excerpt=clip(line,words),
             revision=rev,via='offline_snapshot',snapshot=snapshot)
    return score,hit


def rebuild(root):
    root=Path(root).resolve()
    view=root/'wiki-current'
    inv=load(view/'inventory.json')
    items=inv['pages']; summary=inv['summary']
    if len(items)!=summary['pages']:raise ValueError('incomplete inventory')
    names={page['node']:page['title'] for page in items.values()}
    metadata=load(view/'source-map.json')
    origins=metadata['roots']
    rendered=[]
    def records():
        for url,page in sorted(items.items()):
            if page['kind']!='docx':continue
            token=page['node']
            if (not re.fullmatch('[a-zA-Z0-9_-]+',token) or not cat.valid_url(url)
                    or token!=url.rsplit('/',1)[-1] or page['root'] not in origins):
                raise ValueError('invalid page origin')
            path=view/'pages'/token/'document.xml'
            if not path.resolve().is_relative_to(view.resolve()):raise ValueError('external page')
            raw=path.read_bytes()
            if hashlib.sha256(raw).hexdigest()!=page['xml_sha']:raise ValueError('damaged recovered XML')
            xml=raw.decode('utf8')
            parent=names.get(page['parent'],'')
            yield dict(url=url,revision=page['revision'],xml=xml,space_id=page['space_id'],
                       parent=page['parent'],context=parent)
            text=visible(page['title'],xml)
            rendered.append((url,page['root'],token,page['title'],parent,text,cat.normalize(text)))
    dest=view/'offline.sqlite'
    if dest.exists():
        with closing(sqlite3.connect(dest.as_uri()+'?mode=ro',uri=True)) as check:
            if check.execute("PRAGMA application_id").fetchone()[0]!=0x4B425331:
                raise ValueError("unrelated index at output")
    with tempfile.TemporaryDirectory(dir=view) as tmp:
        temp=Path(tmp)/'offline.db'
        info=cat.build(records(),temp,allow_empty=True)
        if info['pages']!=summary['documents']:raise ValueError('unindexed pages')
        with closing(sqlite3.connect(temp)) as db,db:
            db.executescript("""
                CREATE TABLE cloud_scope(url TEXT PRIMARY KEY,root TEXT,root_url TEXT,parent TEXT);
                CREATE TABLE offline_docs(url TEXT PRIMARY KEY,root TEXT,node TEXT,title TEXT,context TEXT,
                    body TEXT,normalized TEXT);
                CREATE TABLE recovered(version TEXT);
                CREATE TABLE offline_alias(alias TEXT,url TEXT,PRIMARY KEY(alias,url));
            """)
            db.execute('INSERT INTO recovered VALUES(?)',(summary['version'],))
            db.executemany('INSERT INTO offline_alias VALUES(?,?)',
                           ((k,u) for u,p in items.items() for k in p.get('aliases',[]) if p['kind']=='docx'))
            db.executemany('INSERT INTO offline_docs VALUES(?,?,?,?,?,?,?)',rendered)
            db.executemany('INSERT INTO cloud_scope VALUES(?,?,?,?)',
                           ((u,p['root'],origins[p['root']],p['parent']) for u,p in items.items() if p['kind']=='docx'))
        info['bindings']=kb_scopes.add_metadata(None,temp,metadata.get('sections',[]))
        with closing(sqlite3.connect(temp)) as db:
            if db.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('bad index')
            info['integrity']='ok'
        os.replace(temp,dest)
    return info


def order(found,hints,q,prefer,limit):
    found.sort(key=lambda pair:pair[1]['url'])
    found.sort(key=lambda pair:pair[0],reverse=True)
    return kb_sections.reorder([h for _,h in found],hints,q,prefer)[:limit]


def offline(src,q,limit,version=None,prefer=''):
    """Local keyword evidence, with no calls to search, identity APIs or Feishu."""
    view=Path(src['root']).expanduser().resolve()/'wiki-current'
    catalog=view/'offline.sqlite'
    if not catalog.is_file():raise ValueError('offline index missing; rebuild it first')
    summary=load(view/'inventory.json')['summary']
    query=cat.normalize(q);words=list(dict.fromkeys(query.split()))
    if not words:raise ValueError('empty query')
    found=[]
    with closing(sqlite3.connect(catalog.as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        if (db.execute("PRAGMA application_id").fetchone()[0]!=0x4B425331 or
            db.execute('SELECT version FROM recovered').fetchone()[0]!=summary['version']):
            raise ValueError('index is for another snapshot')
        spaces={r[0] for r in db.execute('SELECT DISTINCT space FROM pages')}
        hints=cat.lookup(catalog,spaces,q,prefer)
        two_names=db.execute("SELECT 1 FROM sqlite_schema WHERE name='offline_alias' AND type='table'").fetchone()
        alts=set()
        if two_names:
            sql="""SELECT a.url FROM offline_alias a JOIN offline_docs d USING(url)
                   LEFT JOIN page_origin o USING(url) WHERE a.alias=?"""
            params=[cat.digest(query).hex()]
            if version:sql+=' AND lower(o.version)=lower(?)';params.append(version)
            if src.get('root_alias'):sql+=' AND d.root=?';params.append(src['root_alias'])
            alts={r[0] for r in db.execute(sql,params)}
        filters=['instr(d.normalized,?)>0' for _ in words]
        args=words[:]
        if len(alts)==1:
            filters=['(('+' AND '.join(filters)+') OR d.url=?)']
            args.append(next(iter(alts)))
        if version:filters.append('lower(o.version)=lower(?)');args.append(version)
        if src.get('root_alias'):filters.append('d.root=?');args.append(src['root_alias'])
        sql="""SELECT d.url,d.root,d.node,d.title,d.context,d.body,p.revision,o.manual,o.version
               FROM offline_docs d JOIN pages p USING(url) LEFT JOIN page_origin o USING(url)
               WHERE """+' AND '.join(filters)
        for url,alias,node,title,parent,body,rev,manual,ver in db.execute(sql,args):
            if not re.fullmatch('[a-zA-Z0-9_-]+',node):raise ValueError('bad page id')
            hint=hints.get(url)
            score,hit=rank_document(url,alias,title,body,rev,summary['version'],query,words,hint)
            if len(alts)==1 and url in alts and query not in cat.normalize(body):
                hit.update(match='title',excerpt=title,matched_by='reviewed_alias')
                score=(0,6,True,1)
            hit['path']=str(view/'pages'/node/'reading.md')
            if manual:hit['manual']=manual
            if ver:hit['version']=ver
            found.append((score,hit))
        hits=order(found,hints,q,prefer,limit)
        for h in hits:
            if h['url'] in hints and hints[h['url']][3]>=4:
                text=db.execute('SELECT body FROM offline_docs WHERE url=?',(h['url'],)).fetchone()[0]
                kb_sections.annotate(h,text,q,prefer)
    detail=kb_sections.describe(hits,hints)
    return dict(status='ok',snapshot=summary['version'],matched=len(found),more=len(found)>limit,
                **({'disambiguation':detail} if detail else {}),hits=hits)
