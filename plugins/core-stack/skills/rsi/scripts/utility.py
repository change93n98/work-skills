"""Budgeted review decisions. Only the producer defines impact, cost and verified resolution."""
import argparse
import itertools
import math
from collections import defaultdict
from statistics import fmean
from pathlib import Path

from policy import bucket, check_item, hashes, original, seal, verify
from rsi import fingerprint, read, require, text, validate, write

RULES = ('check', 'check+size', 'check+context', 'check+context+size')
PENALTIES = (0.05, 0.15, 0.30)
EPS = 1e-12
MAX_SETS = 100000


def positive(x):
    return type(x) in (float,int) and math.isfinite(x) and x > 0


def identity(data):
    return {k:data[k] for k in ('skill','objective','scope','budget','impact_unit','cost_unit',
                                 'impact_floor','cost_weight','measurement')}


def validate_items(rows, n):
    require(isinstance(rows,list), 'expected item list')
    ids=set()
    for row in rows:
        check_item(row)
        require(row['id'] not in ids, 'duplicate item')
        ids.add(row['id'])
        require(positive(row['impact']) and positive(row['estimated_cost']), 'positive impact and estimate required')
        require(not set(row).intersection(('resolved','actual_cost','outcomes','success','reward')),
                'outcomes must not appear in ranking inputs')
    top=original(rows)
    locked=sum(x.get('pinned',False) for x in rows)+int(bool(top) and not top[0].get('pinned'))
    require(locked<=n,'protected items exceed budget')
    return ids


def validate_history(data):
    require(data['schema']=='review-value-history/0.6','wrong schema')
    require(all(text(data[k]) for k in ('skill','scope','objective','impact_unit','cost_unit')),
            'missing task or units')
    require(type(data['budget']) is int and data['budget']>0, 'invalid budget')
    require(data['measurement'] in ('observed','replay','proxy'),'unknown measurement')
    require(positive(data['impact_floor']) and data['impact_floor']<=1 and positive(data['cost_weight']),
            'invalid coverage floor or cost weight')
    require(isinstance(data['batches'],list) and data['batches'],'no batches')
    groups=set()
    batches=set()
    for b in data['batches']:
        require(text(b['group']) and text(b['batch']) and b['batch'] not in batches,'missing group or duplicate batch')
        groups.add(b['group'])
        batches.add(b['batch'])
        ids=validate_items(b['items'],data['budget'])
        truth=b['outcomes']
        require(isinstance(truth,dict) and ids==truth.keys(),'need complete outcomes')
        for o in truth.values():
            require(type(o['resolved']) is bool and positive(o['actual_cost']),
                    'missing measured resolution or cost, including failed attempts')
    return groups,batches


def fit(batches, rule, penalty):
    # A group contributes at most one observation to a bucket. Shrink rare buckets.
    counts=defaultdict(lambda: defaultdict(list))
    for b in batches:
        for row in b['items']:
            for key in dict.fromkeys(('all',bucket('check',row),bucket(rule,row))):
                counts[key][b['group']].append(b['outcomes'][row['id']]['resolved'])
    rates={}
    for key,group in counts.items():
        rates[key]=(1+sum(fmean(v) for v in group.values()))/(2+len(group))
    return dict(rule=rule,penalty=penalty,rates=rates)


def probability(model,row):
    rates=model['rates']
    for key in (bucket(model['rule'],row),bucket('check',row),'all'):
        if key in rates:
            return rates[key]
    return .5


