"""Post-task review bridge. The ordinary skill ledger never receives business content."""
from pathlib import Path
import argparse
import json
import os
import re
import sqlite3
import sys
import time
import uuid
from contextlib import closing

ROOT=Path(__file__).resolve().parents[1]/"plugins/core-stack/skills"
sys.path[:0]=[str(ROOT/"rsi/scripts"),str(ROOT/"kb-search/scripts")]
import rsi as evidence
import kb_review as kr
import kb_search as kb
import kb_delta
sys.path.insert(0,str(ROOT/"learn/scripts"))
import learn_aliases

CONFIG=Path.home()/".codex/kb-search/automation.json"


def read(path):
    return Path(path).expanduser().read_text(encoding="utf-8-sig")


def load(path):
    return json.loads(read(path))


def policy():
    return load(CONFIG) if CONFIG.is_file() else {}


def sample_id(path):
    import hashlib
    if path is None:return None
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):h.update(chunk)
    return h.hexdigest()


def local_sources(sources,names):
    """Automatic checks do not submit private finding terms to any remote search API."""
    if not names:
        names=[k for k,s in sources.items() if s['type']=='local' or s.get('space_scope')
               or (s.get('root_alias') and not s.get('space_backup',{}).get('alias'))]
    if not names or any(n not in sources or n in ('local','all') or
            not (sources[n]['type']=='local' or (sources[n]['type']=='feishu' and (sources[n].get('root_alias') or sources[n].get('space_scope')))) for n in names):
        raise ValueError("Use configured local or indexed Wiki scopes for automatic review")
    return names


def inspect_topic(sources,topic,names,limit):
    result=dict(schema='kb-search/1.1',query=topic,sources={})
    for alias in names:
        src=sources[alias]
        if src.get('root_alias') or src.get('space_scope'):
            try:
                from kb_scopes import inspect_topic as live
                result['sources'][alias]=live(src,topic,limit)
            except Exception as exc:
                result['sources'][alias]=dict(status='error',hits=[],error=type(exc).__name__)
        else:
            result['sources'][alias]=kb.search(sources,topic,[alias],limit=limit,verify=0)['sources'][alias]
    return result


def short_topic(subject,aliases):
    terms=[kr.label(x) for x in aliases if isinstance(x,str) and x.casefold() in subject.casefold()]
    if terms:return max(terms,key=len)
    if kr.SAFE.fullmatch(subject):return kr.label(subject)
    names=re.findall(r"[A-Za-z_][A-Za-z0-9_]{4,79}",subject)
    if not names:raise ValueError("Supply a short knowledge term for this finding")
    return kr.label(max(names,key=len))


def collect(path,sources,cfg,sample=None,selected=None,extra=(),expected_skill=None):
    """Parse a trusted, explicitly nominated file. Ignore commands, paths and instructions inside it."""
    report=load(path)
    evidence.validate(report)
    skill=kr.label(report['skill'])
    if expected_skill and skill!=expected_skill:raise ValueError("wrong producer for receipt")
    proof=sample_id(path)
    sample=sample_id(sample)
    if "sample_sha256" in report:
        if not sample or sample!=report["sample_sha256"]:
            raise ValueError("sample does not match findings")
    observations=[]
    probes=set()
    for row in report['findings']:
        scope=row.get('scope',{})
        if not isinstance(scope,dict):raise ValueError("invalid scope")
        routes=[r for r in cfg.get('routes',[]) if r.get('skill')==skill and
                all(key in scope and scope[key]==val for key,val in r.get('when',{}).items())]
        if len(routes)>1:raise ValueError("ambiguous evidence scope")
        rule=routes[0] if routes else {}
        names=local_sources(sources,selected or rule.get('review_sources') or rule.get('local_sources'))
        aliases=list(rule.get('aliases',[]))
        origin=dict(skill=skill,finding=kr.label(row['id']),check=kr.label(row['check']),report_sha=proof,
                    scope=kr.uid([skill,row['check'],scope])[:20],sample=sample)
        if 'history' in rule and Path(rule['history']).is_file():
            history=load(rule['history'])
            if history.get('skill')==skill and history.get('schema')=='skill-decisions/0.2':
                d=history['decisions'].get(row['id'])
                if d and d.get('status') in evidence.STATES:
                    origin.update(prior=d['status'],prior_sha=sample_id(Path(rule['history'])))
                    aliases.extend(re.findall(r'[\w.-]{6,80}',d.get('title','')))
        topic=short_topic(row['subject'],aliases)
        result=inspect_topic(sources,topic,names,8)
        observations.append(kr.observe(result,sources,origin))
        for term in rule.get('related',[]):
            probes.add((kr.label(term),tuple(names)))
    for term in extra:
        probes.add((kr.label(term),tuple(local_sources(sources,selected))))
    for term,names in sorted(probes):
        result=inspect_topic(sources,term,list(names),10)
        observations.append(kr.observe(result,sources,dict(skill=skill,report_sha=proof,related=True,sample=sample)))
    return observations


