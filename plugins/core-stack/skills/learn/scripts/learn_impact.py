"""Cross-task outcomes. Local aggregates never equate retrieval or installation with benefit."""
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime
from pathlib import Path
import hashlib
import json
import math
import re
import sqlite3

from learn_input import label, phrase, require, readonly, rsi

SOURCES=('observed','replay','synthetic')
DIGEST=re.compile(r'[0-9a-f]{64}')


def file_digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1024**2),b''):
            h.update(block)
    return h.hexdigest()


def connect(state):
    folder=state/'learn'
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    path=folder/'impact.sqlite3'
    require(not path.is_symlink(),'linked feedback store')
    db=sqlite3.connect(path,timeout=12)
    db.row_factory=sqlite3.Row
    db.execute('PRAGMA trusted_schema=OFF')
    db.executescript("""
    CREATE TABLE IF NOT EXISTS batches(task TEXT,sample TEXT,manifest TEXT,PRIMARY KEY(task,sample));
    CREATE TABLE IF NOT EXISTS origins(digest TEXT PRIMARY KEY,kind TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS tasks(task TEXT PRIMARY KEY, skill TEXT, revision TEXT,
        started REAL, status TEXT);
    CREATE TABLE IF NOT EXISTS hits(task TEXT, item TEXT, revision TEXT, source TEXT, page TEXT,
        PRIMARY KEY(task,item,revision,source,page));
    CREATE TABLE IF NOT EXISTS applications(task TEXT, item TEXT, revision TEXT, verdict TEXT,
        kind TEXT,sample TEXT,proof TEXT,record TEXT,page TEXT,PRIMARY KEY(task,item,revision,sample,page));
    CREATE TABLE IF NOT EXISTS use_history(task TEXT, item TEXT, revision TEXT, page TEXT, sample TEXT,
        verdict TEXT, kind TEXT, proof TEXT, record TEXT PRIMARY KEY, updated INTEGER);
    CREATE TABLE IF NOT EXISTS pairs(task TEXT,skill TEXT,item TEXT,pin TEXT,version TEXT,
        old_rev TEXT,new_rev TEXT,kind TEXT,sample TEXT,conditions TEXT,metric TEXT,
        unit TEXT,direction TEXT,margin REAL,before REAL,after REAL,verdict TEXT,
        evidence TEXT,PRIMARY KEY(task,item,pin,kind,sample,conditions,metric));
    """)
    return db


def pin_kind(db,kind,*digests):
    """A sample or submitted proof cannot be re-labelled as stronger evidence on another task."""
    for digest in set(digests):
        db.execute('INSERT OR IGNORE INTO origins VALUES(?,?)',(digest,kind))
        row=db.execute('SELECT kind FROM origins WHERE digest=?',(digest,)).fetchone()
        require(row[0]==kind,'evidence class cannot be changed for a known input or proof')


def receipt(state,task):
    """Only a named work task or a closed direct query can supply outcome evidence."""
    label(task)
    if task.startswith('direct-'):
        with closing(readonly(state/'knowledge/knowledge.sqlite3')) as db:
            r=db.execute('SELECT status,ended FROM reviews WHERE task=?',(task,)).fetchone()
        require(r,'missing direct receipt')
        # Multi-step lookups have a start marker. An atomic query only has a close time.
        marker=state/'knowledge/open'/task
        started=min(marker.stat().st_mtime,r[1]) if marker.is_file() and not marker.is_symlink() else r[1]
        return dict(task=task,skill='kb-search',revision='',started=started,status=r[0])
    with closing(readonly(state/'ledger.sqlite3')) as db:
        r=db.execute('SELECT receipt,completion FROM tasks WHERE task=?',(task,)).fetchone()
    require(r,'unknown task')
    record=json.loads(r[0])
    require(task==record['task'],'task binding mismatch')
    completion=json.loads(r[1]) if r[1] else {}
    status=completion['status'] if r[1] else 'open'
    archive=state/'knowledge/knowledge.sqlite3'
    if archive.is_file():
        with closing(readonly(archive)) as db:
            if db.execute("SELECT 1 FROM sqlite_schema WHERE name='reviews'").fetchone():
                check=db.execute("SELECT status FROM reviews WHERE task=?",(task,)).fetchone()
                require(not check or check[0]==status,'knowledge and task outcomes differ')
    started=datetime.fromisoformat(record['started'])
    require(started.tzinfo is not None,'task time missing timezone')
    return dict(task=task,skill=label(record['skill'],True),revision=record['revision'],
                started=started.timestamp(),status=status,build=record.get('build'),
                mode=completion.get('result',{}).get('mode'))


