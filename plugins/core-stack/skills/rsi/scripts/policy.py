"""Learn and test bounded review ordering, independently of the reviewed skill."""
import argparse
from collections import defaultdict
from math import isfinite
from pathlib import Path

from rsi import fingerprint, finish, read, require, text, validate, write

# Route only. Never discard evidence or change the evaluator, the review budget or labels.
RULES = ('baseline','check','check+context','check+size','check+context+size','diversity')
DEFAULT = {'rule':'baseline','rates':{}}


def capture(pairs,scope,budget):
    """Make complete V0.2 reviews reusable without copying their private evidence."""
    batches=[]
    skill=None
    for group,packet,review in pairs:
        require(review['schema']=='skill-decisions/0.2' and finish(packet,review)==review,
                'unverified review or wrong packet')
        require(skill is None or skill==review['skill'],'do not mix skills')
        skill=review['skill']
        items=[]
        for uid,case in packet['cases'].items():
            row=case['finding']
            require(row['id']==uid,'finding identity changed')
            items.append({k:row[k] for k in ('id','priority','check','context','size','pinned') if k in row})
        batches.append(dict(group=group,batch=packet['batch'],items=items,
                    outcomes={uid:dec['status']=='supported' for uid,dec in review['decisions'].items()}))
    history=dict(schema='review-history/0.5',skill=skill,objective='review-supported-v1',
                 scope=scope,budget=budget,batches=batches)
    check_history(history)
    return history


def check_item(row):
    require(all(text(row[k]) for k in ('id','check')), 'item needs ID and check')
    x = row['priority']
    require(type(x) in (int,float) and isfinite(x) and x>=0, 'invalid priority')
    require(type(row.get('pinned',False)) is bool, 'pinned must be boolean')
    require(text(row.get('context','-')), 'context must be a pre-review category')
    require(type(row.get('size',1)) is int and row.get('size',1)>0, 'size must be positive')
    require('label' not in row and 'outcome' not in row,'keep labels outside ranking inputs')


def check_history(data):
    require(data['schema']=='review-history/0.5', 'invalid history schema')
    require(all(text(data[k]) for k in ('skill','objective','scope')), 'missing history identity')
    require(type(data['budget']) is int and data['budget']>=1, 'invalid review budget')
    require(isinstance(data['batches'],list) and data['batches'], 'empty history')
    batches,groups = set(),set()
    for b in data['batches']:
        require(text(b['group']) and text(b['batch']) and b['batch'] not in batches,
                'duplicate batch or missing independent group')
        batches.add(b['batch'])
        groups.add(b['group'])
        require(isinstance(b['items'],list) and isinstance(b['outcomes'],dict), 'invalid records')
        for row in b['items']:
            check_item(row)
        ids={r['id'] for r in b['items']}
        require(len(ids)==len(b['items']) and ids==b['outcomes'].keys(), 'need one outcome per ID')
        require(all(type(y) is bool for y in b['outcomes'].values()), 'unknown labels cannot be scored')
        require(sum(r.get('pinned',False) for r in b['items'])+int(bool(ids) and
                not original(b['items'])[0].get('pinned',False))<=data['budget'], 'protected items exceed budget')
    return groups


def original(rows):
    return sorted(rows,key=lambda x:(-x['priority'],x['id']))


def bucket(rule,r):
    fields={'check':r['check'],'context':r.get('context','-'),
            'size':min(6, r.get('size',1).bit_length()-1)}
    return fingerprint([fields[name] for name in rule.split('+')])


def fit(rule,batches):
    rates={}
    if rule not in ('baseline','diversity'):
        counts=defaultdict(lambda:defaultdict(list))
        for b in batches:
            for r in b['items']:
                counts[bucket(rule,r)][b['group']].append(b['outcomes'][r['id']])
        # One mean per independent group. Smooth towards 1/2 with two prior observations.
        for key,group in counts.items():
            rates[key]=(1+sum(sum(v)/len(v) for v in group.values()))/(2+len(group))
    return dict(rule=rule,rates=rates)


