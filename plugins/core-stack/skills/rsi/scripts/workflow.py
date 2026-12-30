"""Local, producer-independent task receipts and review handoff. Standard library only."""
import argparse
import ast
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
from urllib.parse import unquote
import uuid

from rsi import fingerprint, prepare, read, require, validate, write
from trial import inventory, sha
import utility
import task_result

AUTO_CHECKS = ('codex-skill-use','agy-skill-use','agent-skill-use')


def code(s):
    require(isinstance(s,str) and re.fullmatch(r'[A-Za-z0-9][a-zA-Z0-9_.-]{0,95}',s),
            'use a short non-sensitive identifier')
    return s


def discover(repo):
    found={}
    for plugin in sorted((repo/'plugins').glob('*/plugin.json')):
        meta=read(plugin)
        require(meta['name']==plugin.parent.name, 'plugin name mismatch')
        for folder in sorted((plugin.parent/'skills').glob('*')):
            if not folder.is_dir() or folder.name.startswith('.'):
                continue
            name=code(folder.name)
            require(name not in found and folder.resolve().is_relative_to(repo),'duplicate or external skill')
            found[name]=dict(plugin=meta['name'],default=not meta.get('disabled',False),path=folder)
    require(found,'no repository skills found')
    return found


def audit(repo, catalog):
    """Inspect the package only. No plugin, tool or test is executed."""
    rows=[]
    for name,entry in catalog.items():
        folder=entry['path']
        issues=[]
        digest=None
        try:
            files=inventory(folder.resolve())
            digest=fingerprint(files)
            body=(folder/'SKILL.md').read_text(encoding='utf-8-sig')
            parts=body.split('---',2)
            if len(parts)!=3 or parts[0].strip():
                issues.append('frontmatter')
            else:
                if not re.search(r'(?m)^name:\s*'+re.escape(name)+r'\s*$',parts[1]):
                    issues.append('name')
                if not re.search(r'(?m)^description:\s*\S',parts[1]):
                    issues.append('description')
            for f in sorted(files):
                if f.endswith('.py'):
                    try:
                        ast.parse((folder/f).read_text(encoding='utf-8-sig'))
                    except SyntaxError:
                        issues.append('python:'+f)
                if not f.endswith('.md'):
                    continue
                doc=(folder/f).read_text(encoding='utf-8-sig')
                for href in re.findall(r'\]\(([^)\n]+)\)',doc):
                    if re.match(r'^(?:[a-zA-Z]+:|#|/)',href):
                        continue
                    link=(folder/f).parent/unquote(href.split('#')[0])
                    if not link.resolve().is_relative_to(repo) or not link.exists():
                        issues.append('link:'+f+':'+href)
        except (OSError,ValueError) as exc:
            issues.append(str(exc))
        rows.append(dict(skill=name,plugin=entry['plugin'],default=entry['default'],
                         revision=digest,issues=issues))
    return dict(schema='skill-catalog/1',skills=rows,default=sum(r['default'] for r in rows),
                failed=sum(bool(r['issues']) for r in rows),total=len(rows))


def now():
    return datetime.now(timezone.utc).isoformat()


def connect(state,repo):
    require(not state.resolve().is_relative_to(repo), 'keep private state outside the repository')
    state.mkdir(mode=0o700,parents=True,exist_ok=True)
    ledger=state/'ledger.sqlite3'
    require(not ledger.is_symlink(),'refusing a linked ledger')
    db=sqlite3.connect(ledger,timeout=15)
    db.execute("""CREATE TABLE IF NOT EXISTS tasks(
                task TEXT PRIMARY KEY, skill TEXT NOT NULL, started TEXT NOT NULL, receipt TEXT NOT NULL,
                completion TEXT, disposition TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS followups(
                task TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(task,kind))""")
    return db


def fields_only(item):
    return {k:item[k] for k in ('id','check','priority','context','size','pinned','impact','estimated_cost')
            if k in item}


