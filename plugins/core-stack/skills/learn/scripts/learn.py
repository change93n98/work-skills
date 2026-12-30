"""Learn 0.9. Local proposals for a session or one exact task."""
from pathlib import Path
import argparse
import json
import re
import sqlite3
import sys
import tempfile
from collections import defaultdict

sys.path.insert(0,str(Path(__file__).resolve().parent))
from learn_input import rsi, require, select, SKILLS
from derive import derive
import learn_checks
import learn_curation


def encode(data):
    return json.dumps(data,ensure_ascii=False,allow_nan=False,sort_keys=True,indent=2).encode('utf8')


def escape(text):
    return re.sub(r'([\\\x60*_{}\[\]()<>!|])',r'\\\1',text)


def render(result):
    counts=result['counts']
    title="指定任务" if result['scope']=='task' else "整次会话"
    lines=[f"# Learn V0.9 · {title}", "",
           f"共 {len(result['tasks'])} 个任务，知识记录 {counts['knowledge']} 条（关联既有记录 {counts['linked']} 条），新增技能建议 {counts['skills']} 条。本次复盘只生成本机报告。",""]
    for t in result['tasks']:
        state={'passed':'完成','blocked':'受阻','failed':'失败'}[t['status']]
        lines.append(f"- {t['task']} · {t['skill']} · {state} · 知识观察 {t['observations']} 条")
        if t.get('evidence_summary'):
            s=t['evidence_summary']
            lines.append(f"  - 证据类型 {s['coverage']} · 来源 {s['mode']} · 待核观察 {s['observations']} 条")
    if counts.get('archived') or counts.get('adopted'):
        lines+=['',f"按原编号直接匹配的归档 {counts.get('archived',0)} 条，已采纳技能建议 {counts.get('adopted',0)} 项。合并记录和旧页补充另按内容与修订核对。"]
    lines+=learn_curation.render(result,escape)
    for group,name,prefix in [('knowledge','知识库更新','K'),('skills','技能改进','S'),('deferred','其余候选','D')]:
        if group=='deferred' and not result[group]:
            continue
        if (group=='knowledge' and result['only']=='skill') or (group!='knowledge' and result['only']=='knowledge'):
            continue
        lines+=['',f'## {name}','']
        if not result[group]:
            lines.append('NO_CHANGE · 当前没有新的改动建议。')
        for i,p in enumerate(result[group],1):
            kind="已有待审项" if p['disposition']=='linked' else "新草案"
            if group=='knowledge':
                if p.get('curation'):
                    kind=learn_curation.LABELS[p['curation']['action']]
                if p.get('controlled_only'):
                    kind='受控样例 · 仍需独立验证'
                if p.get('archive'):
                    state=p['archive']['status']
                    kind='已归档 · '+{'verified':'已验证','pending':'待验证','conflict':'待核实冲突',
                                      'resolved':'已消解','retired':'已失效'}.get(state,'需复查')
                label={'fix':'故障修复','optimization':'优化实践','method':'实践方法','pending':'待验证','conflict':'知识冲突'}
                if not p.get('archive') or p['category'] not in ('pending','conflict'):
                    kind+=' · '+label[p['category']]
            lines += [f"### {prefix}{i} · {escape(p['title'])}", "",
                      f"{kind} · {', '.join(p.get('producers',[p['skill']]))} · {p['id']}",""]
            if p.get('archive'):
                archive=p['archive']
                import kb_catalog
                if kb_catalog.valid_url(archive['url']):
                    stamp=f" · 整库备份第 {archive['backup_seq']} 版" if archive.get('backup_seq') else ""
                    lines.append(f"- [已归档原文]({archive['url']}) · 修订 {archive['revision']}"+stamp)
            for field,caption in (('basis','依据'),('target','位置'),('action','建议'),('test','验证'),('limit','边界')):
                lines.append(f"- **{caption}**　{escape(p[field])}")
            lines+=["- **追溯**　"+' · '.join(escape(e) for e in p['evidence']),""]
            if p.get('relations') and p.get('curation',{}).get('action')!='reuse':
                import learn_map
                lines+=learn_map.render(p['relations'],escape)+['']
            for member in p.get('members',[]):
                lines.append('- 合并来源　'+escape(member['title'])+' · '+member['id'])
            for observation in p.get('other_observations',[]):
                lines.append(f"- {observation['task']}　{escape(observation['basis'])}　{escape(observation['limit'])}")
    if result.get('adopted'):
        lines+=['','## 已记录采纳的建议','']
        for item in result['adopted']:
            versions=sorted({r['version'] for r in item['feedback'].values()})
            lines.append(f"- {escape(item['title'])} · {item['skill']} · {', '.join(versions)}")
    if result.get('impact'):
        impact=result['impact']
        lines+=['','## 跨任务验证','']
        def outcome_label(data):
            names=dict(helpful="有帮助",applied="已采用待验证",neutral="没有改善",harmful="有负面影响",
                       better="改善",worse="退化",mixed="结论不一致",unchanged="未超出阈值",
                       inconclusive="证据不足",guard_failed="保护条件失败")
            return "、".join(f"{names.get(k,k)} {n} 份" for k,n in sorted(data.items()))
        modes=dict(observed="后续实战",replay="历史重放",synthetic="模拟测试")
        for entry in impact['knowledge']:
            lines.append(f"- 知识 {entry['item']} · 修订 {entry['revision']} · 匹配 {entry['matched_tasks']} 个任务，明确采用 {entry['applied_tasks']} 个任务")
            for outcome in entry['outcomes']:
                lines.append(f"  - {modes[outcome['kind']]} · 去重输入 {outcome['distinct_inputs']} 份 · {outcome_label(outcome['counts'])}")
        for entry in impact['changes']:
            lines.append(f"- {entry['skill']} · {entry['version']} · {entry['metric']} · {modes[entry['kind']]} · 去重输入 {entry['distinct_inputs']} 份 · {outcome_label(entry['counts'])}")
        if (any(r['kind']=='replay' for r in impact['changes']) or
                any(o['kind']=='replay' for k in impact['knowledge'] for o in k['outcomes'])):
            lines.append('历史重放可验证流程行为，实际任务的效果仍需独立观察。')
        if impact['adoptions'] and not impact['changes']:
            lines.append('已关联版本使用记录，尚无匹配的对照测量，不能根据执行成功推断改进有效。')
    if result.get('effects'):
        import learn_effects
        lines+=learn_effects.render(result['effects'])
    lines+=learn_checks.render(result)
    if result['held']:
        lines+=["","## 证据不足",""]
        lines.extend(f"- {p['task']} · {escape(p.get('topic','执行信号'))} · {p['reason']}" for p in result['held'])
    lines+=["","确认适用版本与反例后再决定是否采纳。生成报告不修改技能、知识库或历史账本。",""]
    return "\n".join(lines).encode('utf8')