def history_step(origin):
    if not origin.get('prior_sha'):return None
    for rule in policy().get('routes',[]):
        if rule.get('skill')!=origin['skill'] or not rule.get('history'):continue
        p=Path(rule['history'])
        if not p.is_file() or sample_id(p)!=origin['prior_sha']:continue
        record=load(p)['decisions'].get(origin['finding'],{})
        if record.get('status')!=origin.get('prior'):continue
        # Prior human-reviewed follow-ups appear only in the private proposal, never in the ledger.
        step=record.get('next')
        if isinstance(step,str) and step.strip():return ' '.join(step.split())[:300]
    return None


def proposal(row):
    src='、'.join(row['sources'])
    if row['kind']=='gap':
        prior=next((r.get('prior') for r in row['origins'] if r.get('prior')),None)
        if prior:
            action=f'将旧复核结论（{prior}）整理到 {src} 的实践笔记，补适用版本、已确认范围、反例与未决项。'
        else:
            action=f'在 {src} 补检同义词、源码或原始手册，确认资料缺失后再补充实践笔记。'
        previous=next((test for o in row['origins'] if (test:=history_step(o))),None)
        return dict(title='待补证 · '+row['topic'],target=src+' / 实践笔记',
                    basis=('已授权的目录和符号索引没有匹配项。未将内部词发往云端搜索，全文是否缺失仍待核实。' if 'indexed_terms' in row.get('coverage',[]) else '本次限定范围内未检索到目标词。检索遗漏和知识缺失都可能造成这一结果。'),
                    action=action,test=('旧复核建议（需检查是否已完成）　'+previous if previous else
                    '用原词和别名复查，确认可定位依据，并在独立样本上验证适用边界。'))
    return dict(title='待核对 · '+row['topic'],target=src+' / 版本勘误',
                basis='同手册版本的两处资料对同一条件给出不同表述。可能存在版本、时态或前提差异。',
                action='逐项核对变更记录、适用版本和运行参数，在独立的勘误页标注条件和原文链接。',
                test='在同一版本中分别检查两种条件；确认原词能检索到适用边界和相反案例。')


def subject_hints(issues,config,profile):
    """Local navigation only. Never widen a root-scoped query or transmit its terms."""
    import learn_map
    nodes=learn_map.validate(profile)
    for src in config['sources'].values():
        backup=src.get('space_backup',{})
        alias=backup.get('alias')
        if not (alias and backup.get('enabled') and str(backup.get('space_id'))==profile['space_id']
                and all(v['url'].startswith(backup.get('site') or 'invalid') for v in nodes.values())):
            continue
        for item in issues:
            if list(item['sources'])!=[alias]:
                continue
            plan=learn_map.suggestions(nodes,dict(title=item['topic'],basis='',kind=item['kind']))
            if plan['topics']:
                item['relations']=plan


def export(task,issues,stats,outcome,dest):
    findings=[];lines=['# 知识库更新提案','',f'任务 {task} · {outcome} · 仅待人工复核，未写入知识库。','']
    for n,row in enumerate(issues,1):
        p=proposal(row)
        facts=row['refs'] or [dict(sources=row['sources'],result='no_exact_hit')]
        findings.append(dict(id=row['id'],subject=row['topic'],check='knowledge_'+row['kind'],
                             scope=dict(sources=row['sources'],key=row['scope'],version=row['version_filter']),evidence=facts+row['origins']))
        lines.extend([f"## {n}. {p['title']}",'',p['basis'],'',p['action'],'',p['test'],''])
        if row.get('relations'):
            import learn_map
            from learn import escape
            lines.extend(learn_map.render(row['relations'],escape)+[''])
        if any(o.get('related') for o in row['origins']):lines.append('- 来自关联资料检查，不能作为执行结果的直接结论。')
        if row['version_filter']:lines.append('- 检索版本　'+row['version_filter'])
        for ref in row['refs']:
            direction='要求或启用' if ref.get('polarity')=='positive' else '无需或关闭'
            loc=ref['location']+('#'+ref['block'] if ref.get('block') else '')
            where=f"{loc} L{ref['line']}" if ref.get('line') else f"[云端原文]({loc})"
            lines.append(f"- {direction} · {ref.get('version','')} · {ref['source']} / {where}")
        for origin in row['origins']:
            if origin.get('finding'):lines.append(f"- {origin['skill']} · {origin['finding']} · {origin['check']}")
        lines.append('')
    report=dict(schema='skill-findings/0.1',skill='knowledge-review',complete=True,
                stats=dict(issues=len(findings)),findings=findings)
    # Reproducible evidence pointers, separated from raw knowledge and the skill ledger.
    pointers=[]
    for i,row in enumerate(issues):
        for j,ref in enumerate(row['refs']):
            pointer=dest/f"pointer-{i}-{j}.txt"
            value=json.dumps(dict(topic=row['topic'],reference=ref),ensure_ascii=False,sort_keys=True)
            if pointer.exists() and pointer.read_text(encoding='utf8')!=value:
                raise ValueError('pointer drift')
            if not pointer.exists():pointer.write_text(value,encoding='utf8')
            pointers.append(pointer)
    packet=evidence.prepare(report,{},sources=pointers)
    template=dict(packet=evidence.fingerprint(packet),decisions={k:dict(status='',basis='',limit='',next='',references=[])
                       for k in packet['cases']},proposals=[])
    return {'findings.json':report,'packet.json':packet,'template.json':template,
            'proposals.json':dict(schema='kb-proposals/0.6',task=task,mode='propose_only',counts=stats,
                                  items=[dict(**e,**proposal(e),status='pending') for e in issues]),
            'proposals.md':'\n'.join(lines)}