def begin(db,catalog,skill,check,task=None,group=None,findings=None,config=None,split=None):
    require(skill in catalog,'unknown repository skill')
    task=code(task or uuid.uuid4().hex)
    if config is not None:
        require(group is not None,'learning needs a stable source group')
    group=code(group or task)
    record=dict(task=task,skill=skill,group=group,check=code(check),started=now(),
                revision=fingerprint(inventory(catalog[skill]['path'].resolve())))
    manifest=catalog[skill]['path'].parents[3]/'.work-skills.json'
    if manifest.is_file():
        build=read(manifest)['build']
        require(re.fullmatch('[0-9a-f]{64}',build),'bad release identity')
        record['build']=build
    if findings is not None:
        validate(findings)
        require(findings['skill']==skill,'wrong producer')
        record['findings_digest']=fingerprint(findings)
    if config is not None or split is not None:
        require(findings is not None and config is not None and split in ('dev','validation'),
                'learning requires findings, config and preassigned split')
        cfg=utility.identity(config)
        record['items']=[fields_only(x) for x in findings['findings']]
        for x in record['items']:
            code(x['check'])
            code(x['id'])
            if 'context' in x:
                require(isinstance(x['context'],str) and len(x['context'])<=96 and
                        x['context'].count('/')<=1, 'use a category or category/subcategory')
                for token in x['context'].split('/'):
                    code(token)
        require(cfg['skill']==skill,'wrong history owner')
        for k in ('scope','objective','impact_unit','cost_unit'):
            code(cfg[k])
        for k,v in cfg.items():
            require(k not in findings or findings[k]==v, 'conflicting input: '+k)
        utility.validate_history(dict(cfg,schema='review-value-history/0.6',
                                      batches=[dict(group=group,batch=task,items=[],outcomes={})]))
        utility.validate_items(record['items'],cfg['budget'])
        record.update(config=cfg,split=split)
    # Append once. Replaying the same request is safe, conflicting content is not.
    with db:
        db.execute('BEGIN IMMEDIATE')
        if config is not None:
            for ident,body in db.execute('SELECT task,receipt FROM tasks WHERE skill=?',(skill,)):
                prior=json.loads(body)
                if prior.get('config')!=cfg or ident==task:
                    continue
                require(prior['revision']==record['revision'],'new skill revision requires a new scope')
                require(prior['findings_digest']!=record['findings_digest'],'duplicate findings batch')
                require(prior['group']!=group or prior['split']==split,'development/validation overlap')
        db.execute('INSERT OR IGNORE INTO tasks VALUES(?,?,?,?,NULL,NULL)',
                   (task,skill,record['started'],json.dumps(record,allow_nan=False)))
        current=fetch(db,task)['receipt']
        require(dict(record,started=current['started'])==current,'task ID already belongs to different inputs')
    return current


def fetch(db,task):
    row=db.execute('SELECT receipt,completion,disposition FROM tasks WHERE task=?',(code(task),)).fetchone()
    require(row is not None,'unknown task')
    event={k:json.loads(v) if v is not None else None for k,v in zip(('receipt','completion','disposition'),row)}
    for kind,payload in db.execute('SELECT kind,payload FROM followups WHERE task=?',(task,)):
        event[kind]=json.loads(payload)
    return event


def append(db,task,field,payload):
    require(field in ('completion','disposition'),'invalid transition')
    with db:
        db.execute(f'UPDATE tasks SET {field}=? WHERE task=? AND {field} IS NULL',
                   (json.dumps(payload,allow_nan=False),task))
        saved=fetch(db,task)[field]
        require(saved==dict(payload,at=saved['at']),'conflicting result, use a fresh task ID')
    return saved


def validate_labels(r,outcomes):
    require('config' in r and isinstance(outcomes,dict),'missing config or labels')
    require(all(isinstance(v,dict) and set(v)=={'resolved','actual_cost'} for v in outcomes.values()),
            'outcome requires only resolved and actual_cost')
    utility.validate_history(dict(r['config'],schema='review-value-history/0.6',
        batches=[dict(group=r['group'],batch=r['task'],items=r['items'],outcomes=outcomes)]))