def select(rows, config, model):
    """Compare subsets, not isolated scores. The original queue is always feasible."""
    validate_items(rows,config['budget'])
    ranked=original(rows)
    fixed=[x for i,x in enumerate(ranked) if i==0 or x.get('pinned',False)]
    rest=[x for i,x in enumerate(ranked) if i and not x.get('pinned',False)]
    take=min(len(rest),config['budget']-len(fixed))
    original_ids=[r['id'] for r in fixed+rest[:take]]
    if not rows:
        return dict(before=[],recommended=[],order=[],estimates=[],feasible=1)
    table={r['id']:r for r in rows}
    impact=sum(table[k]['impact'] for k in original_ids)
    cost=sum(table[k]['estimated_cost'] for k in original_ids)
    require(positive(impact) and positive(cost),'invalid aggregate units')
    if not model:
        return dict(before=original_ids,recommended=original_ids,order=[x['id'] for x in fixed+rest],
                    estimates=[],feasible=1)
    require(math.comb(len(rest),take)<=MAX_SETS, 'too many combinations, split into independent batches')
    estimates=[]
    scores={}
    for row in ranked:
        rate=probability(model,row)
        expected=row['impact']*rate
        score=expected/impact-model['penalty']*row['estimated_cost']/cost
        require(math.isfinite(score),'unusable units')
        scores[row['id']]=score
        estimates.append(dict(id=row['id'],impact=row['impact'],success_estimate=rate,
                              estimated_cost=row['estimated_cost'],expected_impact=expected,score=score))
    best=None
    feasible=0
    for subset in itertools.combinations(rest,take):
        selected=fixed+list(subset)
        if sum(x['impact'] for x in selected)/impact+EPS<config['impact_floor']:
            continue
        if sum(x['estimated_cost'] for x in selected)/cost>1+EPS:
            continue
        feasible+=1
        score=sum(scores[x['id']] for x in selected)
        if best is None or score>best[0]+EPS:
            best=(score,subset)
    require(best is not None,'no feasible selection')
    chosen={r['id'] for r in best[1]}
    # Keep baseline order within the set. This is a selection, not a new task score.
    order=[x['id'] for x in fixed]+[x['id'] for x in rest if x['id'] in chosen]
    order.extend(x['id'] for x in rest if x['id'] not in chosen)
    return dict(before=original_ids,recommended=order[:len(original_ids)],order=order,
                estimates=estimates,feasible=feasible)


def realized(batch,ids):
    table={row['id']:row for row in batch['items']}
    labels=batch['outcomes']
    return dict(slots=len(ids),successes=sum(labels[i]['resolved'] for i in ids),
                impact=sum(table[i]['impact'] for i in ids),
                resolved_impact=sum(table[i]['impact'] for i in ids if labels[i]['resolved']),
                estimated_cost=sum(table[i]['estimated_cost'] for i in ids),
                actual_cost=sum(labels[i]['actual_cost'] for i in ids))


def measure(batches,config,model,incumbent=None):
    records=[]
    for b in batches:
        a=select(b['items'],config,incumbent)
        c=select(b['items'],config,model)
        ref=realized(b,c['before'])
        old=realized(b,a['recommended'])
        new=realized(b,c['recommended'])
        gain=0.
        if old['slots']:
            gain=((new['resolved_impact']-old['resolved_impact'])/ref['impact']
                  -config['cost_weight']*(new['actual_cost']-old['actual_cost'])/ref['estimated_cost'])
        require(math.isfinite(gain),'invalid utility')
        records.append(dict(batch=b['batch'],group=b['group'],available=len(b['items']),
            feasible=c['feasible'],before=a['recommended'],after=c['recommended'],base=old,chosen=new,gain=gain))
    return records


def summarize(rows):
    group_gains=defaultdict(list)
    lost=0
    for r in rows:
        a,b=r['base'],r['chosen']
        if (a['successes']>b['successes'] or a['resolved_impact']>b['resolved_impact']+EPS or r['gain'] < -EPS):
            lost+=1
        if r['feasible']>1:
            group_gains[r['group']].append(r['gain'])
    def totals(k):
        return {field:math.fsum(r[k][field] for r in rows) for field in
                ('slots','successes','impact','resolved_impact','estimated_cost','actual_cost')}
    means=[fmean(v) for v in group_gains.values()]
    return dict(batches=len(rows),competitive=len(means),changed=sum(r['before']!=r['after'] for r in rows),
                improved=sum(v>EPS for v in means),lost_batches=lost,
                gain=fmean(means) if means else 0.,base=totals('base'),chosen=totals('chosen'))


def safe(scores):
    return (scores['lost_batches']==0 and scores['chosen']['actual_cost']<=scores['base']['actual_cost']+EPS)