def review_files(result,temp,dest):
    """Separate per-producer RSI packets. Decisions remain blank for independent review."""
    groups=defaultdict(list)
    for p in result['skills']:
        groups[p['skill']].append(p)
    files={}
    for skill,rows in groups.items():
        prefix="rsi/"+skill+"/"
        report=dict(schema='skill-findings/0.1',skill=skill,complete=True,stats=dict(issues=len(rows)),findings=[])
        queries={}
        lines=[]
        for p in rows:
            uid=p['id']
            queries[uid]=[uid]
            lines.append(uid+' · '+p['basis']+' · '+' · '.join(p['evidence']))
            report['findings'].append(dict(id=uid,subject=p['title'],check=p['kind'],
                scope=dict(tasks=p['tasks']),priority=p['priority'],
                evidence=[dict(observation=p["basis"],references=p['evidence'])]))
        source=temp/prefix/'evidence.txt'
        source.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        source.write_bytes(('\n'.join(lines)+'\n').encode('utf8'))
        packet=rsi.prepare(report,queries,sources=[source])
        published=str(dest/prefix/'evidence.txt')
        packet['documents']={published:packet['documents'][str(source.resolve())]}
        for case in packet['cases'].values():
            for matches in case['matches'].values():
                for ref in matches:
                    ref['path']=published
        files[prefix+'evidence.txt']=source.read_bytes()
        files[prefix+'findings.json']=encode(report)
        files[prefix+'packet.json']=encode(packet)
        files[prefix+'template.json']=encode(dict(packet=rsi.fingerprint(packet),proposals=[],
            decisions={k:dict(status='',basis='',limit='',next='',references=[]) for k in queries}))
    return files


