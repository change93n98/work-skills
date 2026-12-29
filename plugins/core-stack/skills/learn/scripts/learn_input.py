"""Local, explicit evidence boundary for Learn. Never follow links in imported reports."""
from pathlib import Path
import hashlib
import json
import re
import sqlite3
import sys
from contextlib import closing

SKILLS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SKILLS/'rsi/scripts'), str(SKILLS/'kb-search/scripts')]
import rsi
import kb_review
import learn_aliases

IDENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
SKILL = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
SECRET = re.compile(r"(?i)(?:bearer\s+\S+|(?:token|password|api[_-]?key|secret|cookie)\s*[:=]"
                    r"|(?<![a-z0-9])(?:gh[pousr]_|sk-|AKIA)[A-Za-z0-9_-]{12,}|-----BEGIN .*PRIVATE KEY"
                    r"|(?:[a-z]:[\\/]|/(?:home|mnt|users|root)/)|https?://\S+[@?])")
LIMIT = 12*1024*1024


def require(test, message):
    if not test:
        raise ValueError(message)


def label(value, skill=False):
    require(isinstance(value, str) and (SKILL if skill else IDENT).fullmatch(value)
            and not SECRET.search(value), "invalid task, skill or evidence ID")
    return value


def phrase(value, limit=420):
    require(isinstance(value, str) and 0 < len(value.strip()) <= limit and
            not SECRET.search(value) and not re.search(r"[\x00-\x1f\x7f]",value),
            "use short, single-line, non-sensitive facts only")
    return value.strip()


def read_data(path):
    if path == "-":
        raw = sys.stdin.buffer.read(LIMIT+1)
    else:
        p = Path(path).expanduser()
        require(p.is_file() and p.stat().st_size <= LIMIT, "invalid or oversized input")
        raw = p.read_bytes()
    require(len(raw) <= LIMIT, "input too large")
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=rsi.unique)
    rsi.fingerprint(data)  # reject non-finite values
    return data, hashlib.sha256(raw).hexdigest()


def readonly(path):
    require(path.is_file(),"selected ledger unavailable")
    db = sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA query_only=ON")
    return db


def ledger_task(root, task):
    """Only the explicit selector can authorize a ledger read. No chronological guessing."""
    direct = task.startswith('direct-')
    row = dict(task=task, events=[], observations=[], prior_items={}, source="ledger")
    if not direct:
        with closing(readonly(root/'ledger.sqlite3')) as db:
            value = db.execute("SELECT receipt,completion FROM tasks WHERE task=?",(task,)).fetchone()
            resolved = {k[len("resolved-"):] for (k,) in db.execute(
                "SELECT kind FROM followups WHERE task=? AND kind LIKE 'resolved-%'", (task,))} if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='followups'").fetchone() else set()
        require(value and value[1],"unknown or unfinished task")
        receipt, result = map(json.loads,value)
        require(receipt['task']==task, "receipt identity mismatch")
        row.update(skill=label(receipt['skill'],True), status=result['status'],
                   revision=receipt['revision'],check=receipt['check'],
                   retries=result.get('retries'),corrections=result.get('corrections'))
        if 'result' in result:
            from task_result import view
            summary=view(dict(receipt=receipt,completion=result))
            row['task_result']=dict(summary,observations=[x for x in summary['observations'] if x['key'] not in resolved])
            row['evidence_summary']=dict(coverage=summary['coverage'],mode=summary['mode'],
                                         observations=len(row['task_result']['observations']))
    path = root/'knowledge/knowledge.sqlite3'
    if path.exists() or direct:
        with closing(readonly(path)) as db:
            db.execute("BEGIN")
            done = db.execute("SELECT status FROM reviews WHERE task=?",(task,)).fetchone()
            if direct:
                require(done,"unknown or unfinished direct task")
                row.update(skill='kb-search',status=done[0])
            if done:
                require(done[0]==row['status'],"knowledge and task outcomes differ")
                row['observations']=[json.loads(v[0]) for v in db.execute(
                    "SELECT data FROM observations WHERE task=? ORDER BY signature",(task,))]
                row['prior_items']=dict(db.execute("""SELECT p.id,p.status FROM proposals p
                    JOIN occurrences o ON o.id=p.id WHERE o.task=?""",(task,)))
    if root.resolve()==kb_review.STATE.parent.resolve():
        table=learn_aliases.aliases()
        mapping=learn_aliases.canonical(row['observations'],table,kb_review)
        row['observations']=learn_aliases.normalize(row['observations'],table)
        for original,canonical in mapping.items():
            if original in row['prior_items']:
                row['prior_items'].setdefault(canonical,row['prior_items'][original])
                row.setdefault('source_ids',{}).setdefault(canonical,[]).append(original)
    return row


