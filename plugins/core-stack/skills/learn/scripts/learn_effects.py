"""Derived local measurements for ordinary tasks, controlled replays and fixtures."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
import argparse
import json
from pathlib import Path
import re
import sqlite3
from statistics import median
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
from learn_input import label, read_data, readonly, require, rsi
import learn_impact as impact
import task_result
sys.path.insert(0,str(Path(__file__).resolve().parents[5]/'scripts/shared'))
from ws_sampling import center_spread, time_margin

KINDS={'live':'observed','fixture':'synthetic','replay':'replay'}
DEFAULT=Path.home()/'.codex/rsi-state'
SLUG=re.compile(r'[a-z0-9][a-z0-9_.-]{0,63}')


def measure(fn,*,task,skill,mode,sample,artifact,protocol,controls,judge,expected,guards,
            target,role='auto',repeats=7):
    """Instrument a caller-approved, deterministic read-only check. Never execute file contents.

    fn returns a mapping of all case IDs to decisions. The caller supplies a frozen
    judge file and a separately retained output. No task is inferred from a path.
    """
    require(callable(fn) and type(repeats) is int and 3<=repeats<=1001,
            'invalid repeat count or callback')
    require(isinstance(controls,dict) and controls,'missing experiment controls')
    require(all(Path(p).stat().st_size>0 for p in (sample,artifact,judge)),'empty evidence')
    lock=lambda:[task_result.file_id(p) for p in (sample,artifact,judge)]
    raw,proof,authority=lock()
    require(len({raw,proof,authority})==3,'independent input, output and judge required')
    scope=rsi.fingerprint(controls)
    truth=dict(expected)
    samples=[]
    answers=None
    for _ in range(repeats):
        begin=time.perf_counter_ns()
        values=fn()
        samples.append(time.perf_counter_ns()-begin)
        require(isinstance(values,dict) and (answers is None or values==answers),
                'unstable decisions; retain conflicting results for review')
        answers=dict(values)
    require(lock()==[raw,proof,authority] and controls and rsi.fingerprint(controls)==scope
            and truth==expected,'measurement inputs changed')
    result=dict(schema='skill-effect/1',task=task,skill=skill,mode=mode,
                sample_sha256=raw,artifact_sha256=proof,protocol=protocol,
                controls_sha256=scope,judge_sha256=authority,times_ns=samples,
                expected=truth,observed=answers,guards=guards,role=role,target=target)
    document(result,dict(task=task,skill=skill,mode=mode,sample=raw,proof=proof))
    return result


def metadata(state,task):
    """Never infer a timer or a zero error count from a generic receipt."""
    with closing(readonly(state/'ledger.sqlite3')) as db:
        row=db.execute('SELECT receipt,completion FROM tasks WHERE task=?',(label(task),)).fetchone()
    require(row and row[1],'closed task required')
    start,end=map(json.loads,row)
    require(start['task']==task and end.get('result') and start['check']!='package',
            'a structured task completion is required')
    result=task_result.view(dict(receipt=start,completion=end))
    require(result.get('build')==start.get('build') and result['mode'] in KINDS,
            'mismatched release or evidence class')
    times=[datetime.fromisoformat(t) for t in (start['started'],end['at'])]
    require(all(t.tzinfo for t in times) and times[1]>=times[0],'invalid time interval')
    return dict(task=task,skill=label(start['skill'],True),mode=result['mode'],
                revision=start['revision'],build=start.get('build'),check=start['check'],status=end['status'],
                started=times[0].timestamp(),finished=times[1].timestamp(),
                elapsed_ms=end.get('elapsed_ms'),retries=end.get('retries'),corrections=end.get('corrections'),
                sample=result.get('sample_sha256'),proof=result.get('artifact_sha256'))


def document(data,record):
    required={'schema','task','skill','mode','sample_sha256','artifact_sha256','target','role',
              'protocol','controls_sha256','judge_sha256','expected','observed','guards','times_ns'}
    require(isinstance(data,dict) and data.keys()==required and data['schema']=='skill-effect/1',
            'expected skill-effect/1 with complete controls')
    require(all(data[k]==record[k] for k in ('task','skill','mode')) and data['mode'] in KINDS,
            'producer, mode or task changed')
    require(data['sample_sha256']==record['sample'] and data['artifact_sha256']==record['proof']
            and record['sample']!=record['proof'] and all(impact.DIGEST.fullmatch(data[k] or '')
            for k in ('sample_sha256','artifact_sha256','controls_sha256','judge_sha256')),
            'input, proof or protocol mismatch')
    require(data['judge_sha256'] not in (record['sample'],record['proof']) and
            data['target'] in ('workflow','knowledge','skill') and data['role'] in ('before','after','auto')
            and isinstance(data['protocol'],str) and SLUG.fullmatch(data['protocol']) and label(data['protocol']),
            'invalid independent judge, target or protocol')
    times=data['times_ns']
    require(isinstance(times,list) and 3<=len(times)<=1001
            and all(type(t) is int and 0<t<=10**17 for t in times),'need repeated positive stage timings')
    guards=data['guards']
    require(isinstance(guards,dict) and 0<len(guards)<=128
            and all(SLUG.fullmatch(k) and type(v) is bool for k,v in guards.items()),'explicit guards required')
    expected,observed=data['expected'],data['observed']
    require(isinstance(expected,dict) and 0<len(expected)<=10000 and isinstance(observed,dict)
            and expected.keys()==observed.keys() and all(SLUG.fullmatch(k) for k in expected)
            and all(isinstance(v,str) and SLUG.fullmatch(v) for d in (expected,observed) for v in d.values()),
            'all expected checks need a decision')
    errors=sorted(rsi.fingerprint(k) for k in expected if observed[k]!=expected[k])
    center,mad=center_spread(times)
    return dict(protocol=data['protocol'],target=data['target'],role=data['role'],
                conditions=rsi.fingerprint([data['controls_sha256'],data['judge_sha256'],expected,
                                            sorted(guards),len(times)]),
                trials=len(times),median_ns=center,mad_ns=mad,
                checks=len(expected),errors=errors,guarded=all(guards.values()),digest=rsi.fingerprint(data))


def check_files(rec,sample,artifact):
    for path,key in ((sample,'sample'),(artifact,'proof')):
        require(path is not None and task_result.file_id(path)==rec[key] and path.stat().st_size>0,
                'supply the same nonempty input and artifact as the receipt')
    require(rec['sample']!=rec['proof'],'proof must be independent of input')


def active_uses(db,current,task):
    """Pin only the references actually used in this exact deliverable."""
    uses=[]
    for row in db.execute('SELECT item,revision,page,sample,proof,kind FROM applications WHERE task=?',
                          (task['task'],)):
        item,revision,page,sample,proof,kind=row
        if sample!=task['sample']:
            continue
        note=current.get(item)
        require(note and note['status'] in ('verified','resolved') and str(note['revision'])==revision
                and rsi.fingerprint(note['url'])==page and note['updated']<task['started']
                and KINDS[task['mode']]==kind and proof==task['proof'],
                'stale, conflicting or relabelled application')
        uses.append([item,revision,page])
    return sorted(uses)


def consider_use(db,state,rec,used,eligible,notes):
    for item in used:
        require(label(item) in eligible and item in notes,
                'applied items require a live, prior, revision-matched citation')
        data=dict(schema='learn-use/0.1',task=rec['task'],item=item,revision=notes[item]['revision'],
                  kind=KINDS[rec['mode']],verdict='applied',applied='Explicitly used in the attached output',
                  validation='',sample_sha256=rec['sample'],artifact_sha256=rec['proof'])
        impact.write_application(db,state,data,notes[item]['url'])


def source(current,before,edges):
    # Attribute a comparison only when the stated factor is isolated.
    if current['target']=='knowledge':
        if (not before['uses'] and len(current['uses'])==1 and current['revision']==before['revision']
                and current['build']==before['build']):
            return current['uses'][0][0]
    elif current['target']=='workflow':
        if (before['build'] and current['build'] and before['build']!=current['build']
                and current['uses']==before['uses']):
            return current['build']
    elif current['uses']==before['uses'] and before['revision']!=current['revision']:
        pins={e['pin'] for e in edges if e['skill']==current['skill'] and e['action']=='adopted'
              and e['old_rev']==before['revision'] and e['new_rev']==current['revision']
              and impact.in_force(e,current['started'])}
        if len(pins)==1:
            return next(iter(pins))
    return None


def compare(before,after):
    old,new=before['median_ns'],after['median_ns']
    margin=time_margin(old,before['mad_ns'],after['mad_ns'])
    saved=old-new
    fixed=len(set(before['errors'])-set(after['errors']))
    introduced=len(set(after['errors'])-set(before['errors']))
    if not (before['guarded'] and after['guarded']):
        verdict='guard_failed'
    elif before['status']!='passed' or after['status']!='passed':
        verdict='incomplete'
    elif introduced:
        verdict='new_errors'
    elif saved < -margin:
        verdict='slower'
    elif saved > margin or fixed:
        verdict='improved'
    else:
        verdict='within_margin'
    return dict(before_ms=old/1e6,after_ms=new/1e6,delta_ms=saved/1e6,
                faster=verdict=='improved' and saved>margin,slower=saved < -margin,
                margin_ms=margin/1e6,checks=after['checks'],errors_before=len(before['errors']),
                errors_after=len(after['errors']),fixed=fixed,introduced=introduced,verdict=verdict)


def store(db,state,data):
    cohort=rsi.fingerprint([data[k] for k in ('skill','check','mode','sample','target','protocol','conditions')])
    db.execute("""CREATE TABLE IF NOT EXISTS effect_samples(
        task TEXT PRIMARY KEY, cohort TEXT, role TEXT, record TEXT, reference TEXT, change_id TEXT)""")
    db.execute('CREATE INDEX IF NOT EXISTS effect_family ON effect_samples(cohort,role)')
    impact.check_sample(state,data['task'],data['sample'],db)
    impact.pin_kind(db,KINDS[data['mode']],data['sample'],data['proof'])
    previous=db.execute('SELECT * FROM effect_samples WHERE task=?',(data['task'],)).fetchone()
    if previous:
        require(json.loads(previous['record'])==data,'effect already recorded with different evidence')
        return previous['reference'],previous['change_id']
    before=change=None
    if data['role']!='before':
        edges=impact.current_edges(state)
        options=[]
        for row in db.execute("SELECT record FROM effect_samples WHERE cohort=? AND role IN ('before','auto')",(cohort,)):
            prior=json.loads(row[0])
            if prior['finished']>data['started'] or (prior['role']=='auto' and
                    (not prior['guarded'] or prior['status']!='passed')):
                continue
            identity=source(data,prior,edges)
            if identity:
                options.append((prior['finished'],prior['task'],identity))
        if options:
            _,before,change=max(options)
    db.execute('INSERT INTO effect_samples VALUES(?,?,?,?,?,?)',
               (data['task'],cohort,data['role'],json.dumps(data,sort_keys=True),before,change))
    return before,change


def attach(state,task,*,used=(),sample=None,artifact=None,effect=None):
    rec=metadata(state,task)
    check_files(rec,sample,artifact)
    require(used or effect,'select a measurement or confirmed application')
    require(not effect or not Path(effect).is_symlink(),'expected regular measurement file')
    measurement=document(read_data(str(effect))[0],rec) if effect else None
    require(len(set(used))==len(used)<=16,'duplicate or excessive applied items')
    eligible=impact.capture(state,task).get('eligible_items',[]) if used else []
    notes=impact.archives(state)
    result=dict(task=task,mode=rec['mode'],applied=sorted(used))
    with closing(impact.connect(state)) as db,db:
        db.execute('BEGIN IMMEDIATE')
        consider_use(db,state,rec,used,eligible,notes)
        if measurement:
            row=dict(rec,**measurement,uses=active_uses(db,notes,rec))
            before,change=store(db,state,row)
            result.update(reference=before,change=change,checks=row['checks'],errors=len(row['errors']),
                          stage_ms=row['median_ns']/1e6)
            if before:
                prior=json.loads(db.execute('SELECT record FROM effect_samples WHERE task=?',(before,)).fetchone()[0])
                result['comparison']=compare(prior,row)
    return result


def observations(rows):
    """Passive indicators include ordinary tasks with no supplied experiment."""
    walls=[e['elapsed_ms'] for _,e in rows if e.get('elapsed_ms') is not None]
    counters={}
    for k in ('retries','corrections'):
        values=[e[k] for _,e in rows if e.get(k) is not None]
        counters[k]=dict(known=len(values),total=sum(values) if values else None)
    return dict(tasks=len(rows),status=dict(Counter(e['status'] for _,e in rows)),
                with_findings=sum(bool(e['result']['observations']) for _,e in rows),
                measured=len(walls),median_elapsed_ms=median(walls) if walls else None,**counters)


def repeated_tasks(selected,applied):
    """Show raw, non-causal observations without requiring a measurement document.

    Match only identical independent inputs, check, producer, evidence class
    and retained output among selected receipts. Never count these as savings.
    """
    grouped=defaultdict(list)
    for task,(start,end,result) in selected.items():
        raw=result.get('sample_sha256')
        proof=result.get('artifact_sha256')
        if not raw or not proof or raw==proof or end['status']!='passed':
            continue
        key=(start['skill'],start['check'],result['mode'],raw,proof)
        grouped[key].append((datetime.fromisoformat(start['started']),task,start,end))
    for (name,_,mode,_,_),rows in grouped.items():
        previous={}
        for started,task,start,end in sorted(rows):
            uses=frozenset(applied.get(task,()))
            build=start.get('build'),start['revision']
            options=[]
            for (old,prior_uses),(finished,base,prior) in previous.items():
                if finished>started:
                    continue
                if old==build and not prior_uses and len(uses)==1:
                    target='knowledge'
                elif old!=build and prior_uses==uses:
                    target='workflow' if old[1]==build[1] else 'skill_revision'
                else:
                    continue
                options.append((finished,base,prior,target))
            if options:
                _,base,prior,target=max(options)
                values={}
                for key in ('elapsed_ms','retries','corrections'):
                    a,b=prior.get(key),end.get(key)
                    values[key]=dict(before=a,after=b,delta=a-b if None not in (a,b) else None)
                yield dict(skill=name,mode=mode,target=target,baseline=base,task=task,
                           comparable_stage=False,**values)
            previous[build,uses]=(datetime.fromisoformat(end['at']),task,end)


def overview(state,skill=None,tasks=None,only='both'):
    answer=dict(schema='work-effects/1',activity=[],followups=[],observed_pairs=[],
                comparisons=[],summaries=[],waiting=[])
    ledger=state/'ledger.sqlite3'
    if not ledger.is_file():
        return answer
    wanted=set(tasks) if tasks is not None else None
    selected={}
    with closing(readonly(ledger)) as db:
        for row in db.execute('SELECT task,receipt,completion FROM tasks WHERE completion IS NOT NULL'):
            key=row[0]
            if wanted is not None and key not in wanted:
                continue
            start,end=json.loads(row[1]),json.loads(row[2])
            if skill and start['skill']!=skill:
                continue
            result=end.get('result',{})
            if result.get('mode') not in KINDS or start.get('check')=='package':
                continue
            selected[key]=(start,end,task_result.view(dict(receipt=start,completion=end)))
    file=state/'learn/impact.sqlite3'
    records={};bindings={};seen=set();applied=defaultdict(set)
    if file.is_file():
        with closing(readonly(file)) as db:
            tables={r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
            if 'effect_samples' in tables:
                for key,rec,base,change in db.execute('SELECT task,record,reference,change_id FROM effect_samples'):
                    if key not in selected:
                        continue
                    records[key]=json.loads(rec)
                    bindings[key]=(base,change)
                for base in {k for k,_ in bindings.values() if k and k not in records}:
                    prior=db.execute('SELECT record FROM effect_samples WHERE task=?',(base,)).fetchone()
                    require(prior,'missing paired baseline')
                    records[base]=json.loads(prior[0])
            if 'hits' in tables:
                seen={k for k, in db.execute('SELECT DISTINCT task FROM hits')}
            if 'applications' in tables:
                for k,item,revision,kind in db.execute('SELECT DISTINCT task,item,revision,kind FROM applications'):
                    if k in selected and kind==KINDS[selected[k][2]['mode']]:
                        applied[k].add((item,revision))
    groups=defaultdict(list)
    following=defaultdict(list)
    releases=defaultdict(list)
    for edge in impact.current_edges(state):
        releases[edge['skill'],edge['new_rev']].append(edge)
    for task,(start,end,result) in selected.items():
        key=(start['skill'],result['mode'],start.get('build') or '',start['revision'])
        groups[key].append((task,end))
        for uid,version in applied.get(task,()):
            following['knowledge',uid,version,*key].append((task,end))
        for edge in releases[key[0],key[3]]:
            if impact.in_force(edge,datetime.fromisoformat(start['started']).timestamp()):
                following['skill',edge['pin'],edge['version'],*key].append((task,end))
    def in_scope(target):
        return only=='both' or (target=='knowledge')==(only=='knowledge')
    if only=='both':
        for (name,mode,build,revision),rows in sorted(groups.items()):
            answer['activity'].append(dict(skill=name,mode=mode,build=build or None,revision=revision,
                matched=sum(k in seen for k,_ in rows),applied=sum(k in applied for k,_ in rows),
                checked=sum(k in records for k,_ in rows),**observations(rows)))
    for (kind,item,version,name,mode,build,revision),rows in sorted(following.items()):
        if not in_scope(kind):
            continue
        answer['followups'].append(dict(target=kind,change=item,version=version,skill=name,mode=mode,
                                       build=build or None,revision=revision,**observations(rows)))
    passive={key:row for key,row in selected.items() if key not in records}
    answer['observed_pairs']=[r for r in repeated_tasks(passive,applied) if in_scope(r['target'])]
    pairs=defaultdict(list)
    for job in sorted(set(records)&set(selected)):
        after=records[job]
        if after['role']=='before' or not in_scope(after['target']):
            continue
        base,change=bindings[job]
        if not base:
            answer['waiting'].append(job)
            continue
        before=records[base]
        row=dict(task=job,baseline=base,skill=after['skill'],mode=after['mode'],target=after['target'],
                 protocol=after['protocol'],change=change,trials=after['trials'],
                 revision=after['revision'],
                 before_build=before['build'],after_build=after['build'],**compare(before,after))
        if after['target']=='knowledge':
            row.update(knowledge_revision=after['uses'][0][1],knowledge_page=after['uses'][0][2])
        answer['comparisons'].append(row)
        key=(after['mode'],after['target'],after['protocol'],before['build'] or '',after['build'] or '',
             change,row.get('knowledge_revision',''),row.get('knowledge_page',''))
        pairs[key].append((after['sample'],row,after['conditions'],before['errors'],after['errors']))
    for (mode,target,protocol,old,new,change,revision,page),rows in sorted(pairs.items()):
        by_sample=defaultdict(list)
        for sample,row,*details in rows:
            by_sample[sample].append((row,rsi.fingerprint(details)))
        good=[];rejected=Counter()
        for members in by_sample.values():
            # Never multiply votes by rerunning the same sample or assigning it to another skill.
            if len({(e['verdict'],e['skill'],seal) for e,seal in members})>1:
                rejected['mixed']+=1
                continue
            group=[e for e,_ in members]
            row=group[0]
            if row['verdict'] in ('guard_failed','incomplete'):
                rejected[row['verdict']]+=1
                continue
            good.append(dict(row,**{k:median(e[k] for e in group) for k in ('before_ms','after_ms','delta_ms')}))
        totals={k:sum(e[k] for e in good) if good else None for k in
                ('before_ms','after_ms','checks','fixed','introduced','errors_before','errors_after')}
        delta=totals['before_ms']-totals['after_ms'] if good else None
        verdicts=Counter(e['verdict'] for e in good)
        review=bool(rejected or verdicts['slower'] or verdicts['new_errors'])
        answer['summaries'].append(dict(mode=mode,target=target,protocol=protocol,change=change,
           knowledge_revision=revision or None,knowledge_page=page or None,
           before_build=old or None,after_build=new or None,
           distinct_inputs=len(by_sample),included=len(good),excluded=dict(rejected),
           change_ms=delta,change_pct=100*delta/totals['before_ms'] if good else None,
           faster=sum(e['faster'] for e in good),slower=sum(e['slower'] for e in good),
           error_delta=totals['errors_before']-totals['errors_after'] if good else None,
           verdicts=dict(verdicts),next='review' if review else
           'test_only' if mode=='fixture' else 'observe_live' if mode!='live' else
           'repeat' if len(good)<2 else 'check_scope',**totals))
    return answer


def regressions(report):
    """A weaker signal can trigger a review but can never authorize a change."""
    return [r for r in report.get('comparisons',[]) if r['mode']!='fixture' and
            r['verdict'] in ('new_errors','slower','guard_failed','incomplete')]


def render(report):
    if not any(report.get(k) for k in ('activity','summaries','observed_pairs','followups','waiting')):
        return []
    lines=['','## 任务耗时、复用与错误','',
           '总用时包括等待。阶段差值只比较同输入、同验收口径的测量，正值表示缩短。回放与样例单列。']
    for entry in report['activity']:
        wall=entry['median_elapsed_ms']
        cost='未知' if wall is None else f'{wall/1000:.3f} 秒'
        lines.append(f"- {entry['skill']} · {entry['mode']} · {(entry['build'] or entry['revision'])[:8]} · 任务 {entry['tasks']}，"
                     f"用时中位数 {cost}，知识匹配 {entry['matched']}，实际采用 {entry['applied']}。")
    for row in report['followups']:
        label='知识' if row['target']=='knowledge' else '技能改进'
        lines.append(f"- {label} {row['change'][:12]} · {row['skill']} · {row['mode']} · "
                     f"跟踪 {row['tasks']} 次，失败 {row['status'].get('failed',0)} 次，"
                     f"受阻 {row['status'].get('blocked',0)} 次。")
    for row in report['summaries']:
        if row['included']:
            lines.append(f"- {row['mode']} · {row['target']} · {row['protocol']} · "
                         f"{row['included']} 份去重输入，阶段差值 {row['change_ms']:+.3f} ms，"
                         f"超出波动范围且未新增错误的提速 {row['faster']} 份，变慢 {row['slower']} 份，"
                         f"错误 {row['errors_before']} → {row['errors_after']}，"
                         f"纠正 {row['fixed']}，新增 {row['introduced']}。")
        if row['next']=='review':
            lines.append('- 出现退化、证据冲突或保护项失败，需复核后再推广。')
    if report['comparisons']:
        lines+=['','| 任务 | 技能 | 来源 | 阶段中位数 ms | 波动范围 ms | 判错数 | 判定 |',
                '|---|---|---|---:|---:|---:|---|']
        verdicts=dict(improved='改善',slower='变慢',within_margin='波动内',guard_failed='保护项失败',
                      incomplete='未完成',new_errors='新增错误')
        for r in report['comparisons']:
            lines.append(f"| {r['task']} | {r['skill']} | {r['mode']} | {r['before_ms']:.3f} → {r['after_ms']:.3f} "
                         f"| {r['margin_ms']:.3f} | {r['errors_before']} → {r['errors_after']} | {verdicts[r['verdict']]} |")
        lines.append('')
    for row in report.get('observed_pairs',[]):
        def transition(key):
            values=row[key]
            if values['delta'] is None:
                return '未知'
            return f"{values['before']} → {values['after']}"
        lines.append(f"- 同输入同产物观察 · {row['skill']} · {row['mode']} · 总耗时 ms {transition('elapsed_ms')}，"
                     f"重试 {transition('retries')}，用户纠正 {transition('corrections')}。不计为节省。")
    if not report['summaries'] or report['waiting']:
        lines.append('- 缺少可配对的同条件测量时，时间与错误改善均不作估计。')
    return lines


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--state',type=Path,default=DEFAULT)
    cmd=p.add_subparsers(dest='op',required=True)
    r=cmd.add_parser('report')
    r.add_argument('--skill')
    r.add_argument('--task',action='append')
    a=cmd.add_parser('attach',help='bind an authorized measurement to a closed receipt')
    a.add_argument('--task',required=True)
    a.add_argument('--effect',type=Path)
    a.add_argument('--used',action='append',default=[])
    a.add_argument('--sample',type=Path,required=True)
    a.add_argument('--artifact',type=Path,required=True)
    args=p.parse_args(argv)
    try:
        if args.op=='report':
            result=overview(args.state,args.skill,args.task)
        else:
            require(args.effect or args.used,'select a measurement or confirmed application')
            result=attach(args.state,args.task,used=args.used,sample=args.sample,
                          artifact=args.artifact,effect=args.effect)
        print(json.dumps(result,allow_nan=False,ensure_ascii=False,indent=2))
    except (KeyError,ValueError,OSError,TypeError,sqlite3.Error,OverflowError,AttributeError):
        p.error('check the task identity, matched revision, files and comparison controls')
    return 0


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main())