def order(rows,model):
    ranked=original(rows)
    require(model['rule'] in RULES,'unknown ranking rule')
    keep=[r for i,r in enumerate(ranked) if i==0 or r.get('pinned',False)]
    tail=[r for i,r in enumerate(ranked) if i and not r.get('pinned',False)]
    if model['rule']=='diversity':
        used={r['check'] for r in keep}
        distinct,other=[],[]
        for r in tail:
            (other if r['check'] in used else distinct).append(r)
            used.add(r['check'])
        tail=distinct+other
    elif model['rule']!='baseline':
        tail.sort(key=lambda r:-model['rates'].get(bucket(model['rule'],r),.5))
    return [r['id'] for r in keep+tail]


def score(batches,model,limit,incumbent=DEFAULT):
    rows=[]
    for b in batches:
        truth=b['outcomes']
        before=order(b['items'],incumbent)[:limit]
        after=order(b['items'],model)[:limit]
        rows.append(dict(batch=b['batch'],group=b['group'],available=len(truth),slots=len(before),
                         before=before,after=after,base_hits=sum(truth[i] for i in before),
                         hits=sum(truth[i] for i in after)))
    return rows


def summarize(rows):
    gains=defaultdict(int)
    for row in rows:
        if row['available']>row['slots']:
            gains[row['group']]+=row['hits']-row['base_hits']
    return dict(batches=len(rows), groups=len({r['group'] for r in rows}), competitive=len(gains),
                slots=sum(r['slots'] for r in rows), base_hits=sum(r['base_hits'] for r in rows),
                hits=sum(r['hits'] for r in rows), gain=sum(gains.values()),
                improved=sum(x>0 for x in gains.values()), worse=sum(x<0 for x in gains.values()),
                lost_batches=sum(r['hits']<r['base_hits'] for r in rows))


def identity(data):
    return {k:data[k] for k in ('skill','objective','scope','budget')}


def hashes(rows):
    return sorted(fingerprint(x) for x in set(rows))


def seal(data):
    return dict(data,pin=fingerprint(data))


def verify(data,kind):
    require(data['schema']==kind and data['pin']==fingerprint({k:v for k,v in data.items() if k!='pin'}),
            'invalid profile or checksum mismatch')


def learn(history,incumbent=None):
    groups=check_history(history)
    batches=history['batches']
    prior=DEFAULT
    ancestry=set()
    used_batches=set()
    batch_ids=hashes(b['batch'] for b in batches)
    if incumbent is not None:
        verify(incumbent,'review-evaluation/0.5')
        require(incumbent['state']=='ready_for_review' and incumbent['identity']==identity(history),
                'incumbent unavailable or incompatible')
        prior=incumbent['model']
        require('used_batches' in incumbent,'re-evaluate older profile with batch tracking')
        used_batches.update(incumbent['used_batches'])
        require(not used_batches.intersection(batch_ids),'batch already used by incumbent')
        ancestry.update(incumbent['used_groups'])
        require(not ancestry.intersection(hashes(groups)), 'use fresh feedback to challenge an incumbent')
    scores={}
    folds={}
    for rule in RULES:
        rows=[]
        for g in sorted(groups):
            model=fit(rule,[b for b in batches if b['group']!=g])
            rows.extend(score([b for b in batches if b['group']==g],model,history['budget'],prior))
        scores[rule]=summarize(rows)
        folds[rule]=rows
    # Stable tie-break: fewer losses, then the simpler policy listed first.
    winner=max(RULES,key=lambda k:(scores[k]['gain'],-scores[k]['lost_batches']))
    if scores[winner]['gain']<=0:
        winner='incumbent'
    return seal(dict(schema='review-plan/0.5',identity=identity(history),
        train_digest=fingerprint(history),groups=sorted(set(hashes(groups))|ancestry),
        batches=sorted(set(batch_ids)|used_batches),incumbent=prior,
        parent=incumbent['pin'] if incumbent else None, scores=scores, folds=folds,
        selected=winner, model=prior if winner=='incumbent' else fit(winner,batches)))