def followup(db,task,kind,payload):
    with db:
        db.execute('INSERT OR IGNORE INTO followups VALUES(?,?,?)',
                   (task,kind,json.dumps(payload,allow_nan=False)))
        prior=fetch(db,task)[kind]
        require(prior==dict(payload,at=prior['at']),'conflicting followup')
    return prior


def feedback(db,task,outcomes,proof):
    event=fetch(db,task)
    c=event['completion']
    require(c and c['status']!='blocked' and c['outcomes'] is None,'not awaiting feedback')
    validate_labels(event['receipt'],outcomes)
    return followup(db,task,'labels',dict(at=now(),outcomes=outcomes,proof_sha256=sha(proof)))


def complete(db,task,status,*,elapsed_ms=None,tokens=None,retries=None,corrections=None,
             exit_code=None,outcomes=None,proof=None,sample=None,findings=None,issues=(),mode="live",staged=()):
    r=fetch(db,task)['receipt']
    require(status in ('passed','failed','blocked'),'invalid task status')
    values=dict(elapsed_ms=elapsed_ms,tokens=tokens,retries=retries,corrections=corrections)
    for k,v in values.items():
        require(v is None or (type(v) is int and v>=0), 'invalid '+k)
    if exit_code is not None:
        require(type(exit_code) is int and (exit_code==0)==(status=='passed'),'exit code conflict')
    if outcomes is not None:
        require(status!='blocked','blocked task has no outcome')
        validate_labels(r,outcomes)
    prepared=task_result.make(r,status,sample=sample,artifact=proof,findings=findings,issues=issues,
                              mode=mode,staged=staged)
    record=dict(at=now(),status=status,exit_code=exit_code,**values,
                proof_sha256=prepared['artifact_sha256'],outcomes=outcomes)
    old=fetch(db,task)['completion']
    if old and 'result' not in old:
        require(not (sample or findings or issues or mode!='live'), 'cannot attach to legacy completion')
    else:
        record['result']=prepared
    return append(db,task,'completion',record)


def disposition(db,task,decision,proof):
    event=fetch(db,task)
    require(event['completion'] is not None,'finish the task first')
    require(decision in ('adopted','declined','rolled_back'),'unknown disposition')
    if decision=='rolled_back':
        require(event['disposition'] and event['disposition']['decision']=='adopted','no adoption to roll back')
        return followup(db,task,'rollback',dict(at=now(),proof_sha256=sha(proof)))
    return append(db,task,'disposition',dict(at=now(),decision=decision,proof_sha256=sha(proof)))


def resolve_observation(db,task,key,decision,proof):
    result=task_result.view(fetch(db,task))
    require(decision in ('verified','dismissed') and re.fullmatch('[a-f0-9]{64}',key)
            and any(row['key']==key for row in result['observations']),'unknown observation')
    evidence=task_result.file_id(proof)
    known={result['artifact_sha256'],result['sample_sha256'],result['report_sha256']}
    for item in result['observations']:
        known.update([item.get('report_sha256'),item.get('sample_sha256')])
    require(evidence and proof.stat().st_size and evidence not in known,'need independent review evidence')
    return followup(db,task,'resolved-'+key,dict(at=now(),decision=decision,proof_sha256=evidence))


def tasks(db,skill):
    ids=db.execute('SELECT task FROM tasks WHERE skill=? ORDER BY started,task',(skill,)).fetchall()
    return [fetch(db,row[0]) for row in ids]