def save(result,state,directory):
    digest=rsi.fingerprint(result)
    root=(directory or state/'learn'/digest[:24]).expanduser()
    require(not root.is_symlink(),"output may not be a link")
    dest=root.resolve()
    boundary=SKILLS.parents[2] if SKILLS.parent.parent.name=="plugins" else SKILLS
    require(not dest.is_relative_to(boundary),"keep proposals outside the skill repository")
    dest.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        staging=Path(tmp)/"output"
        staging.mkdir(mode=0o700)
        files={"proposals.json":encode(result),"proposals.md":render(result)}
        for skill,plan in result.get('regressions',{}).items():
            files['regressions/'+skill+'.json']=encode(plan)
        files.update(review_files(result,staging,dest))
        files['manifest.json']=encode(dict(schema="learn-bundle/0.1",fingerprint=digest,
                                            files={name:rsi.digest(data) for name,data in files.items()}))
        if dest.exists():
            require(all((dest/name).is_file() and (dest/name).resolve().is_relative_to(dest)
                        and (dest/name).read_bytes()==data for name,data in files.items()),
                    "existing output differs; select a new directory")
            return dest,True
        for name,data in files.items():
            (staging/name).parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            (staging/name).write_bytes(data)
        staging.rename(dest)
    return dest,False


