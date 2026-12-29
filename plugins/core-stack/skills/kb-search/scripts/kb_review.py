"""Minimal, local knowledge observations. No raw query history or snippets in the skill ledger."""
from pathlib import Path
from contextlib import closing
import hashlib
import json
import re
import sqlite3
import time
from urllib.parse import urlsplit

STATE = Path.home()/".codex"/"rsi-state"/"knowledge"
TASK = re.compile(r"(?:auto|direct)-[0-9a-f]{20}")
SAFE = re.compile(r"[\w.#+-][\w.#+ \-]{0,95}", re.UNICODE)


def label(value):
    if (not isinstance(value, str) or not SAFE.fullmatch(value)
            or re.search(r"(?i)(?:bearer\s|gh[pousr]_|sk-[a-z0-9]{12}|[a-f0-9]{48}|(?:\d+\.){3}\d+|AKIA[A-Z0-9]{16})", value)):
        raise ValueError("Use a short, non-sensitive topic or skip evidence capture")
    return value.strip()


def uid(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def valid_task(t):
    if not TASK.fullmatch(t):
        raise ValueError("invalid task ID")
    return t


def connect(state):
    state.mkdir(parents=True,exist_ok=True,mode=0o700)
    db=sqlite3.connect(state/"knowledge.sqlite3",timeout=15)
    db.row_factory=sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS observations(task TEXT, signature TEXT, data TEXT,
            PRIMARY KEY(task,signature));
        CREATE TABLE IF NOT EXISTS reviews(task TEXT PRIMARY KEY, status TEXT, result TEXT, ended INTEGER);
        CREATE TABLE IF NOT EXISTS proposals(id TEXT PRIMARY KEY, topic TEXT, kind TEXT, scope TEXT,
            first_task TEXT, last_task TEXT, status TEXT DEFAULT 'pending');
        CREATE TABLE IF NOT EXISTS occurrences(id TEXT,task TEXT,sample TEXT, PRIMARY KEY(id,task));
        CREATE TABLE IF NOT EXISTS samples(id TEXT,task TEXT,sample TEXT,PRIMARY KEY(id,task,sample));
        INSERT OR IGNORE INTO samples SELECT id,task,sample FROM occurrences WHERE sample IS NOT NULL;
    """)
    return db


def stage(state,t,events):
    valid_task(t)
    with closing(connect(state)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM reviews WHERE task=?",(t,)).fetchone():
            raise ValueError("task already closed")
        before=db.total_changes
        for e in events:
            db.execute("INSERT OR IGNORE INTO observations VALUES(?,?,?)",
                       (t,uid(e),json.dumps(e,ensure_ascii=False,allow_nan=False)))
        return db.total_changes-before


def claim(text,term):
    """Conservative polarity hints for one literal setting, never automatic adjudication."""
    if term.casefold() not in text.casefold():return None
    parts=re.split(r"[。；;\n]",text.replace(chr(96),""))
    polar=set()
    key=r"(?<![a-zA-Z0-9_])"+re.escape(term)+r"(?![a-zA-Z0-9_])"
    for s in parts:
        if not re.search(key,s,re.I):continue
        if re.search(r"(?:无需|不需要|不必|禁止|不允许|不能|不得).{0,12}"+key+
                     r"|"+key+r".{0,15}(?:无需|不需要|不必|禁止|不得|not required|must not|optional|(?:=|为|is )\s*false)"
                     r"|(?:do not|must not|no need to|need not).{0,24}"+key,s,re.I):
            polar.add("negative")
        elif re.search(r"(?:必须|需要|应当|务必|must|require[sd]?).{0,18}"+key+
                       r"|"+key+r".{0,14}(?:必须|需要|必须配置|is required|must|(?:=|为|is )\s*true)",s,re.I):
            polar.add("positive")
    return next(iter(polar)) if len(polar)==1 else None


def citation(hit,src,alias):
    if hit.get("match") not in ("line","body","title","document"):return None
    ref=dict(source=alias)
    if src["type"] in ("local","snapshot"):
        if src["type"]=="snapshot":
            ref['snapshot']=hit.get('snapshot')
            ref['revision']=hit.get('revision')
        root=Path(src['root']).expanduser().resolve()
        p=Path(hit['path']).resolve()
        if not p.is_relative_to(root) or not p.is_file():return None
        ref.update(location=p.relative_to(root).as_posix(),line=hit.get("line"),
                   sha256=hashlib.sha256(p.read_bytes()).hexdigest())
        if hit.get("pdf_page"):ref["pdf_page"]=hit["pdf_page"]
    elif src["type"]=="feishu":
        url=hit["url"]
        if not re.fullmatch(r"https://[\w.-]+\.(?:feishu\.cn|larksuite\.com)/wiki/[\w-]+",url):
            return None
        ref.update(location=url,revision=hit.get('revision'))
        if hit.get('via')=='offline_snapshot':ref['snapshot']=hit.get('snapshot')
        if hit.get('block'):ref['block']=hit['block']
    else:return None
    for key in ('manual','version'):
        val=hit.get(key)
        if isinstance(val,str) and val and len(val)<=100 and '\n' not in val:ref[key]=val
    return ref


def observe(report,sources,origin=None):
    topic=label(report["query"])
    refs=[];statuses=[];names=[];candidates=0;backups={}
    for alias,info in sorted(report['sources'].items()):
        names.append(label(alias))
        statuses.append('partial' if info.get('mode')=='backup' else info['status'])
        if info.get('mode')=='backup':
            backups[alias]={k:info[k] for k in ('snapshot','snapshot_seq','snapshot_time','roots','reason') if k in info}
        for hit in info.get('hits',[]):
            candidates+=1
            ref=citation(hit,sources[alias],alias)
            if ref:
                if hit['match'] in ('line','body'):
                    ref['polarity']=claim(hit.get('excerpt',''),topic)
                refs.append(ref)
    if not names:raise ValueError("empty scope")
    version=label(report["version_filter"]) if report.get("version_filter") else ""
    return dict(topic=topic,sources=names,version_filter=version,complete=all(s=="ok" for s in statuses),
                coverage=sorted({r.get('coverage','search') for r in report['sources'].values()}),
                candidates=candidates,refs=refs,origin=origin or {},
                **({'backups':backups} if backups else {}))


def capture(task,report,sources,state=STATE):
    valid_task(task)
    if task.startswith('direct-'):
        if not (state/'open'/task).is_file():raise ValueError('unknown direct task')
    else:
        with closing(sqlite3.connect((state.parent/'ledger.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)) as ledger:
            event=ledger.execute('SELECT receipt,completion FROM tasks WHERE task=?',(task,)).fetchone()
            if not event or event[1] is not None or json.loads(event[0])['check'] not in (
                    'codex-skill-use','agy-skill-use','agent-skill-use'):
                raise ValueError("unknown skill task")
    return stage(state,task,[observe(report,sources)])


def direct(report, sources):
    """Standalone CLI opt-in. Delegate only to the user's installed local bridge."""
    import sys
    import uuid
    home=Path.home()/".codex"
    cfg=home/"kb-search"/"automation.json"
    adapter=home/"rsi-auto"/"scripts"
    if not cfg.exists() or not (adapter/"knowledge.py").exists():
        return
    if json.loads(cfg.read_text(encoding="utf-8-sig")).get('direct') is not True:
        return
    sys.path.insert(0,str(adapter))
    import knowledge
    t='direct-'+uuid.uuid4().hex[:20]
    stage(STATE,t,[observe(report,sources)])
    statuses={x['status'] for x in report['sources'].values()}
    outcome='passed' if statuses=={'ok'} else ('failed' if statuses=={'error'} else 'blocked')
    online=any(sources[k]['type']=='feishu' for k in report['sources'])
    result=knowledge.on_finish(STATE,[t],outcome,online)[t]
    if result.get('error'):
        print('Knowledge review queued:',t,file=sys.stderr)
    elif result.get('review'):
        print('Knowledge review:',result['review'],file=sys.stderr)


def classify(events):
    """Combine complementary evidence, retaining incomplete scopes and conflating no versions."""
    buckets={};scopes={}
    def basic(e):
        return e["topic"].casefold(),tuple(e['sources']),e.get("version_filter","").casefold()
    for event in events:
        if event['origin'].get('scope'):
            scopes.setdefault(basic(event),set()).add(event['origin']['scope'])
    for event in events:
        scope=event['origin'].get('scope','')
        known=scopes.get(basic(event),set())
        if not scope and len(known)==1:scope=next(iter(known))
        key=(*basic(event),scope)
        buckets.setdefault(key,[]).append(event)
    issues=[];stats=dict(found=0,gap=0,conflict=0,incomplete=0,uncertain=0)
    for (topic,sources,version,scope),items in buckets.items():
        # Preserve citations on disk, but never infer current gaps or conflicts
        # from an older or narrower copy, even with opposite polarity.
        items=[e for e in items if not e.get('backups') and 'backup_only' not in e.get('coverage',[])]
        if not items:
            stats['incomplete']+=1
            continue
        refs={uid(r):r for e in items for r in e["refs"]}
        origins=[e['origin'] for e in items if e['origin']]
        group={}
        for r in refs.values():
            if not (r.get('manual') and r.get('version') and r.get('polarity')):continue
            key=(r['source'],r['manual'],r['version'])
            group.setdefault(key,{}).setdefault(r['polarity'],[]).append(r)
        base=dict(topic=items[0]['topic'],sources=list(sources),origins=origins,scope=scope,version_filter=version,
                  coverage=sorted({v for item in items for v in item.get('coverage',[])}))
        collisions=[]
        for key,sides in group.items():
            if len(sides)!=2:continue
            combined=sides['positive']+sides['negative']
            if len({(x['location'],x.get('line') or x.get('block')) for x in combined})<2:continue
            collisions.append(dict(base,kind='conflict',scope=uid([scope,key])[:20],refs=combined))
        if collisions:
            issues.extend(collisions);stats['conflict']+=len(collisions)
        elif not all(e['complete'] for e in items):
            stats['incomplete']+=1
        elif not sum(e['candidates'] for e in items):
            issues.append(dict(base,kind='gap',refs=[]));stats['gap']+=1
        elif not refs:
            stats['uncertain']+=1
        else:
            stats['found']+=1
    for item in issues:
        item['id']=uid([item['kind'],item['topic'].casefold(),item['sources'],item['scope'],item['version_filter']])[:24]
    return sorted(issues,key=lambda x:(x['kind'],x['topic'])),stats
