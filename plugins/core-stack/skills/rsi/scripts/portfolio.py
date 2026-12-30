"""Audit regression evidence per discovered skill. Never execute a supplied file."""
from collections import defaultdict
import argparse
import json
from pathlib import Path
import re
import sqlite3
import sys

HERE=Path(__file__).resolve()
sys.path.insert(0,str(HERE.parent))
sys.path.insert(0,str(HERE.parents[2]/'learn/scripts'))
import workflow
import learn_archive
import learn_impact
from learn_input import label, require


def collect(catalog,bundles,impact=None):
    """Deduplicate by producer, input and evidence mode. A negative check wins."""
    checks=defaultdict(lambda:defaultdict(dict))
    seen={}
    attempts=defaultdict(set)
    for data in bundles:
        for task in data['tasks']:
            skill=label(task['skill'],True)
            key=label(task['task'])
            if skill not in catalog:
                continue
            attempts[skill].add(key)
            check=task.get('replay')
            if not check:
                continue
            require(check['task']==key and check['skill']==skill and check['schema']=='learn-checks/1'
                    and check['mode'] in ('replay','fixture'),'invalid check or producer')
            digests=[check[k] for k in ('sample_sha256','artifact_sha256','proof_sha256')]
            require(len(set(digests))==3 and all(re.fullmatch('[0-9a-f]{64}',x) for x in digests),
                    'invalid evidence binding')
            require(isinstance(check['checks'],dict) and check['checks']
                    and all(label(k) and type(v) is bool for k,v in check['checks'].items()),
                    'missing checks')
            identity=(skill,key)
            require(seen.setdefault(identity,check)==check,'conflicting task evidence')
            scores=checks[skill][check['mode']]
            sample=check['sample_sha256']
            scores[sample]=scores.get(sample,True) and all(check['checks'].values())
    observed=defaultdict(list)
    for entry in (impact or {}).get('changes',[]):
        if entry['kind']=='observed' and entry['skill'] in catalog:
            observed[entry['skill']].append({key:entry[key] for key in
                                           ('version','metric','distinct_inputs','counts')})
    rows={}
    for name in sorted(catalog):
        entries=checks[name]
        good=sum(entries['replay'].values())
        failed=sum(not ok for scores in entries.values() for ok in scores.values())
        signals=observed[name]
        regression=any(any(item['counts'].get(k) for k in ('worse','mixed','guard_failed'))
                       for item in signals)
        rows[name]=dict(selected_tasks=len(attempts[name]),replay_inputs=len(entries['replay']),
                        replay_passed=good,fixture_inputs=len(entries['fixture']),blocked_inputs=failed,
                        observed_effects=signals,
                        gate='review' if failed or regression else 'replayed' if good
                             else 'fixture_only' if entries['fixture'] else 'unmeasured')
    return dict(schema='rsi-portfolio/1',skills=rows,covered=sum(r['gate']=='replayed' for r in rows.values()),
                registered=len(rows),distinct_inputs=len({s for cols in checks.values() for s in cols['replay']}))


def gate(result,required,minimum):
    require(type(minimum) is int and minimum>=0,'invalid minimum')
    missing=sorted(k for k in set(required) if result['skills'].get(k,{}).get('gate')!='replayed')
    blocked=sorted(k for k,v in result['skills'].items() if v['gate']=='review')
    ok=not missing and not blocked and min(result['covered'],result['distinct_inputs'])>=minimum
    return dict(result,required_missing=missing,review=blocked,minimum=minimum,passed=ok)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repo',type=Path,default=HERE.parents[5])
    p.add_argument('--bundle',type=Path,action='append',required=True)
    p.add_argument('--require',action='append',default=[],metavar='SKILL')
    p.add_argument('--min-skills',type=int,default=1)
    p.add_argument('--impact-state',type=Path,help='explicit ledger for separate, later observed measurements')
    args=p.parse_args()
    try:
        catalog=workflow.discover(args.repo.resolve())
        history=learn_impact.report(args.impact_state) if args.impact_state else None
        report=collect(catalog,[learn_archive.checked_bundle(x) for x in args.bundle],history)
        result=gate(report,[label(k,True) for k in args.require],args.min_skills)
    except (ValueError,TypeError,KeyError,AttributeError,sqlite3.Error,OSError):
        p.error('verify the selected bundles, skills and evidence')
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if result['passed'] else 1


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main())