def check_kind(task,kind):
    if task.get('mode')=='fixture':
        require(kind=='synthetic','a fixture cannot be used as replay or field evidence')
    if task.get('mode')=='replay':
        require(kind!='observed','a replay cannot be used as field evidence')


def archives(state):
    file=state/'learn/archive.sqlite3'
    if not file.is_file():return {}
    with closing(readonly(file)) as db:
        db.row_factory=sqlite3.Row
        rows=db.execute("""SELECT item,status,state,url,revision,updated FROM journal
                        WHERE state='indexed' ORDER BY rowid""")
        result={r['item']:dict(r) for r in rows}
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='supplements'").fetchone():
            for r in db.execute("""SELECT item,url,revision,updated FROM supplements
                                   WHERE active=1 ORDER BY updated,rowid"""):
                if result.get(r['item'],{}).get('updated',-1)<r['updated']:
                    result[r['item']]=dict(r,state='indexed',status='verified')
        return result


def observations(state,task):
    path=state/'knowledge/knowledge.sqlite3'
    if not path.is_file():return []
    with closing(readonly(path)) as db:
        return [json.loads(r[0]) for r in db.execute(
            'SELECT data FROM observations WHERE task=?',(task,))]


def bound_samples(state,task):
    source=receipt(state,task)['skill']
    return {x['origin']['sample'] for x in observations(state,task)
            if x.get('origin',{}).get('skill')==source and
            DIGEST.fullmatch(str(x['origin'].get('sample') or ''))}


def bind_batch(state,data,files):
    """Bind exactly the supplied private files. No file lookup via the manifest."""
    require(set(data)=={'schema','task','samples'} and data['schema']=='learn-batch/0.1',
            'bad batch receipt')
    task=label(data['task'])
    require(receipt(state,task)['status']!='open','task is still open')
    require(len(files)>1 and isinstance(data['samples'],list),'explicit multi-input batch required')
    actual={file_digest(p) for p in files if p.stat().st_size>0}
    require(len(files)==len(actual)==len(data['samples']) and set(data['samples'])==actual,
            'batch member mismatch')
    require(bound_samples(state,task)<=actual,'batch does not contain existing producer samples')
    identity=rsi.fingerprint([task,sorted(actual)])
    with closing(connect(state)) as db,db:
        db.execute('BEGIN IMMEDIATE')
        used={r[0] for r in db.execute('SELECT sample FROM applications WHERE task=? UNION SELECT sample FROM pairs WHERE task=?',(task,task))}
        require(used<=actual,'batch omits previously evaluated inputs')
        old={r[0] for r in db.execute('SELECT sample FROM batches WHERE task=?',(task,))}
        require(not old or old==actual,'batch already sealed')
        db.executemany('INSERT OR IGNORE INTO batches VALUES(?,?,?)',((task,h,identity) for h in actual))
    return dict(task=task,inputs=len(actual),reused=bool(old))


def check_sample(state,task,raw,db):
    sealed={row[0] for row in db.execute('SELECT sample FROM batches WHERE task=?',(task,))}
    known=bound_samples(state,task)
    require(not (sealed or known) or raw in (sealed or known),'input does not belong to this task')


