"""Bind explicitly supplied checks to the right producer and input.

Replaying a recorded task proves only the listed checks. Later live effects
continue to come exclusively from the existing Learn impact ledger.
"""
from collections import defaultdict
from pathlib import Path

from learn_input import label, require, attachments, rsi
from task_result import file_id


def files(values, selected):
    result={}
    for value in values:
        key,sep,path=value.partition('=')
        require(sep and key in selected and key not in result and path and path!='-',
                'each input must belong to one selected task')
        value=Path(path).expanduser()
        require(value.is_file() and not value.is_symlink() and value.stat().st_size>0,
                'nonempty regular file required')
        result[key]=file_id(value)
    return result


def bind(rows,args):
    selected={r['task'] for r in rows}
    reports=attachments(args.checks,selected)
    samples=files(args.sample,selected)
    outputs=files(args.artifact,selected)
    require(reports.keys()==samples.keys()==outputs.keys(),
            'supply a sample, an artifact and checks for each replay')
    for r in rows:
        key=r['task']
        live=r.get('task_result') or {}
        if live:
            r['attachment']={k:live.get(k) for k in ('mode','sample_sha256','artifact_sha256','report_sha256')}
        if key not in reports:
            continue
        data,proof=reports[key]
        require(isinstance(data,dict) and set(data)=={
            'schema','skill','task','mode','sample_sha256','artifact_sha256','checks'}
            and data['schema']=='learn-checks/1' and data['skill']==r['skill'] and data['task']==key
            and data['mode'] in ('replay','fixture'),'wrong replay or producer')
        require(data['sample_sha256']==samples[key] and data['artifact_sha256']==outputs[key]
                and len({samples[key],outputs[key],proof})==3,'wrong or reused evidence')
        checks=data['checks']
        require(isinstance(checks,dict) and 0<len(checks)<=64
                and all(label(k) and type(v) is bool for k,v in checks.items()),'invalid guard results')
        if r['source']=='ledger':
            require(live and all(live.get(k)==data[k] for k in ('mode','sample_sha256','artifact_sha256')),
                    'receipt and replay do not match')
        r['replay']=dict(data,proof_sha256=proof)


def distribute(result):
    """Prefer independent producers within the same priority tier, retaining every candidate."""
    available=result['skills']+result['deferred']
    ranked=[]
    for priority in sorted({p['priority'] for p in available},reverse=True):
        group=[p for p in available if p['priority']==priority]
        seen=set()
        for item in group:
            if item['skill'] not in seen:
                seen.add(item['skill'])
                ranked.append(item)
        ranked.extend(item for item in group if item not in ranked)
    result['skills'],result['deferred']=ranked[:3],ranked[3:]


def mark_sources(result,rows):
    sources={r['task']:r for r in rows}
    for item in result['knowledge']:
        modes={source.get('replay',source.get('attachment',{})).get('mode','unspecified')
               for key in item['tasks'] for source in [sources.get(key,{})]}
        if 'fixture' in modes:
            item['controlled_only']=True
    for task in result['tasks']:
        row=sources[task['task']]
        check=row.get('replay')
        if row.get('attachment'):
            task['attachment']=row['attachment']
        if check:
            task['replay']=check


def attach(result,rows,*,prepared=False):
    distribute(result)
    if not prepared:
        mark_sources(result,rows)
    by_skill=defaultdict(list)
    for task in result['tasks']:
        check=task.get('replay')
        if result['only']=='knowledge':
            continue
        candidates=[p for p in result['skills']+result['deferred']
                    if p['skill']==task['skill'] and task['task'] in p['tasks']]
        by_skill[task['skill']].append(dict(
            task=task['task'],revision=task.get('revision'),status=task['status'],
            evidence=check or task.get('attachment'),
            checks=[dict(item=p['id'],target=p['target'],test=p['test'],limit=p['limit'],
                         shortlist=p in result['skills']) for p in candidates]))
    return {k:dict(schema='learn-regression/1',skill=k,cases=v) for k,v in by_skill.items()}


def render(result):
    lines=[]
    if result.get('regressions'):
        lines+=['','## 按技能复验','',
                '前三条是本次优先建议。其余候选仍保留对应生产者、样本和验收条件。','']
        for skill,entry in result['regressions'].items():
            tests=sum(len(case['checks']) for case in entry['cases'])
            lines.append(f"- {skill} · {len(entry['cases'])} 个任务 · {tests} 条复验条件")
    for t in result['tasks']:
        if t.get('replay'):
            record=t['replay']
            checks=record['checks']
            mode='历史重放' if record['mode']=='replay' else '受控样例'
            lines.append(f"- {t['task']} · {mode} · 检查通过 {sum(checks.values())}/{len(checks)} · 样本 {record['sample_sha256'][:12]}")
    if any(t.get('replay') for t in result['tasks']):
        lines+=['','检查结果由指定验收器提供，摘要只绑定输入和结果。历史重放、受控样例均不计为后续实战收益。']
    return lines