def stats(events):
    counts=Counter()
    totals=Counter()
    for e in events:
        c=e['completion']
        counts[c['status'] if c else 'pending']+=1
        if c:
            for k in ('elapsed_ms','tokens','retries','corrections'):
                if c[k] is not None:
                    counts[k+'_known']+=1
                    totals[k]+=c[k]
            if 'config' in e['receipt'] and c['outcomes'] is None and 'labels' not in e:
                counts['missing_outcomes']+=1
        if 'rollback' in e:
            counts['rolled_back']+=1
        if e['disposition']:
            counts[e['disposition']['decision']]+=1
    return dict(tasks=len(events),counts=dict(counts),measured=dict(totals))


def signals(skill,events):
    """One observation per task. A passed check closes the preceding failure streak."""
    active={}
    finished=sorted((e for e in events if e['completion']),key=lambda e:e['completion']['at'])
    for e in finished:
        r=e['receipt']
        c=e['completion']
        if c['status']=='passed':
            for kind in ('failed','blocked','retries','corrections'):
                k=(r['check'],kind)
                if k not in active:
                    continue
                if kind in ('retries','corrections') and c[kind]!=0:
                    continue
                keep=[a for a in active[k] if a['group']!=r['group'] or a['finished']>r['started']]
                if keep:
                    active[k]=keep
                else:
                    del active[k]
        kinds=[]
        if c['status']!='passed':
            kinds.append(c['status'])
        if (c['retries'] or 0)>=2:
            kinds.append('retries')
        if c['corrections']:
            kinds.append('corrections')
        for kind in kinds:
            active.setdefault((r['check'],kind),[]).append(dict(task=r['task'],revision=r['revision'],finished=c['at'],
                group=r['group'],status=c['status'],exit_code=c['exit_code'],retries=c['retries'],
                corrections=c['corrections'],proof_sha256=c['proof_sha256']))
    findings=[]
    for (check,kind),ev in active.items():
        groups=len({x['group'] for x in ev})
        findings.append(dict(id=fingerprint([skill,check,kind])[:20],check=kind,subject=check,
                             priority=groups,scope={'independent_groups':groups},evidence=ev))
    findings.extend(task_result.unresolved(skill,finished))
    findings.sort(key=lambda x:(-x['priority'],x['id']))
    return dict(schema='skill-findings/0.1',skill=skill,complete=True,findings=findings,
                recommended=[r['id'] for r in findings[:3]])


def dataset(events,config):
    """Assemble disjoint trials. Incomplete annotations block the export."""
    cfg=utility.identity(config)
    subsets={s:dict(cfg,schema='review-value-history/0.6',batches=[]) for s in ('dev','validation')}
    revisions=set()
    prior=set()
    for event in events:
        r=event['receipt']
        if r.get('config')!=cfg:
            continue
        require(r['findings_digest'] not in prior,'duplicate findings batch: '+r['task'])
        prior.add(r['findings_digest'])
        c=event['completion']
        value=event.get('labels',c)
        require(c and value['outcomes'] is not None, 'pending labels: '+r['task'])
        revisions.add(r['revision'])
        subsets[r['split']]['batches'].append(dict(batch=r['task'],group=r['group'],
                                                   items=r['items'],outcomes=value['outcomes']))
    require(len(revisions)==1,'use one skill revision per scope, or collect both splits')
    g1,b1=utility.validate_history(subsets['dev'])
    g2,b2=utility.validate_history(subsets['validation'])
    require(g1.isdisjoint(g2) and b1.isdisjoint(b2),'development/validation overlap')
    return subsets


def cycle(events,config,out):
    subsets=dataset(events,config)
    for part,history in subsets.items():
        write(out/(part+'.json'),history)
    plan=utility.learn(subsets['dev'])
    write(out/'plan.json',plan)
    write(out/'pin.txt',plan['pin'])
    evaluation=utility.evaluate(plan,subsets['validation'])
    write(out/'evaluation.json',evaluation)
    return dict(skill=config['skill'],selected=plan['selected'],state=evaluation['state'],
                reasons=evaluation['reasons'],metrics=evaluation['metrics'],activated=False)