def evaluate(plan,holdout):
    verify(plan,'review-plan/0.5')
    groups=check_history(holdout)
    require(plan['identity']==identity(holdout),'different skill, metric, scope or budget')
    require(not set(plan['groups']).intersection(hashes(groups)), 'evaluation group already used')
    require(not set(plan['batches']).intersection(hashes(b['batch'] for b in holdout['batches'])),
            'batch repeated across splits')
    rows=score(holdout['batches'],plan['model'],holdout['budget'],plan['incumbent'])
    s=summarize(rows)
    reasons=[]
    if plan['selected']=='incumbent':
        state='no_change'
        reasons.append('no_development_gain')
    elif s['lost_batches'] or s['gain']<0:
        state='rejected'
        reasons.append('validation_regression')
    elif s['competitive']<5 or s['improved']<2 or not s['gain']:
        state='needs_evidence'
        reasons.append('insufficient_validation_gain_or_groups')
    else:
        state='ready_for_review'
    return seal(dict(schema='review-evaluation/0.5',identity=plan['identity'], plan_pin=plan['pin'],
                     used_groups=sorted(set(plan['groups']) | set(hashes(groups))),
                     used_batches=sorted(set(plan['batches'])|set(hashes(b['batch'] for b in holdout['batches']))),
                     incumbent=plan['incumbent'],
                     holdout_digest=fingerprint(holdout),state=state,reasons=reasons,
                     model=plan['model'],metrics=s,results=rows))


def prioritize(data,evaluation,objective,scope):
    """Explicit use only. Return a new selection, never remove an original item."""
    validate(data)
    verify(evaluation,'review-evaluation/0.5')
    ident=evaluation['identity']
    require(evaluation['state']=='ready_for_review','unapproved candidate is not eligible')
    require((data['skill'],objective,scope)==(ident['skill'],ident['objective'],ident['scope']),
            'policy scope mismatch')
    items=data['findings']
    for item in items:
        check_item(item)
    ids=order(items,evaluation['model'])
    budget=ident['budget']
    require(sum(r.get('pinned',False) for r in items)+int(bool(items) and
                not original(items)[0].get('pinned',False))<=budget,'protected items exceed budget')
    return dict(policy=evaluation['pin'],identity=ident,order=ids,recommended=ids[:budget],
                before=order(items,evaluation['incumbent'])[:budget],source_digest=fingerprint(data))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    actions=p.add_subparsers(dest='action',required=True)
    cap=actions.add_parser('capture')
    cap.add_argument('--batch',action='append',nargs=3,metavar=('GROUP','PACKET','REVIEW'),required=True)
    cap.add_argument('--scope',required=True)
    cap.add_argument('--budget',required=True,type=int)
    cap.add_argument('--out',required=True,type=Path)
    learn_p=actions.add_parser('learn')
    learn_p.add_argument('--incumbent',type=Path)
    ev=actions.add_parser('evaluate')
    ev.add_argument('--plan',type=Path,required=True)
    ev.add_argument('--pin',required=True,help='Frozen development plan digest')
    rank=actions.add_parser('rank')
    rank.add_argument('--policy',type=Path,required=True)
    rank.add_argument('--objective',required=True)
    rank.add_argument('--scope',required=True)
    for sub in (learn_p,ev,rank):
        sub.add_argument('input',type=Path)
        sub.add_argument('--out',type=Path,required=True)
    args=p.parse_args()
    try:
        if args.action=='capture':
            result=capture([(g,read(p),read(r)) for g,p,r in args.batch],args.scope,args.budget)
            print(len(result['batches']),'feedback batches')
        elif args.action=='learn':
            result=learn(read(args.input),read(args.incumbent) if args.incumbent else None)
            print(result['selected'],result['pin'])
        elif args.action=='evaluate':
            plan=read(args.plan)
            require(plan['pin']==args.pin,'wrong plan')
            result=evaluate(plan,read(args.input))
            print(result['state'],result['metrics'])
        else:
            result=prioritize(read(args.input),read(args.policy),args.objective,args.scope)
            print(result['recommended'])
        write(args.out,result)
    except (KeyError,IndexError,TypeError,ValueError,AttributeError,OSError,OverflowError) as exc:
        p.error(str(exc))


if __name__=='__main__':
    main()
