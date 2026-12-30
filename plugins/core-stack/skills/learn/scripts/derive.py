"""Propose knowledge edits and testable workflow changes from bounded evidence."""
from collections import Counter
import re
import math
from learn_input import kb_review, label, phrase, require, rsi


def item(row, kind, title, basis, target, action, test, *, limit, refs, priority=2, existing=None):
    require(bool(refs),"missing evidence")
    core=dict(skill=row['skill'],kind=kind,title=title,basis=basis,target=target,
              action=action,test=test,limit=limit)
    key=existing or rsi.fingerprint(core)[:24]
    return dict(core,id=key,tasks=[row['task']],evidence=refs,priority=priority,
                disposition='linked' if existing else 'draft')


def sources(row):
    return ["任务 "+row["task"]]


def prior_knowledge(row):
    """Use task-local issues only. Preserve the original ID and never enqueue them again."""
    issues,stats=kb_review.classify(row['observations'])
    results=[]
    for issue in issues:
        uid=issue['id']
        if row["prior_items"].get(uid)!='pending':
            continue
        topic=phrase(issue['topic'])
        alias='、'.join(phrase(n) for n in issue['sources'])
        refs=sources(row)+['知识提案 '+uid]+['原记录 '+s for s in row.get('source_ids',{}).get(uid,[])]
        if issue['kind']=='conflict':
            sides=Counter(r.get('polarity') for r in issue['refs'])
            for r in issue['refs']:
                location=str(r.get('location') or '')
                if not re.fullmatch(r'https://[\w.-]+\.(?:feishu\.cn|larksuite\.com)/wiki/[\w-]+',location):
                    location='资料 '+rsi.fingerprint(location)[:12]
                position=str(r.get('block') or r.get('line') or '')
                if position and re.fullmatch(r'[\w-]+',position):
                    location+=' #'+position
                side='正向' if r.get('polarity')=='positive' else '反向'
                refs.append(side+' · '+phrase(r.get('original_manual') or r.get('manual','未知手册'))+
                    ' · '+phrase(r.get('version') or '未标版本')+' · 修订 '+str(r.get('revision') or '未标注')+' · '+location)
            results.append(item(row,'conflict',topic,
                f"在 {alias} 的历史复核中，正向表述 {sides['positive']} 处，反向表述 {sides['negative']} 处。",
                alias+" / 版本勘误","对照版本、前提与生效时间，分开记录默认行为和显式配置。",
                "回读两处原文并用对应版本做对照。未验证前保留两种说法。",
                limit="关联资料存在文字差异，不能推断任务中的实际行为。",
                refs=refs,priority=3,existing=uid))
            continue
        basis=f"历史任务在 {alias} 的指定检索范围内未找到精确证据。"
        limits=["仅代表该次检索范围，不能推断其他来源也缺失。"]
        steps=[]
        matched=[]
        for origin in issue['origins']:
            fid=origin.get('finding')
            if not fid or origin.get('skill')!=row['skill']:
                continue
            refs.append("发现 "+label(fid))
            if origin.get('report_sha')==row.get('report_sha') and row.get('report'):
                matched.extend(r for r in row['report']['findings'] if r['id']==fid)
            prior=row.get('decisions',{}).get(fid)
            if prior and origin.get('prior_sha')==row.get('review_sha'):
                refs.append("历史复核 "+label(prior["status"]))
                basis+=" 既有证据："+phrase(prior['basis'],1200)
                limits.append(phrase(prior['limit'],900))
                steps.append("历史建议（先核对是否已实施）："+phrase(prior['next'],900))
        for entry in matched:
            for fact in entry['evidence']:
                pct=fact.get('share_pct')
                if type(pct) in (float,int):
                    basis+=f" 本次报告中的该项占比为 {pct:.3f}%。"
        results.append(item(row,'gap',topic,basis,alias+" / 实践笔记",
            "将可核实的观察、适用条件和未决问题分别写入案例，用原词关联来源。",
            " ".join(steps) or "先查别名和现有条目，再用独立输入检查适用条件。",
            limit=' '.join(limits),refs=refs,existing=uid))
    return results,stats