def main(argv=None):
    argv=sys.argv[1:] if argv is None else argv
    import learn_feedback
    if argv and argv[0]=='ablate':
        import ablation
        return ablation.main(argv[1:])
    if argv and argv[0]=='effects':
        import learn_effects
        return learn_effects.main(argv[1:])
    if argv and argv[0]=='impact':
        import learn_impact
        return learn_impact.main(argv[1:])
    if argv and argv[0]=='links':
        import learn_links, kb_search
        try:
            return learn_links.main(argv[1:])
        except kb_search.SearchError as exc:
            sys.exit('Link provider unavailable: '+str(exc))
    if argv and argv[0]=='backup':
        import kb_space,kb_search
        try:
            print(json.dumps(kb_space.main(argv[1:]),ensure_ascii=False))
        except kb_search.SearchError as exc:
            sys.exit("Space provider unavailable: "+str(exc))
        return 0
    if argv and argv[0]=='feedback':
        return learn_feedback.main(argv[1:])
    if argv and argv[0]=='archive':
        import learn_archive, kb_search
        try:
            return learn_archive.main(argv[1:])
        except kb_search.SearchError as exc:
            sys.exit("Archive provider unavailable: "+str(exc))
    parser=argparse.ArgumentParser(description=__doc__,epilog="Other subcommands: ablate, effects, links, impact, archive, backup, feedback.")
    parser.add_argument("mode",choices=("session","task"),nargs="?",default="session")
    parser.add_argument("id",nargs="?")
    parser.add_argument("--input",metavar="JSON",help="learn-session/0.1 file or - for stdin")
    parser.add_argument("--receipts",metavar="JSON",help="authorized batch of completion receipts")
    parser.add_argument("--include",action="append",default=[],metavar="ID",help="session task ID, repeatable")
    parser.add_argument("--findings",action="append",default=[],metavar="ID=FILE")
    parser.add_argument("--review",action="append",default=[],metavar="ID=FILE")
    for name in ('sample','artifact','checks'):
        parser.add_argument('--'+name,action='append',default=[],metavar='ID=FILE')
    parser.add_argument("--only",choices=("knowledge","skill","both"),default="both")
    parser.add_argument("--state",type=Path,default=Path.home()/'.codex/rsi-state')
    parser.add_argument("--out",type=Path,help="new private directory or previous identical result")
    group=parser.add_mutually_exclusive_group()
    group.add_argument("--map",type=Path,help="private subject and reference vocabulary")
    group.add_argument("--no-map",action="store_true",help="skip local topic suggestions")
    policy=parser.add_mutually_exclusive_group()
    policy.add_argument('--policy',type=Path,help='reviewed local concepts and merge rules')
    policy.add_argument('--no-policy',action='store_true',help='skip automatic grouping')
    parser.add_argument('--case-index',type=Path,help='explicit case metadata for an isolated replay')
    args=parser.parse_args(argv)
    rows=select(args)
    learn_checks.bind(rows,args)
    result=learn_feedback.annotate(derive(rows,args.mode,args.only),args.state)
    import learn_impact
    linked=[t['task'] for t in rows if t['source']=='ledger']
    if linked:
        import learn_effects
        effects=learn_effects.overview(args.state,tasks=linked,only=args.only)
        if any(v for k,v in effects.items() if k!='schema'):
            result['effects']=effects
        history=learn_impact.report(args.state,tasks=linked)
        if args.only=='knowledge':
            history.update(changes=[],adoptions=[])
        if args.only=='skill':
            history['knowledge']=[]
        if any(history[k] for k in ('knowledge','changes','adoptions')):
            result['impact']=history
    learn_impact.recheck(result)
    learn_checks.mark_sources(result,rows)
    if args.only!='skill' and not args.no_map:
        import learn_map
        if args.map or (args.state.resolve()==(Path.home()/'.codex/rsi-state').resolve()
                        and learn_map.DEFAULT.is_file()):
            learn_map.attach(result,learn_map.load(args.map or learn_map.DEFAULT))
    default_state=args.state.resolve()==(Path.home()/'.codex/rsi-state').resolve()
    use_policy=not args.no_policy and (args.policy or (default_state and not args.no_map
                and not args.map and learn_curation.DEFAULT.is_file()))
    require(not args.case_index or use_policy,'select a policy for case metadata')
    if use_policy:
        cfg=learn_curation.policy(args.policy or learn_curation.DEFAULT)
        index=None
        if args.case_index:
            from learn_input import read_data
            index=read_data(args.case_index)[0]
        elif default_state and result['knowledge']:
            import learn_archive, kb_search
            try:
                src,_,routing=learn_archive.config(learn_archive.DEFAULT,kb_search.CONFIG)
                index=learn_curation.case_index(src,routing)
            except (OSError,ValueError,KeyError,TypeError,AttributeError,ImportError,sqlite3.Error):
                result['catalog_status']='unavailable'
        learn_curation.consolidate(result,cfg,index,learn_curation.receipts(args.state,cfg['space_id']))
    checks=learn_checks.attach(result,rows,prepared=True)
    if checks:
        result['regressions']=checks
    folder,reused=save(result,args.state,args.out)
    print(json.dumps(dict(scope=args.mode,mode=result["mode"],tasks=len(result['tasks']),
            counts=result["counts"],reused=reused,report=str(folder/'proposals.md')),ensure_ascii=False))
    return 0


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    try:
        sys.exit(main())
    except (OSError,KeyError,TypeError,ValueError,AttributeError,IndexError,OverflowError,RecursionError,sqlite3.Error) as exc:
        # Do not echo untrusted payloads, file paths or credential-like values on failure.
        msg=str(exc) if type(exc) is ValueError and re.fullmatch(r"[A-Za-z0-9_ .;,=/-]{1,125}",str(exc)) else type(exc).__name__
        sys.exit("Learn rejected input: "+msg)