def capture(state,task):
    """Idempotent finish hook. Only store IDs, observed revisions, status and provenance."""
    task_info=receipt(state,task)
    require(task_info['status'] in ('open','passed','failed','blocked'),'unknown outcome')
    if task_info['status']=='open':
        return dict(task=task,matched=0,eligible=0,status='open')
    records=archives(state)
    by_url=defaultdict(list)
    for item,d in records.items():
        if d['updated']<task_info['started']:
            by_url[d['url']].append((item,d))
    found=set()
    events=observations(state,task)
    import kb_review
    valid=[e for e in events if {'topic','sources','origin','refs','complete','candidates'}<=e.keys()]
    issues,_=kb_review.classify(valid)
    conflicts={(ref['location'],str(ref.get('revision'))) for issue in issues
               if issue['kind']=='conflict' for ref in issue['refs']}
    for obs in events:
        for ref in obs.get('refs',[]):
            for item,d in by_url.get(ref.get('location'),[]):
                revision=str(ref.get('revision') or '')
                if not revision.isdigit():continue
                source=('conflict' if (ref.get('location'),revision) in conflicts else
                        'stale' if revision!=str(d['revision']) else
                        'backup' if 'snapshot' in ref or ref.get('source') in obs.get('backups',{}) else
                        'partial' if obs.get('complete') is False else
                        'open_issue' if d['status'] not in ('verified','resolved') else 'live')
                found.add((task,item,revision,source,rsi.fingerprint(d['url'])))
    with closing(connect(state)) as db,db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("""INSERT INTO tasks VALUES(:task,:skill,:revision,:started,:status)
            ON CONFLICT(task) DO UPDATE SET status=excluded.status WHERE tasks.status='open'""",task_info)
        db.executemany('INSERT OR IGNORE INTO hits VALUES(?,?,?,?,?)',sorted(found))
    eligible=sorted({r[1] for r in found if r[3]=='live'}-
                    {r[1] for r in found if r[3]=='conflict'})
    return dict(task=task,matched=len({r[1] for r in found}),
                eligible=len(eligible),eligible_items=eligible,status=task_info['status'])


def check_text(value):
    value=phrase(value)
    require(not re.fullmatch(r'(?i)(none|unknown|not (?:run|tested|verified)|n/a|todo|待验证|未执行|未知|无)',value),
            'missing evidence statement')


def register_use(state,data,artifact,sample):
    """Explicit attribution is separate from a match. Only store proof and input digests."""
    fields={'schema','task','item','revision','kind','verdict','applied','validation',
            'sample_sha256','artifact_sha256'}
    require(set(data)==fields and data['schema']=='learn-use/0.1','expected learn-use/0.1')
    task=label(data['task'])
    item=label(data['item'])
    rev=str(data['revision'])
    require(data['kind'] in SOURCES and data['verdict'] in ('applied','helpful','neutral','harmful'),
            'invalid usage assessment')
    check_text(data['applied'])
    if data['verdict']!='applied':check_text(data['validation'])
    require(file_digest(artifact)==data['artifact_sha256'] and file_digest(sample)==data['sample_sha256']
            and data['sample_sha256']!=data['artifact_sha256'],'proof or sample mismatch')
    require(artifact.stat().st_size and sample.stat().st_size,'empty evidence')
    task_info=receipt(state,task)
    require(task_info['status']!='open','finish the task before confirming use')
    check_kind(task_info,data['kind'])
    require(task_info['status']=='passed' or data['verdict']!='helpful','a failed task cannot prove benefit here')
    d=archives(state).get(item)
    require(d and d['status'] in ('verified','resolved') and str(d['revision'])==rev and
            d['updated']<task_info['started'],'unverified, superseded or same-task item')
    capture(state,task)
    with closing(connect(state)) as db,db:
        db.execute('BEGIN IMMEDIATE')
        return write_application(db,state,data,d['url'])


def write_application(db,state,data,url):
    """Write a validated use under the caller's transaction."""
    task,item,rev=data['task'],data['item'],str(data['revision'])
    page=rsi.fingerprint(url)
    require(db.execute("SELECT 1 FROM hits WHERE task=? AND item=? AND revision=? AND source='live' AND page=?",
                       (task,item,rev,page)).fetchone(),'no matched live reference on this task')
    require(not db.execute("SELECT 1 FROM hits WHERE task=? AND item=? AND revision=? AND source='conflict'",
                           (task,item,rev)).fetchone(),'conflicting references require review')
    check_sample(state,task,data['sample_sha256'],db)
    pin_kind(db,data['kind'],data['sample_sha256'],data['artifact_sha256'])
    identity=(task,item,rev,data['sample_sha256'],page)
    exists=db.execute("""SELECT record,verdict,kind FROM applications WHERE task=? AND item=?
                         AND revision=? AND sample=? AND page=?""",identity).fetchone()
    h=rsi.fingerprint(data)
    repeated=bool(exists and exists[0]==h)
    if not repeated:
        if not exists and db.execute("SELECT 1 FROM sqlite_schema WHERE name='effect_samples'").fetchone():
            require(not db.execute("SELECT 1 FROM effect_samples WHERE task=?",(task,)).fetchone(),
                    'a sealed comparison cannot gain new applications')
        if exists:
            require(exists[1]=='applied' and exists[2]==data['kind'] and data['verdict']!='applied',
                    'verdict already finalized')
        db.execute("""INSERT INTO applications VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(task,item,revision,sample,page) DO UPDATE SET
            verdict=excluded.verdict,proof=excluded.proof,record=excluded.record""",
            (task,item,rev,data['verdict'],data['kind'],identity[3],data['artifact_sha256'],h,page))
        db.execute("""INSERT INTO use_history VALUES(?,?,?,?,?,?,?,?,?,CAST(strftime('%s','now') AS INTEGER))""",
            (task,item,rev,page,identity[3],data['verdict'],data['kind'],data['artifact_sha256'],h))
    return dict(task=task,item=item,verdict=data['verdict'],reused=repeated)