def report_signals(row):
    """Shared missing fields and recurring open questions are checks, not execution failures."""
    report=row.get('report')
    if not report:
        # A minimal receipt may still have hashed links to unresolved historical reviews.
        links = {o.get("finding"):o.get("prior") for e in row["observations"]
                 for o in [e.get("origin",{})] if o.get("skill")==row["skill"]
                 and o.get("finding") and o.get("prior_sha") and o.get("prior") in
                 ("partial","needs_evidence","conflict")}
        if not links:
            return []
        return [item(row,"open_evidence","复核时列出仍缺证据的历史判断",
                f"本次有 {len(links)} 个发现与历史未决记录相关，缺少独立补证。",
                row['skill']+" / 复核交接","按发现 ID 列出历史状态和待核实范围，保留样本标识。",
                "对照已解决和未决的两个实例，新增输入必须重新验收。",
                limit="只使用账本中的关联标记，需复核原始报告。",refs=sources(row)+
                ["发现 "+label(k)+" · "+label(v) for k,v in sorted(links.items())])]
    if not report["findings"]:
        return []
    rows=report['findings']
    parent=row['skill']
    refs=sources(row)+["报告 "+row['report_sha'][:16]]
    result=[]
    missing=[]
    for name,records in (("scope",[r.get("scope",{}) for r in rows]),
                          ("inputs",list(report.get('inputs',{}).values()))):
        if not records or not all(isinstance(r,dict) for r in records):
            continue
        fields=sorted(set.intersection(*(set(r) for r in records)))
        for f in fields:
            if (all(r[f] is None for r in records) and re.fullmatch(r'[\w.-]{1,60}',f)
                    and not any(v.endswith("."+f) for v in missing)):
                missing.append(name+"."+f)
    if missing and len(rows)>=2:
        proposal=item(row,'metadata','补齐报告的复核条件',
            "本次报告中始终为空的字段包括 "+"、".join(missing[:12])+"。",
            parent+" / 报告生成与完整性检查",
            "在生成报告时从已授权输入或显式参数带入可核实的字段，余项保留未知并列出补采提示，保留旧输入兼容性。",
            "用字段齐全、部分缺失和相互矛盾的三份输入回归。已知值原样保留，缺失有提示，矛盾不得自动填充。",
            limit="空值可能是可选字段。先确认哪些影响判断，不能按文件名推断环境。",
            priority=3,refs=refs+[f"{row['task']} · {len(rows)} 条观察"]+
            ["发现 "+label(r["id"]) for r in rows[:6]])
        # Row count is evidence, not the identity of a missing-field proposal.
        proposal["id"]=rsi.fingerprint([parent,"metadata",row.get("revision"),
                                       row.get("evidence_summary",{}).get("mode"),missing])[:24]
        result.append(proposal)
    open_items=[(r['id'],row['decisions'][r['id']]['status']) for r in rows
                if r['id'] in row.get('decisions',{}) and
                row['decisions'][r['id']]['status'] in ('needs_evidence','partial','conflict')]
    if open_items:
        tally=Counter(v for _,v in open_items)
        result.append(item(row,'open_evidence','重跑时自动附上未决项的补证清单',
            f"{len(open_items)} 个发现 ID 与历史未决项相同，"+"，".join(f"{k} {v} 项" for k,v in sorted(tally.items()))+"。",
            parent+" / 扫描结果与复核交接",
            "按发现 ID 和适用范围关联历史判断，分别展示已确认部分、未知部分及下一项验证。对比原始样本摘要，标明重复分析。",
            "同一输入重复导出不增加独立样本。新样本和版本变化要单列，不能自动继承旧结论。",
            limit="发现重复出现只证明需要核对，不代表当前执行失败或应更改分类。",
            refs=refs+["历史复核 "+row["review_sha"][:16]]+["发现 "+label(k) for k,_ in open_items[:6]]))
    return result


