#!/usr/bin/env python3
"""Shared work-skills adapter. Only records skills from the selected source or installed release."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import json
import sqlite3
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'plugins/core-stack/skills/rsi/scripts'))
import workflow as w

CHECK = 'codex-skill-use'


def start(repo, state, paths, client="codex"):
    check=client+'-skill-use'
    w.require(check in w.AUTO_CHECKS,"invalid client")
    if (ROOT/'.work-skills.json').is_file() and all(Path(p).resolve().is_relative_to(ROOT) for p in paths):
        repo=ROOT
    catalog = w.discover(repo)
    entries = {(v['path']/'SKILL.md').resolve(): name for name, v in catalog.items()}
    selected = {}
    for raw in paths:
        src = Path(raw).expanduser().resolve()
        if src.is_file() and src in entries and src.is_relative_to(repo):
            selected[entries[src]] = None
    if not selected:
        return {}
    db = w.connect(state, repo)
    try:
        for name in selected:
            ident = 'auto-' + uuid.uuid4().hex[:20]
            w.begin(db, catalog, name, check, task=ident, group=ident)
            selected[name] = ident
        return selected
    finally:
        db.close()


def end(repo, state, ids, outcome, retries=None, corrections=None, *, sample=None, artifact=None,
        findings=None, issues=(), mode="live", used=(), effect=None):
    attached=bool(sample or artifact or findings or issues or used or effect)
    w.require(not attached or len(set(ids))==1, "bind evidence to one task at a time")
    w.require(not (used or effect) or (sample and artifact),"verified usage needs a sample and an artifact")
    db = w.connect(state, repo)
    try:
        receipts = [w.fetch(db, i) for i in dict.fromkeys(ids)]
        for event in receipts:
            r = event['receipt']
            w.require(r['check'] in w.AUTO_CHECKS and r['task'].startswith('auto-'), 'not an automatic receipt')
            if event['completion']:
                old = event['completion']
                w.require((old['status'],old['retries'],old['corrections'])==(outcome,retries,corrections),
                          'different outcome already recorded')
        result=[]
        for event in receipts:
            r=event['receipt']
            task=r['task']
            staged=w.task_result.collected(state,r) if not event['completion'] or attached else []
            if not event['completion']:
                delta=datetime.now(timezone.utc)-datetime.fromisoformat(r['started'])
                w.complete(db, task, outcome, elapsed_ms=max(0,int(delta.total_seconds()*1000)),
                           retries=retries, corrections=corrections,proof=artifact,sample=sample,
                           findings=findings,issues=issues,mode=mode,staged=staged)
            elif attached or mode!='live':
                old=w.task_result.view(event)
                check=w.task_result.make(r,outcome,sample=sample,artifact=artifact,findings=findings,
                                         issues=issues,mode=mode,staged=staged)
                w.require(old==check, "conflicting evidence on completed task")
            saved=w.fetch(db, task)
            skill=r['skill']
            item=dict(skill=skill, task=task, status=outcome, result=w.task_result.view(saved))
            item['activity']={k:saved['completion'].get(k) for k in ('elapsed_ms','retries','corrections')}
            if w.signals(skill,[saved])['findings']:
                dest=state/'auto-review'/skill/task
                # A later decision can close one of several findings. Never overwrite the original packet.
                if any(k.startswith("resolved-") for k in saved):
                    dest=dest/("remaining-"+w.fingerprint(w.signals(skill,[saved]))[:16])
                item['review']=w.queue(skill,[saved],dest)
            result.append(item)
        if (ROOT/'scripts'/'knowledge.py').is_file():
            try:
                import knowledge
                batch=knowledge.on_finish(state/'knowledge',[item['task'] for item in result],outcome)
                for item in result:
                    item['knowledge']=batch[item['task']]
            except Exception as exc:
                for item in result:item['knowledge']={'pending':True,'error':type(exc).__name__}
        sys.path.insert(0,str(ROOT/'plugins/core-stack/skills/learn/scripts'))
        # Keep ordinary receipts cheap. The event is already validated above.
        for item in result:
            item['activity'].update(mode=item['result']['mode'],active_releases=0)
        if (state/'learn/feedback.sqlite3').is_file():
            try:
                import learn_impact
                edges=learn_impact.current_edges(state)
                for item,event in zip(result,receipts):
                    r=event['receipt']
                    item['activity']['active_releases']=learn_impact.active_count(
                        edges,r['skill'],r['revision'],datetime.fromisoformat(r['started']).timestamp())
            except (ValueError,KeyError,TypeError,OSError,sqlite3.Error,ImportError):
                for item in result:
                    item['activity'].update(active_releases=None,attribution='unavailable')
        if used or effect:
            import learn_effects
            result[0]['effect']=learn_effects.attach(state,result[0]['task'],used=used,effect=effect,
                                                     sample=sample,artifact=artifact)
        return result
    finally:
        db.close()


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    sys.path.insert(0,str(ROOT/'scripts'))
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repo',type=Path,default=ROOT)
    p.add_argument('--state',type=Path,default=Path.home()/'.codex/rsi-state')
    cmds=p.add_subparsers(dest='action',required=True)
    begin=cmds.add_parser('start',help='Supply actual SKILL.md paths, including installed links')
    begin.add_argument('paths',nargs='+')
    begin.add_argument('--client',choices=('codex','agy','agent'),default='codex')
    finish=cmds.add_parser('finish')
    finish.add_argument('outcome',choices=['passed','failed','blocked'])
    finish.add_argument('ids',nargs='+')
    finish.add_argument('--retries',type=int)
    finish.add_argument('--corrections',type=int)
    finish.add_argument('--sample',type=Path)
    finish.add_argument('--artifact',type=Path)
    finish.add_argument('--findings',type=Path)
    finish.add_argument('--issue',action='append',default=[])
    finish.add_argument('--mode',choices=('live','replay','fixture'),default='live')
    finish.add_argument('--used',action='append',default=[],metavar='ITEM',
                        help='previously verified, actually applied knowledge item ID')
    finish.add_argument('--effect',type=Path,help='explicit skill-effect/1 stage measurements')
    a=p.parse_args()
    try:
        repo=a.repo.resolve()
        state=a.state.expanduser().resolve()
        if a.action=='start':
            result=start(repo,state,a.paths,a.client)
            if result and (state/'learn/impact.sqlite3').is_file():
                try:
                    sys.path.insert(0,str(ROOT/'plugins/core-stack/skills/learn/scripts'))
                    import learn_impact
                    for name in result:
                        current=learn_impact.receipt(state,result[name])
                        hints=learn_impact.brief(state,name,current['revision'],current.get('build'))
                        if hints['knowledge'] or hints['checks'] or hints.get('references'):
                            # No content, paths, or links in the automatic receipt.
                            print('Learn feedback available (learn impact brief --skill '+name+' --task '+result[name]+')',
                                  file=sys.stderr)
                except Exception as exc:
                    print('Learn briefing skipped: '+type(exc).__name__,file=sys.stderr)
        else:
            result=end(repo,state,a.ids,a.outcome,a.retries,a.corrections,sample=a.sample,artifact=a.artifact,
                       findings=a.findings,issues=a.issue,mode=a.mode,used=a.used,effect=a.effect)
        print(json.dumps(result,ensure_ascii=False))
    except (ValueError,KeyError,TypeError,AttributeError,sqlite3.Error,OSError) as exc:
        p.error(str(exc))


if __name__=='__main__':
    main()