def queue(skill,events,out,knowledge=(),sources=(),queries=None):
    data=signals(skill,events)
    packet=prepare(data,queries or {},roots=knowledge,sources=sources)
    template=dict(packet=fingerprint(packet),proposals=[],decisions={key:dict(
        status='',basis='',limit='',next='',references=[]) for key in packet['cases']})
    write(out/'findings.json',data)
    write(out/'packet.json',packet)
    write(out/'template.json',template)
    return dict(skill=skill,issues=len(data['findings']),recommended=data['recommended'],
                next='review' if data['findings'] else 'no_change',out=str(out))


def run_check(db,catalog,skill,check,command,group=None):
    require(command,'missing command after --')
    task=begin(db,catalog,skill,check,group=group or check)['task']
    start=time.monotonic_ns()
    try:
        p=subprocess.run(command,shell=False)
    except BaseException:
        complete(db,task,'blocked',elapsed_ms=(time.monotonic_ns()-start)//1000000)
        raise
    status='failed' if p.returncode else 'passed'
    complete(db,task,status,exit_code=p.returncode,elapsed_ms=(time.monotonic_ns()-start)//1000000)
    return dict(task=task,status=status,exit_code=p.returncode),p.returncode


def main(argv=None):
    script=Path(__file__).resolve()
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repo',type=Path,default=script.parents[5])
    p.add_argument('--state',type=Path,default=Path.home()/'.codex/rsi-state')
    actions=p.add_subparsers(dest='op',required=True)
    doctor=actions.add_parser('doctor')
    doctor.add_argument('--out',type=Path)
    doctor.add_argument('--record',metavar='BATCH',help='Record package checks, never domain outcomes')
    status=actions.add_parser('status')
    status.add_argument('--skill')
    start=actions.add_parser('begin')
    run=actions.add_parser('run')
    for cmd in (start,run):
        cmd.add_argument('--skill',required=True)
        cmd.add_argument('--check',required=True)
        cmd.add_argument('--group')
    run.add_argument('command',nargs=argparse.REMAINDER)
    start.add_argument('--task')
    start.add_argument('--findings',type=Path)
    start.add_argument('--config',type=Path)
    start.add_argument('--split',choices=('dev','validation'))
    close=actions.add_parser('end')
    close.add_argument('--task',required=True)
    close.add_argument('--status',required=True,choices=('passed','failed','blocked'))
    close.add_argument('--outcomes',type=Path)
    close.add_argument('--proof','--artifact',type=Path)
    close.add_argument('--sample',type=Path)
    close.add_argument('--findings',type=Path)
    close.add_argument('--issue',action='append',default=[])
    close.add_argument('--mode',choices=('live','replay','fixture'),default='live')
    close.add_argument('--effect',type=Path,help='bind a controlled skill-effect/1 measurement')
    results=actions.add_parser('result',help='read normalized task results, including historical receipts')
    group=results.add_mutually_exclusive_group(required=True)
    group.add_argument('--skill')
    group.add_argument('--task')
    resolve=actions.add_parser('resolve',help='record an explicit decision on one observation')
    resolve.add_argument('--task',required=True)
    resolve.add_argument('--key',required=True)
    resolve.add_argument('--decision',required=True,choices=('verified','dismissed'))
    resolve.add_argument('--proof',required=True,type=Path)
    for arg in ('elapsed-ms','tokens','retries','corrections'):
        close.add_argument('--'+arg,type=int)
    choose=actions.add_parser('adoption')
    choose.add_argument('--task',required=True)
    choose.add_argument('--decision',required=True,choices=('adopted','declined','rolled_back'))
    choose.add_argument('--proof',type=Path,required=True)
    delayed=actions.add_parser('feedback')
    delayed.add_argument('--task',required=True)
    delayed.add_argument('--outcomes',type=Path,required=True)
    delayed.add_argument('--proof',type=Path,required=True)
    show=actions.add_parser('show')
    show.add_argument('--task',required=True)
    q=actions.add_parser('queue')
    q.add_argument('--skill',required=True)
    q.add_argument('--knowledge',type=Path,action='append',default=[])
    q.add_argument('--source',type=Path,action='append',default=[])
    q.add_argument('--queries',type=Path)
    learn=actions.add_parser('cycle')
    learn.add_argument('--config',type=Path,required=True)
    for cmd in (q,learn):
        cmd.add_argument('--out',required=True,type=Path)
    a=p.parse_args(argv)
    db=None
    try:
        root=a.repo.expanduser().resolve()
        catalog=discover(root)
        rc=0
        if a.op=='doctor':
            result=audit(root,catalog)
            if a.record:
                for skill in catalog:
                    code(code(a.record)+'-'+skill)
                db=connect(a.state.expanduser(),root)
                for row in result['skills']:
                    skill=row['skill']
                    receipt=begin(db,catalog,skill,'package',task=code(a.record)+'-'+skill,group='package')
                    complete(db,receipt['task'],'failed' if row['issues'] else 'passed')
            if a.out:write(a.out,result)
            rc=int(result['failed']!=0)
        else:
            if getattr(a,'skill',None):
                require(a.skill in catalog,'unknown repository skill')
            db=connect(a.state.expanduser(),root)
            if a.op=='begin':
                result=begin(db,catalog,a.skill,a.check,a.task,a.group,
                     read(a.findings) if a.findings else None,read(a.config) if a.config else None,a.split)
            elif a.op=='end':
                require(not a.effect or (a.proof and a.sample),'measurement requires sample and artifact')
                result=complete(db,a.task,a.status,elapsed_ms=a.elapsed_ms,tokens=a.tokens,
                       retries=a.retries,corrections=a.corrections,proof=a.proof,
                       outcomes=read(a.outcomes) if a.outcomes else None,sample=a.sample,findings=a.findings,
                       issues=a.issue,mode=a.mode)
                if a.effect:
                    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'learn/scripts'))
                    import learn_effects
                    result['effect']=learn_effects.attach(a.state.expanduser(),a.task,effect=a.effect,
                                                          sample=a.sample,artifact=a.proof)
            elif a.op=='result':
                result=task_result.view(fetch(db,a.task)) if a.task else [
                    task_result.view(e) for e in tasks(db,a.skill) if e['completion']]
            elif a.op=='resolve':
                result=resolve_observation(db,a.task,a.key,a.decision,a.proof)
            elif a.op=='show':
                result=fetch(db,a.task)
            elif a.op=='feedback':
                result=feedback(db,a.task,read(a.outcomes),a.proof)
            elif a.op=='adoption':
                result=disposition(db,a.task,a.decision,a.proof)
            elif a.op=='status':
                result={}
                for skill in ([a.skill] if a.skill else catalog):
                    history=tasks(db,skill)
                    result[skill]=dict(**stats(history),signals=len(signals(skill,history)['findings']),
                        pending=[e['receipt']['task'] for e in history if not e['completion']],
                        awaiting_feedback=[e['receipt']['task'] for e in history if e['completion']
                            and 'config' in e['receipt'] and e['completion']['outcomes'] is None and 'labels' not in e])
            elif a.op=='run':
                require(a.command and a.command[0]=='--','use -- before an explicitly approved check')
                result,rc=run_check(db,catalog,a.skill,a.check,a.command[1:],a.group)
            elif a.op=='queue':
                result=queue(a.skill,tasks(db,a.skill),a.out,a.knowledge,a.source,
                             read(a.queries) if a.queries else None)
            else:
                cfg=read(a.config)
                require(cfg['skill'] in catalog,'unknown producer')
                result=cycle(tasks(db,cfg['skill']),cfg,a.out)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return rc
    except (KeyError,ValueError,TypeError,IndexError,AttributeError,OverflowError,OSError,sqlite3.Error) as exc:
        p.error(str(exc))
    finally:
        if db is not None:
            db.close()


if __name__=='__main__':
    sys.exit(main())