def number(n):
    return type(n) in (int,float) and math.isfinite(n)


def adopted(state,task,item,pin):
    path=state/'learn/feedback.sqlite3'
    with closing(readonly(path)) as db:
        db.row_factory=sqlite3.Row
        edge=db.execute("SELECT * FROM releases WHERE skill=? AND item=? AND pin=?",
                        (task['skill'],item,pin)).fetchone()
        require(edge and edge['new_rev']==task['revision'],'release or target revision mismatch')
        decision=db.execute("""SELECT action,task,at FROM decisions WHERE skill=? AND item=?
                            AND pin=? ORDER BY rowid DESC LIMIT 1""",(task['skill'],item,pin)).fetchone()
        require(decision and decision['action']=='adopted' and decision['task']!=task['task']
                and decision['at']<task['started'],'no earlier adoption or already rolled back')
        require(not db.execute("SELECT 1 FROM decisions WHERE task=? AND pin=? AND item=?",
                               (task['task'],pin,item)).fetchone(),'cannot evaluate the proposal on its own task')
        return dict(edge)


def compare(state,data,sample,baseline,candidate):
    """Compare one pair under fixed controls. Missing values never count as a zero."""
    require(set(data)=={'schema','task','skill','kind','pin','baseline','candidate','metrics','guards'}
            and data['schema']=='learn-impact/0.1','expected learn-impact/0.1')
    task=receipt(state,data['task'])
    require(task['skill']==data['skill'] and task['status']!='open','wrong skill or open task')
    require(data['kind'] in SOURCES and DIGEST.fullmatch(data['pin']),'invalid experiment type or pin')
    check_kind(task,data['kind'])
    a,b=data['baseline'],data['candidate']
    raw=file_digest(sample)
    require(sample.stat().st_size>0,'empty sample')
    measurements=[]
    for meta,path in [(a,baseline),(b,candidate)]:
        require(set(meta)=={'revision','sample_sha256','conditions','artifact_sha256'} and
                meta['sample_sha256']==raw and meta['artifact_sha256']==file_digest(path)
                and path.stat().st_size>0 and DIGEST.fullmatch(meta['revision']),
                'sample, revision or measurement digest mismatch')
        require(isinstance(meta['conditions'],dict) and meta['conditions'],'empty controls')
        require(path.stat().st_size<=12*1024**2,'use a compact measurement file')
        measured=rsi.read(path)
        require(measured.get('schema')=='learn-measurement/0.1' and measured.get('skill')==task['skill']
                and measured.get('revision')==meta['revision'] and measured.get('sample_sha256')==raw
                and rsi.fingerprint(measured.get('conditions'))==rsi.fingerprint(meta['conditions'])
                and isinstance(measured.get('metrics'),dict) and isinstance(measured.get('guards'),dict),
                'measurement identity mismatch')
        measurements.append(measured)
    conditions=rsi.fingerprint(a['conditions'])
    require(conditions==rsi.fingerprint(b['conditions']),'different experiment controls')
    guards=data['guards']
    require(isinstance(guards,dict) and guards and all(type(x) is bool for x in guards.values()),
            'explicit boolean guards required')
    require(isinstance(data['metrics'],list) and data['metrics'],'no measurements')
    for key in guards:label(key)
    for m in measurements:
        require(m['guards'].keys()==guards.keys() and all(type(q) is bool for q in m['guards'].values()),
                'guard coverage changed')
    require(all(guards[k]==all(x['guards'][k] for x in measurements) for k in guards),
            'guard result mismatch')
    rows=[];seen=set()
    proof=rsi.fingerprint(data)
    for m in data['metrics']:
        require(set(m)=={'item','metric','unit','direction','margin','before','after'},'bad metric shape')
        item,name,unit=map(label,(m['item'],m['metric'],m['unit']))
        require(name not in seen,'a shared metric cannot be credited to multiple changes')
        seen.add(name)
        edge=adopted(state,task,item,data['pin'])
        require(edge['old_rev']==a['revision'] and edge['new_rev']==b['revision'] and
                a['revision']!=b['revision'],'wrong comparison revisions')
        x,y,margin,direction=m['before'],m['after'],m['margin'],m['direction']
        require(direction in ('lower','higher') and number(margin) and margin>=0 and
                all(val is None or number(val) for val in (x,y)),'invalid metric')
        for observation,value in zip(measurements,(x,y)):
            point=observation['metrics'].get(name)
            require(isinstance(point,dict) and set(point)=={'unit','value'} and point['unit']==unit and
                    (number(point['value']) or point['value'] is None) and point['value']==value,
                    'metric does not match the measurement')
        if not all(guards.values()):
            verdict='guard_failed'
        elif x is None or y is None or task['status']!='passed':
            verdict='inconclusive'
        else:
            delta=(y-x)*(1 if direction=='higher' else -1)
            verdict='better' if delta>margin else 'worse' if delta < -margin else 'unchanged'
        rows.append((task['task'],task['skill'],item,data['pin'],edge['version'],a['revision'],
                     b['revision'],data['kind'],raw,conditions,name,unit,direction,margin,x,y,verdict,proof))
    capture(state,task['task'])
    with closing(connect(state)) as db,db:
        db.execute('BEGIN IMMEDIATE')
        check_sample(state,task['task'],raw,db)
        pin_kind(db,data['kind'],raw,a['artifact_sha256'],b['artifact_sha256'])
        count=0
        for row in rows:
            old=db.execute("""SELECT item,unit,direction,margin FROM pairs WHERE skill=? AND pin=?
                              AND metric=? AND sample=? AND conditions=? LIMIT 1""",
                           (row[1],row[3],row[10],raw,conditions)).fetchone()
            require(not old or tuple(old)==(row[2],row[11],row[12],row[13]),
                    'metric owner, unit or decision rule changed within an experiment')
            key=row[0],row[2],row[3],*row[7:11]
            existing=db.execute("""SELECT evidence FROM pairs WHERE task=? AND item=? AND pin=?
                                   AND kind=? AND sample=? AND conditions=? AND metric=?""",key).fetchone()
            require(not existing or existing[0]==proof,'measurement conflict; use a distinct task for a retest')
            if not existing:
                db.execute('INSERT INTO pairs VALUES('+','.join(['?']*len(row))+')',row)
                count+=1
    return dict(task=task['task'],new=count,verdicts=dict(Counter(r[-2] for r in rows)))