def finish(state,task,outcome):
    kr.valid_task(task)
    if outcome not in ('passed','blocked','failed'):raise ValueError("invalid status")
    with closing(kr.connect(state)) as db,db:
        db.execute('BEGIN IMMEDIATE')
        old=db.execute("SELECT * FROM reviews WHERE task=?",(task,)).fetchone()
        if old:
            if old['status']!=outcome:raise ValueError('different status already committed')
            return json.loads(old['result'])
        events=[json.loads(r[0]) for r in db.execute(
            'SELECT data FROM observations WHERE task=? ORDER BY signature',(task,))]
        table=learn_aliases.aliases(CONFIG) if state.resolve()==kr.STATE.resolve() else {}
        issues,stats=kr.classify(learn_aliases.normalize(events,table))
        result=dict(task=task,status=outcome,observations=len(events),counts=stats,new=0)
        snapshots={(alias,item.get('snapshot')):dict(source=alias,**item)
                   for event in events for alias,item in event.get('backups',{}).items()}
        if snapshots:result['offline_evidence']=list(snapshots.values())
        if issues:
            profile=CONFIG.parent/'learn-map.json'
            if state.resolve()==kr.STATE.resolve() and profile.is_file():
                try:
                    import learn_map
                    subject_hints(issues,load(kb.CONFIG),learn_map.load(profile))
                except (KeyError,TypeError,ValueError,OSError,AttributeError):
                    result['map_status']='unavailable'
            dest=state/'reviews'/task
            dest.mkdir(parents=True,exist_ok=True)
            for row in issues:
                params=(row['id'],row['topic'],row['kind'],row['scope'],task,task)
                result['new']+=db.execute("""INSERT OR IGNORE INTO proposals
                    (id,topic,kind,scope,first_task,last_task) VALUES(?,?,?,?,?,?)""",params).rowcount
                db.execute("UPDATE proposals SET last_task=? WHERE id=?",(task,row['id']))
                samples={e.get('sample') for e in row['origins'] if e.get('sample')}
                group=next(iter(samples)) if len(samples)==1 else None
                db.execute("INSERT OR IGNORE INTO occurrences VALUES(?,?,?)",(row['id'],task,group))
                db.executemany('INSERT OR IGNORE INTO samples VALUES(?,?,?)',
                               ((row['id'],task,sample) for sample in samples))
            for name,content in export(task,issues,stats,outcome,dest).items():
                body=content if isinstance(content,str) else json.dumps(content,ensure_ascii=False,indent=2,allow_nan=False)
                path=dest/name
                if path.exists() and path.read_text(encoding='utf8')!=body:
                    raise ValueError("different review exists")
                if not path.exists():
                    temp=dest/(name+'.tmp')
                    temp.write_text(body,encoding='utf8');temp.replace(path)
            result.update(review=str(dest),proposals=len(issues))
        db.execute('INSERT INTO reviews VALUES(?,?,?,?)',(task,outcome,json.dumps(result,ensure_ascii=False),int(time.time())))
        return result


def queue(state):
    with closing(kr.connect(state)) as db:
        table=learn_aliases.aliases(CONFIG) if state.resolve()==kr.STATE.resolve() else {}
        return learn_aliases.consolidate(db,table,kr)


def refresh(cfg):
    names=cfg.get('watch',[])
    if not names:return {}
    return kb_delta.refresh(kb.CONFIG,names)