def attachments(specs, selected):
    result={}
    for pair in specs:
        task, sep, path = pair.partition('=')
        require(sep and task in selected and path and path!='-' and task not in result,
                "each attachment must name exactly one selected task as ID=FILE")
        result[task] = read_data(path)
    return result


def select(args):
    """Filter the session before opening ledgers or loading any task attachments."""
    notes={}
    if args.input is not None:
        session,_=read_data(args.input)
        require(isinstance(session,dict) and set(session)=={'schema','tasks'} and
                session['schema']=='learn-session/0.1' and isinstance(session['tasks'],list),
                "expected learn-session/0.1 with a tasks list")
        for item in session['tasks']:
            key=label(item['task'])
            require(key not in notes,"duplicate task in session")
            notes[key]=item
    records={}
    if args.receipts is not None:
        data,_=read_data(args.receipts)
        require(isinstance(data,list) and data,"expected a nonempty receipt list")
        for receipt in data:
            key=label(receipt['task'])
            require(key not in records,"duplicate task in receipts")
            records[key]=receipt
    ids=[label(k) for k in args.include]
    require(len(set(ids))==len(ids) and not set(ids).intersection(records),"duplicate selectors")
    authorized=set(ids)|set(records)
    if args.mode=='task':
        require(args.id and not ids, "task requires one exact ID")
        key=label(args.id)
        if records:
            require(key in records,"task absent from receipt batch")
        if args.input is not None and key not in records:
            require(key in notes,"task absent from supplied session")
        if args.input is None and not records:
            authorized.add(key)
        selected=[key]
    else:
        require(args.id is None,"use --include ID for an explicit session member")
        if records:
            require(set(notes)<=set(records),"session notes include tasks outside the receipt batch")
        selected=sorted(authorized|notes.keys())
    require(selected,"session needs explicit tasks, a receipt batch or a compact session input")
    require(len(selected)<=200,"split very large sessions into batches")
    reports=attachments(args.findings, selected)
    reviews=attachments(args.review, selected)
    rows=[]
    for task in selected:
        note=notes.get(task,{})
        require(set(note)<=set(('task','skill','status','events','check','retries','corrections')),
                "unexpected session fields; omit commands, raw messages and paths")
        if task in authorized:
            row=ledger_task(args.state,task)
            for meta in (records.get(task,{}),note):
                for field in ('skill','status','check','retries','corrections'):
                    if field in meta:
                        require(meta[field]==row.get(field),"session conflicts with ledger")
        else:
            require(not kb_review.TASK.fullmatch(task),"explicitly select the receipt before supplementing it")
            row=dict(task=task,skill=label(note['skill'],True),status=note['status'],source="session",
                     check=note.get('check','task'), observations=[],prior_items={},
                     retries=note.get('retries'),corrections=note.get('corrections'))
        require(row['status'] in ('passed','blocked','failed'),"task must have an outcome")
        for key in ('retries','corrections'):
            n=row.get(key)
            require(n is None or type(n) is int and n>=0,"invalid counter")
        row["events"]=note.get("events",[])
        require(isinstance(row["events"],list),"events must be an array")
        row['events']=sorted(row['events'],key=rsi.fingerprint)
        origins=[x["origin"] for x in row["observations"] if x.get("origin",{}).get('skill')==row['skill']]
        if task in reports:
            report,digest=reports[task]
            rsi.validate(report)
            require(report['skill']==row['skill'],"findings belong to a different skill")
            if task in authorized:
                bound=row.get('task_result',{})
                require(any(x.get("report_sha")==digest for x in origins)
                        or bound.get('report_sha256')==digest,
                        "report digest is not bound to that receipt")
            row.update(report=report,report_sha=digest)
        if task in reviews:
            review,digest=reviews[task]
            require(review["schema"]=="skill-decisions/0.2" and review["skill"]==row["skill"]
                    and isinstance(review["decisions"],dict),"invalid or unrelated review")
            links={x.get('finding') for x in origins if x.get('prior_sha')==digest}
            require(links & review["decisions"].keys(),"no verified prior-review link")
            row.update(decisions={k:v for k,v in review["decisions"].items() if k in links},
                       review_sha=digest)
        rows.append(row)
    return rows
