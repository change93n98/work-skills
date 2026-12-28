#!/usr/bin/env python3
"""Non-recursive Codex skill-use adapter. Only records skills in the requested repository."""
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


def start(repo, state, paths):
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
            w.begin(db, catalog, name, CHECK, task=ident, group=ident)
            selected[name] = ident
        return selected
    finally:
        db.close()


def end(repo, state, ids, outcome, retries=None, corrections=None):
    db = w.connect(state, repo)
    try:
        receipts = [w.fetch(db, i) for i in dict.fromkeys(ids)]
        for event in receipts:
            r = event['receipt']
            w.require(r['check']==CHECK and r['task'].startswith('auto-'), 'not an automatic receipt')
            if event['completion']:
                old = event['completion']
                w.require((old['status'],old['retries'],old['corrections'])==(outcome,retries,corrections),
                          'different outcome already recorded')
        result=[]
        for event in receipts:
            r=event['receipt']
            task=r['task']
            if not event['completion']:
                delta=datetime.now(timezone.utc)-datetime.fromisoformat(r['started'])
                w.complete(db, task, outcome, elapsed_ms=max(0,int(delta.total_seconds()*1000)),
                           retries=retries, corrections=corrections)
            saved=w.fetch(db, task)
            skill=r['skill']
            item=dict(skill=skill, task=task, status=outcome)
            if w.signals(skill,[saved])['findings']:
                dest=state/'auto-review'/skill/task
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
    finish=cmds.add_parser('finish')
    finish.add_argument('outcome',choices=['passed','failed','blocked'])
    finish.add_argument('ids',nargs='+')
    finish.add_argument('--retries',type=int)
    finish.add_argument('--corrections',type=int)
    a=p.parse_args()
    try:
        repo=a.repo.resolve()
        state=a.state.expanduser().resolve()
        if a.action=='start':
            result=start(repo,state,a.paths)
            if result and (state/'learn/impact.sqlite3').is_file():
                try:
                    sys.path.insert(0,str(ROOT/'plugins/core-stack/skills/learn/scripts'))
                    import learn_impact
                    for name in result:
                        current=learn_impact.receipt(state,result[name])
                        hints=learn_impact.brief(state,name,current['revision'])
                        if hints['knowledge'] or hints['checks']:
                            # No content, paths, or links in the automatic receipt.
                            print('Learn feedback available (learn impact brief --skill '+name+' --task '+result[name]+')',
                                  file=sys.stderr)
                except Exception as exc:
                    print('Learn briefing skipped: '+type(exc).__name__,file=sys.stderr)
        else:
            result=end(repo,state,a.ids,a.outcome,a.retries,a.corrections)
        print(json.dumps(result,ensure_ascii=False))
    except (ValueError,KeyError,TypeError,sqlite3.Error,OSError) as exc:
        p.error(str(exc))


if __name__=='__main__':
    main()