def learn(history,incumbent=None):
    groups,batches=validate_history(history)
    config=identity(history)
    g=set(hashes(groups))
    b=set(hashes(batches))
    prior=None
    if incumbent is not None:
        verify(incumbent,'review-value-evaluation/0.6')
        require(incumbent['identity']==config and incumbent['state']=='ready_for_review','wrong incumbent')
        require(not g.intersection(incumbent['used_groups']) and not b.intersection(incumbent['used_batches']),
                'incumbent data reused')
        prior=incumbent['model']
        g.update(incumbent['used_groups'])
        b.update(incumbent['used_batches'])
    scores={}
    models=[]
    for rule in RULES:
        for penalty in PENALTIES:
            name=f'{rule}:{penalty}'
            rows=[]
            for group in sorted(groups):
                train=[x for x in history['batches'] if x['group']!=group]
                fold=[x for x in history['batches'] if x['group']==group]
                rows.extend(measure(fold,config,fit(train,rule,penalty),prior))
            s=summarize(rows)
            scores[name]=s
            models.append((safe(s),s['gain'],-penalty,name,rule))
    eligible,gain,neg,name,rule=max(models,key=lambda m:m[:3])
    return seal(dict(schema='review-value-plan/0.6',identity=config,dev_digest=fingerprint(history),
              groups=sorted(g),batches=sorted(b),incumbent=prior,selected=name,
              parent=incumbent['pin'] if incumbent else None,development_pass=eligible and gain>EPS,
              scores=scores,model=fit(history['batches'],rule,-neg)))


def evaluate(plan,data):
    verify(plan,'review-value-plan/0.6')
    groups,batches=validate_history(data)
    require(identity(data)==plan['identity'],'skill, cost, budget or scope mismatch')
    require(not set(plan['groups']).intersection(hashes(groups)) and
            not set(plan['batches']).intersection(hashes(batches)),'split leakage')
    rows=measure(data['batches'],plan['identity'],plan['model'],plan['incumbent'])
    s=summarize(rows)
    reasons=[]
    if not plan['development_pass']:reasons.append('no_safe_development_gain')
    if not safe(s):reasons.append('regression')
    if s['gain']<=EPS or s['competitive']<5 or s['improved']<2:reasons.append('insufficient_replication')
    if data['measurement']!='observed':reasons.append('diagnostic_only')
    state=('ready_for_review' if not reasons else 'rejected' if not safe(s) else
           'no_change' if not plan['development_pass'] else 'needs_evidence')
    return seal(dict(schema='review-value-evaluation/0.6',identity=identity(data),plan_pin=plan['pin'],
                model=plan['model'],incumbent=plan['incumbent'],holdout_digest=fingerprint(data),
                used_groups=sorted(set(plan['groups'])|set(hashes(groups))),
                used_batches=sorted(set(plan['batches'])|set(hashes(batches))),
                metrics=s,results=rows,state=state,reasons=reasons))


def prioritize(data,evaluation,objective,scope):
    validate(data)
    verify(evaluation,'review-value-evaluation/0.6')
    cfg=evaluation['identity']
    require(evaluation['state']=='ready_for_review' and cfg['measurement']=='observed',
            'not eligible for use')
    require((data['skill'],objective,scope,data.get('impact_unit'),data.get('cost_unit'))==
            tuple(cfg[k] for k in ('skill','objective','scope','impact_unit','cost_unit')),
            'policy context or units do not match')
    for key in ('objective','scope','budget','impact_floor','cost_weight','measurement'):
        if key in data:
            require(data[key]==cfg[key] and not isinstance(data[key],bool), f'conflicting {key}')
    result=select(data['findings'],cfg,evaluation['model'])
    result['impact_baseline']=result['before']
    result['before']=select(data['findings'],cfg,evaluation['incumbent'])['recommended']
    result.update(policy=evaluation['pin'],identity=cfg,source_digest=fingerprint(data))
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='operation',required=True)
    learn_cmd=commands.add_parser('learn')
    learn_cmd.add_argument('--incumbent',type=Path)
    ev=commands.add_parser('evaluate')
    ev.add_argument('--plan',type=Path,required=True)
    ev.add_argument('--pin',required=True)
    rank=commands.add_parser('rank')
    rank.add_argument('--policy',type=Path,required=True)
    rank.add_argument('--objective',required=True)
    rank.add_argument('--scope',required=True)
    for cmd in (learn_cmd,ev,rank):
        cmd.add_argument('input',type=Path)
        cmd.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    try:
        data=read(args.input)
        if args.operation=='learn':
            result=learn(data,read(args.incumbent) if args.incumbent else None)
            print(result['selected'],result['development_pass'],result['pin'])
        elif args.operation=='evaluate':
            plan=read(args.plan)
            require(args.pin==plan['pin'],'unexpected plan digest')
            result=evaluate(plan,data)
            print(result['state'],result['reasons'])
        else:
            result=prioritize(data,read(args.policy),args.objective,args.scope)
            print(result['recommended'])
        write(args.out,result)
    except (ValueError,TypeError,AttributeError,KeyError,OSError,IndexError,OverflowError) as exc:
        parser.error(str(exc))


if __name__=='__main__':
    main()