def current_edges(state):
    path=state/'learn/feedback.sqlite3'
    if not path.exists():
        return []
    with closing(readonly(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='releases'").fetchone():
            return []
        db.row_factory=sqlite3.Row
        output=[]
        for row in db.execute('SELECT * FROM releases'):
            history=[(d['at'],d['action']) for d in db.execute(
                """SELECT at,action FROM decisions WHERE skill=? AND item=? AND pin=? ORDER BY rowid""",
                (row['skill'],row['item'],row['pin']))]
            if history:
                output.append(dict(row,action=history[-1][1],at=history[-1][0],history=history))
        return output


def in_force(edge,started):
    events=[action for at,action in edge['history'] if at<started]
    return bool(events and events[-1]=='adopted')


def active_count(edges,skill,revision,started):
    return len({row['pin'] for row in edges if row['skill']==skill and row['new_rev']==revision
                and in_force(row,started)})


def distinct(evidence):
    """Multiple observations of a sample are not independent votes."""
    groups=defaultdict(set)
    for row in evidence:
        groups[row['sample']].add(row['verdict'])
    counts=Counter()
    for outcomes in groups.values():
        if 'guard_failed' in outcomes:
            counts['guard_failed']+=1
        elif len(outcomes)>1:
            counts['mixed']+=1
        else:
            counts[next(iter(outcomes))]+=1
    return dict(counts)


def advice(kind,counts,success):
    if any(counts.get(x) for x in ('guard_failed','worse','harmful','mixed')):
        return 'review'
    if not counts.get(success):
        return 'need_evidence'
    if kind=='synthetic':
        return 'test_only'
    if kind!='observed':
        return 'recheck_on_new_task'
    if sum(counts.values())<2:
        return 'need_another_sample'
    return 'repeatable' if len(counts)==1 else 'inspect_limits'


def report(state,skill=None,tasks=None):
    """No query text, excerpts, paths, raw inputs or commands in the outcome store."""
    answer=dict(schema='learn-impact-report/0.1',tasks=0,knowledge=[],changes=[],adoptions=[])
    path=state/'learn/impact.sqlite3'
    if not path.is_file():
        if tasks is None:
            answer['adoptions']=[dict(skill=e['skill'],item=e['item'],version=e['version'],pin=e['pin'],
                action=e['action'],following_tasks=0,measured_tasks=0) for e in current_edges(state)
                if not skill or e['skill']==skill]
        return answer
    items=archives(state)
    with closing(readonly(path)) as db:
        db.row_factory=sqlite3.Row
        relevant={r['task']:dict(r) for r in db.execute("SELECT * FROM tasks WHERE status!='open'")
                  if (not skill or r['skill']==skill) and (tasks is None or r['task'] in tasks)}
        answer['tasks']=len(relevant)
        hits=defaultdict(list)
        confirmations=defaultdict(list)
        pairs=defaultdict(list)
        for table in ('hits','applications','pairs'):
            for row in db.execute("SELECT * FROM "+table+" ORDER BY rowid"):
                if row['task'] not in relevant:continue
                if table=='pairs':
                    key=tuple(row[x] for x in ('skill','item','pin','version','kind','metric','unit','direction','margin'))
                    pairs[key].append(row)
                else:
                    key=relevant[row['task']]['skill'],row['item'],row['revision'],row['page']
                    (hits if table=='hits' else confirmations)[key].append(row)
    for (producer,uid,rev,page),rows in sorted(hits.items()):
        info=items.get(uid,{})
        uses=confirmations[producer,uid,rev,page]
        current=(rsi.fingerprint(info.get('url'))==page and str(info.get('revision'))==rev and info.get('status') in ('verified','resolved'))
        summary=dict(skill=producer,item=uid,revision=rev,page=page,current=current,
                     matched_tasks=len({r['task'] for r in rows}),
                     eligible_tasks=len({r['task'] for r in rows if r['source']=='live'}-
                                        {r['task'] for r in rows if r['source']=='conflict'}),
                     applied_tasks=len({r['task'] for r in uses}),
                     sources=dict(Counter(r['source'] for r in rows)),outcomes=[])
        for kind in SOURCES:
            data=[r for r in uses if r['kind']==kind]
            if data:
                counts=distinct(data)
                summary['outcomes'].append(dict(kind=kind,distinct_inputs=sum(counts.values()),counts=counts,
                    next=advice(kind,counts,'helpful') if current else 'reverify_revision'))
        answer['knowledge'].append(summary)
    active={(x['skill'],x['item'],x['pin']):x for x in current_edges(state)}
    for key,rows in sorted(pairs.items()):
        name,uid,pin,version,kind,metric,unit,direction,margin=key
        counts=distinct(rows)
        edge=active.get((name,uid,pin),{})
        answer['changes'].append(dict(skill=name,item=uid,version=version,pin=pin,kind=kind,metric=metric,
            tasks=sorted({row['task'] for row in rows}),
            unit=unit,direction=direction,margin=margin,measurements=len(rows),distinct_inputs=sum(counts.values()),
            counts=counts,adoption=edge.get('action','unknown'),
            next=advice(kind,counts,'better') if edge.get('action')=='adopted' else 'not_active'))
    for key,edge in sorted(active.items()):
        name,uid,pin=key
        if skill and name!=skill:continue
        following={t for t,r in relevant.items() if r['skill']==name and r['revision']==edge['new_rev']
                   and in_force(edge,r['started'])}
        measured={row['task'] for k,rows in pairs.items() if k[:3]==key for row in rows}
        following.update(measured)
        if tasks is not None and not following:continue
        answer['adoptions'].append(dict(skill=name,item=uid,version=edge['version'],pin=pin,action=edge['action'],
                                        following_tasks=len(following),measured_tasks=len(measured)))
    return answer


def brief(state,skill,revision=None,build=None):
    """Advisory only. Re-read a source before applying its guidance to another task."""
    summary=report(state,skill)
    sources=archives(state)
    bad=[]
    file=state/'learn/impact.sqlite3'
    if file.is_file():
        with closing(readonly(file)) as db:
            measured=db.execute("SELECT 1 FROM sqlite_schema WHERE name='effect_samples'").fetchone()
        if measured:
            import learn_effects
            bad=learn_effects.regressions(learn_effects.overview(state,skill))
    notes=[]
    references=[]
    for item in summary['knowledge']:
        if not item['current'] or not item['applied_tasks']:continue
        actions={e['next'] for e in item['outcomes'] if e['kind']!='synthetic'}
        action=('review' if 'review' in actions else 'repeatable' if 'repeatable' in actions
                else 'need_another_sample' if 'need_another_sample' in actions
                else 'recheck_on_new_task' if 'recheck_on_new_task' in actions else 'need_evidence')
        if any(r['target']=='knowledge' and r['change']==item['item'] and
               r['knowledge_revision']==item['revision'] and r['knowledge_page']==item['page'] for r in bad):
            action='review'
        if action=='need_evidence':
            if not any(e['kind']!='synthetic' and e['counts'].get('applied') for e in item['outcomes']):
                continue
            references.append(dict(item=item['item'],revision=item['revision'],next='verify_applicability'))
            continue
        notes.append(dict(item=item['item'],revision=item['revision'],next=action,
                          url=sources[item['item']]['url']))
    live={(e['item'],e['pin']) for e in current_edges(state)
          if e['skill']==skill and e['action']=='adopted' and (not revision or e['new_rev']==revision)}
    checks=[dict(item=r['item'],metric=r['metric'],version=r['version'],next=r['next'])
            for r in summary['changes'] if r['kind']!='synthetic' and (r['item'],r['pin']) in live
            and r['next'] in ('review','recheck_on_new_task','need_another_sample')]
    for row in bad:
        if row['target']=='knowledge' or (revision and revision!=row['revision']):
            continue
        if row['target']=='workflow' and build and row['after_build']!=build:
            continue
        if row['target']=='skill' and not any(pin==row['change'] for item,pin in live):
            continue
        check=dict(item=row['change'][:24],metric=row['protocol'],
                   version=(row['after_build'] or row['revision'])[:12],next='review')
        if check not in checks:
            checks.append(check)
    notes.sort(key=lambda r:(r['next']!='review',r['item']))
    checks.sort(key=lambda r:(r['next']!='review',r['item']))
    return dict(skill=skill,knowledge=notes[:3],checks=checks[:3],references=references[:3])


def recheck(result):
    """Feed measured regressions back to a scoped RSI review without changing any skill."""
    from derive import collapse
    proposed=[]
    if result.get('effects'):
        import learn_effects
        for row in learn_effects.regressions(result['effects']):
            if row['target']=='knowledge':
                if result['only']!='skill':
                    result['held'].append(dict(task=row['task'],topic=row['change'],channel='knowledge',
                        reason='复用对照出现退化或验收不完整。重新核对当前修订及适用条件。'))
                continue
            if result['only']=='knowledge':
                continue
            stage=row['protocol']
            scope='共享工作流' if row['target']=='workflow' else row['skill']
            uid=rsi.fingerprint([row[k] for k in ('skill','target','mode','change','protocol','verdict')])[:24]
            proposed.append(dict(id=uid,skill=row['skill'],kind='recheck',priority=4,disposition='draft',
                title=f"复核 {stage} 的阶段对照",target=scope+' / '+stage,
                basis=f"{row['mode']} 对照出现 {row['verdict']}，新增错误 {row['introduced']} 项。",
                action="按相同条件复测，检查新增错误、阶段耗时及质量保护条件。",tasks=[row['task']],
                test="复测本次输入和独立样本。验收完整，无新增错误，再核对阶段耗时。",
                limit="有待复查。不能据此推断原因或自动改动版本。",
                evidence=['任务 '+row['task'],'对照 '+row['baseline']]))
    changes=[] if result.get('only')=='knowledge' else result.get('impact',{}).get('changes',[])
    for metric in changes:
        if metric['kind']=='synthetic' or metric['next']!='review':
            continue
        bad={k:n for k,n in metric['counts'].items() if k in ('worse','guard_failed','mixed')}
        if not bad:continue
        ref=metric['item']
        title=f"复查 {metric['metric']} 的回归信号"
        core=dict(skill=metric['skill'],kind='recheck',title=title,
            basis=f"版本 {metric['version']} 的 {metric['kind']} 对照有 {sum(bad.values())} 份输入出现退化、保护项失败或结论不一致。",
            target=metric['skill']+" / "+ref,
            action="固定原输入、版本与测量协议，定位退化样本。先复验，确认后再决定修正或回滚。",
            test="原始质量保护和独立样本必须同时通过。原指标按原单位和阈值重新测量。",
            limit="回归信号不能单独证明原因。仅复核本次选定的证据。")
        uid=rsi.fingerprint([core,metric['pin'],metric['unit'],metric['direction'],metric['margin']])[:24]
        proposed.append(dict(core,id=uid,priority=4,disposition='draft',tasks=metric['tasks'],
                             evidence=['原提案 '+ref,'版本摘要 '+metric['pin'][:16]]+
                             ['接收任务 '+t for t in metric['tasks']]))
    if proposed:
        combined=collapse(proposed+result['skills']+result['deferred'])
        result['skills'],result['deferred']=combined[:3],combined[3:]
        result['counts'].update(skills=len(result['skills']),deferred=len(result['deferred']))
    for entry in result.get('impact',{}).get('knowledge',[]):
        if result.get('only')!='skill' and any(x['kind']!='synthetic' and x['next']=='review' for x in entry['outcomes']):
            result['held'].append(dict(task=entry['skill'],topic=entry['item'],channel='knowledge',
                reason='已采用的知识出现负反馈或结论不一致。复查版本和反例后再推荐。'))
    result['counts']['held']=len(result['held'])


def main(argv):
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state',type=Path,default=Path.home()/'.codex/rsi-state')
    cmd=parser.add_subparsers(dest='operation',required=True)
    c=cmd.add_parser('capture',help='link only the specified completed receipt IDs')
    c.add_argument('tasks',nargs='+')
    c=cmd.add_parser('batch',help='seal all members of a verified multi-input task')
    c.add_argument('--record',type=Path,required=True)
    c.add_argument('--sample',type=Path,action='append',required=True)
    for op in ('use','compare'):
        c=cmd.add_parser(op)
        c.add_argument('--record',type=Path,required=True)
        c.add_argument('--sample',type=Path,required=True)
        for k in (('artifact',) if op=='use' else ('baseline','candidate')):
            c.add_argument('--'+k,type=Path,required=True)
    c=cmd.add_parser('report')
    c.add_argument('--skill')
    c.add_argument('--task',action='append')
    c=cmd.add_parser('brief')
    c.add_argument('--skill',required=True)
    c.add_argument('--task',help='Filter checks to the skill revision of this task')
    a=parser.parse_args(argv)
    if a.operation=='capture':
        result=[capture(a.state,k) for k in dict.fromkeys(a.tasks)]
    elif a.operation=='report':
        result=report(a.state,label(a.skill,True) if a.skill else None,a.task)
        import learn_effects
        result['effects']=learn_effects.overview(a.state,a.skill,a.task)
    elif a.operation=='brief':
        meta=receipt(a.state,a.task) if a.task else None
        require(not meta or meta['skill']==a.skill,'task is from another skill')
        result=brief(a.state,label(a.skill,True),meta['revision'] if meta else None,
                     meta.get('build') if meta else None)
    elif a.operation=='batch':
        result=bind_batch(a.state,rsi.read(a.record),a.sample)
    elif a.operation=='use':
        result=register_use(a.state,rsi.read(a.record),a.artifact,a.sample)
    else:
        result=compare(a.state,rsi.read(a.record),a.sample,a.baseline,a.candidate)
    print(json.dumps(result,ensure_ascii=False,indent=2,sort_keys=True))
    return 0