LESSONS={'fix':'故障解决记录','optimization':'优化实践','method':'实践方法'}
FRICTION={'manual':'脚本','correction':'确定性检查','failure':'前置检查','retry':'重试与诊断'}


UNKNOWN=re.compile(r"(?i)^(?:n/?a|none|unknown|not (?:run|verified|tested|checked)|tbd|todo|"
                   r"待(?:验证|补充|确认)|无|未(?:测|测试|运行|验证|确认|执行)|未知)[。.!！ ]*$")


def improvement(metrics):
    if not isinstance(metrics,dict) or set(metrics)!={'metric','before','after','unit','direction','comparable'}:
        return None
    before,after=metrics['before'],metrics['after']
    if (metrics['comparable'] is not True or
            not all(type(n) in (int,float) and math.isfinite(n) for n in (before,after))):
        return None
    if not (metrics['direction']=='lower' and after<before or metrics['direction']=='higher' and after>before):
        return None
    name,unit=phrase(metrics['metric'],80),phrase(metrics['unit'],24)
    if UNKNOWN.fullmatch(name) or UNKNOWN.fullmatch(unit):
        return None
    return f"{name}实测从 {before} {unit} 到 {after} {unit}。"


def event_items(row,only):
    knowledge,skills,held=[],[],[]
    for e in row["events"]:
        fields={'kind','topic','scope','observation','action','result','verification',
                'boundary','evidence','step','repeatable','comparison','version'}
        require(isinstance(e,dict) and set(e)<=fields,"unexpected event fields")
        kind=e['kind']
        require(kind in LESSONS or kind in FRICTION,"invalid event kind")
        require(type(e.get("repeatable",False)) is bool,"invalid repeatable flag")
        text={k:phrase(v) for k,v in e.items() if k not in ('kind','repeatable','comparison')}
        topic=text['topic']
        channel='knowledge' if kind in LESSONS else 'skill'
        if only=='knowledge' and channel=='skill':
            continue
        if only=='skill' and channel=='knowledge' and not e.get('repeatable'):
            continue
        def hold(reason):
            if only in ('both',channel) or (only=='skill' and e.get('repeatable')):
                held.append(dict(task=row['task'],topic=topic,event=rsi.fingerprint(e)[:20],
                                 channel=channel if only=='both' else only,reason=reason))
        def known(field):
            return bool(text.get(field) and not UNKNOWN.fullmatch(text[field]))
        ref=text.get('evidence')
        if not all(known(k) for k in ('topic','scope','observation','evidence')):
            hold('缺证据、可定位的观察或适用范围')
            continue
        refs=sources(row)+[ref]
        limits=text.get("boundary","只确认所列范围，其他环境需复验。")
        line=text["scope"]+" · "+text['observation']
        if 'version' in text:
            line='['+phrase(text['version'],80)+'] '+line
        validated=all(known(k) for k in ("action","result","verification"))
        if kind=='optimization':
            measured=improvement(e.get('comparison'))
            if not measured:
                hold("缺少同口径基线、实测优化值与单位，或目标指标没有改善")
                continue
            line+=" "+measured
        elif 'comparison' in e:
            raise ValueError("comparison requires an optimization event")
        if kind in ('retry','manual') and not e.get('repeatable'):
            hold("尚未确认问题可重现或操作会重复")
            continue
        if kind in LESSONS:
            if not validated:
                hold('方法缺少实际动作、结果或验证')
                continue
            knowledge.append(item(row,kind,topic,line,"知识库 / "+LESSONS[kind],
                text['action']+" 验证结果："+text['result'],text['verification'],
                limit=limits,refs=refs,priority=3 if kind=='fix' else 2))
            if 'version' in text:
                knowledge[-1]['version']=text['version']
            if not e.get('repeatable'):
                continue
            kind='manual'
            channel='skill'
        if not known('step') or not validated:
            hold('缺少具体步骤、改进依据或回归方法')
            continue
        operation={'manual':'把已验证的重复操作提取为可复用步骤，保留原入口。',
                   'failure':'在执行前增加可验证的前置条件和明确失败提示。',
                   'retry':'优先消除可重现的重试原因，保留失败原因和停止条件。',
                   'correction':'把已确认的纠正条件加入可执行检查，并保留反例。'}[kind]
        skills.append(item(row,kind,topic,line+" 已观察结果："+text['result'],
            row['skill']+" / "+FRICTION[kind]+" / "+text["step"],
            operation+" 已验证做法："+text['action'],text['verification'],
            limit=limits,refs=refs,priority=3 if kind in ('failure','correction') else 2))
        if 'version' in text:
            skills[-1]['version']=text['version']
    return knowledge,skills,held