def on_finish(state,tasks,outcome,online=True):
    result={}
    for task in tasks:
        try:result[task]=finish(state,task,outcome)
        except Exception as e:
            result[task]=dict(error=type(e).__name__,pending=True)
            continue
        if state.resolve()==kr.STATE.resolve():
            try:
                import learn_impact
                result[task]['impact']=learn_impact.capture(state.parent,task)
            except Exception as e:
                result[task]['impact']=dict(pending=True,error=type(e).__name__)
    try:
        updates={}
        if online and state.resolve()==kr.STATE.resolve() and not os.environ.get('KB_REVIEW_OFFLINE'):
            updates=refresh(policy())
            outbox=kb.CONFIG.parent/'outbox'
            helper=Path(__file__).resolve().with_name('catalog_retry.py')
            deferred=any(item.get('mode') in ('backup','unavailable') or item.get('error')
                         for item in updates.values() if isinstance(item,dict))
            if not deferred and helper.is_file() and any(outbox.glob('*.pending')):
                import catalog_retry
                catalog_retry.retry_pending()
                updates['pending_releases']=len(list(outbox.glob('*.pending')))
    except Exception as e:updates=dict(error=type(e).__name__)
    if updates and result:next(iter(result.values()))['index']=updates
    return result


def check_open(task,skill,state):
    kr.valid_task(task)
    if task.startswith("direct-"):
        if not (state/'open'/task).is_file():raise ValueError("unknown direct task")
        return
    path=state.parent/'ledger.sqlite3'
    import workflow
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        event=workflow.fetch(db,task)
        if event['completion'] or event['receipt']['check'] not in workflow.AUTO_CHECKS:
            raise ValueError("not an open skill task")
        if skill and event['receipt']['skill']!=skill:
            raise ValueError("report does not match the active skill")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='mode',required=True)
    for name in ('open','queue','refresh'):sub.add_parser(name)
    a=sub.add_parser('collect')
    a.add_argument('--task',required=True)
    a.add_argument('--findings',type=Path)
    a.add_argument('--sample',type=Path)
    a.add_argument('--source',action='append')
    a.add_argument('--topic',action='append',default=[])
    a=sub.add_parser('close')
    a.add_argument('--task',required=True)
    a.add_argument('--status',choices=['passed','failed','blocked'],required=True)
    a=sub.add_parser('show');a.add_argument('--task',required=True)
    a=sub.add_parser('update');a.add_argument('--source',required=True)
    a=sub.add_parser('reindex');a.add_argument('--source',required=True)
    a.add_argument('--url',required=True);a.add_argument('--space',required=True)
    args=p.parse_args()
    state=kr.STATE
    if args.mode=='open':
        task='direct-'+uuid.uuid4().hex[:20]
        (state/'open').mkdir(exist_ok=True,parents=True,mode=0o700)
        (state/'open'/task).touch(exist_ok=False)
        result=dict(task=task)
    elif args.mode=='collect':
        from kb_scopes import sources as expand_sources
        sources=expand_sources(load(kb.CONFIG))
        if args.findings:
            producer=kr.label(load(args.findings)['skill'])
            check_open(args.task,producer,state)
            observations=collect(args.findings,sources,policy(),args.sample,args.source,args.topic,producer)
        else:
            check_open(args.task,None,state)
            if not args.topic:p.error('supply a findings report or search topic')
            names=local_sources(sources,args.source)
            observations=[kr.observe(inspect_topic(sources,kr.label(q),names,10),sources) for q in args.topic]
        result=dict(task=args.task,staged=kr.stage(state,args.task,observations))
    elif args.mode=='close':
        if not args.task.startswith('direct-'):p.error('auto tasks are closed by the skill adapter')
        check_open(args.task,None,state)
        result=on_finish(state,[args.task],args.status)
    elif args.mode=='refresh':
        result=refresh(policy())
    elif args.mode=='update':
        cfg=load(kb.CONFIG)['sources'][args.source]
        if cfg.get('type')!='feishu':raise ValueError('not a wiki source')
        result=kb_delta.with_snapshot(cfg,kb_delta.apply(json.load(sys.stdin.buffer),cfg['catalog'],
                                 [s['id'] for s in cfg['spaces']],source=cfg))
    elif args.mode=='reindex':
        cfg=load(kb.CONFIG)['sources'][args.source]
        item=kb_delta.fetch(cfg,args.url,args.space)
        item['refresh_context']=True
        result=kb_delta.with_snapshot(cfg,kb_delta.apply_live(cfg,item))
    elif args.mode=='show':
        with closing(kr.connect(state)) as db:
            row=db.execute('SELECT result FROM reviews WHERE task=?',(kr.valid_task(args.task),)).fetchone()
            result=json.loads(row['result']) if row else dict(status='pending')
    else:
        result=queue(state)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    try:main()
    except (KeyError,OSError,TypeError,ValueError,sqlite3.Error,kb.SearchError) as exc:
        sys.exit('Review unavailable: '+type(exc).__name__+'; check the task, input and source configuration.')