def collapse(items):
    unique={}
    for p in items:
        key=(p['id'],None if p['disposition']=='linked' else p['skill'])
        if key not in unique:
            unique[key]=p
        else:
            old=unique[key]
            if p['skill']!=old['skill']:
                old['producers']=sorted(set(old.get('producers',[old['skill']]))|{p['skill']})
            for k in ('tasks','evidence'):
                old[k]=sorted(set(old[k]+p[k]))
            if p['basis']!=old['basis']:
                old.setdefault('other_observations',[]).append(dict(task=p['tasks'][0],
                    basis=p['basis'],test=p['test'],limit=p['limit']))
    return sorted(unique.values(),key=lambda v:(-v['priority'],v['skill'],v['id']))


def derive(rows,mode,only):
    knowledge,skills,held,tasks=[],[],[],[]
    for row in rows:
        linked,stats=prior_knowledge(row)
        lessons,actions,pending=event_items(row,only)
        if row.get('replay') and not all(row['replay']['checks'].values()):
            pending.append(dict(task=row['task'],channel=only,reason='复验保护条件失败，保留原始证据并暂停推广'))
            lessons,actions=[],[]
        knowledge.extend(linked+lessons)
        if only!='knowledge':
            skills.extend(actions+report_signals(row))
        held+=pending
        if (only!='knowledge' and row.get("task_result",{}).get("observations")
                and not row.get('report') and not row['observations']):
            held.append(dict(task=row['task'],channel='skill',reason='有结构化观察，需回读已绑定的原报告或提供复验证据'))
        meta={k:row[k] for k in ('task','skill','status','source','revision','report_sha','review_sha','evidence_summary',
                                 'retries','corrections') if k in row}
        meta['observations']=len(row['observations'])
        meta["incomplete"]=stats["incomplete"]
        meta['events']=len(row['events'])
        tasks.append(meta)
        if only!='knowledge' and not actions and (row["status"]!='passed' or (row.get("retries") or 0)>=2 or row.get('corrections')):
            held.append(dict(task=row['task'],channel='skill',reason='存在执行异常信号，需要定位到具体步骤和可重复原因'))
    knowledge=collapse(knowledge) if only!='skill' else []
    skills=collapse(skills) if only!='knowledge' else []
    # Keep all supported candidates locally. Limit the actionable retro shortlist to three.
    for candidate in knowledge:
        candidate['category']={'fix':'fix','optimization':'optimization','method':'method',
                               'gap':'pending','conflict':'conflict'}[candidate['kind']]
        candidate['review_state']='conflict' if candidate['kind']=='conflict' else 'pending'
    return dict(schema='learn-proposals/0.7',mode='propose_only',scope=mode,only=only,
                tasks=tasks,knowledge=knowledge,skills=skills[:3],deferred=skills[3:],held=held,
                counts=dict(knowledge=len(knowledge),linked=sum(x['disposition']=='linked' for x in knowledge),
                            skills=min(3,len(skills)),deferred=max(0,len(skills)-3),held=len(held)))
