"""Read-only handoff of open findings. An earlier review never assigns a new category."""
from pathlib import Path
import argparse
import hashlib
import json


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj,ensure_ascii=False,sort_keys=True,allow_nan=False).encode('utf8')).hexdigest()


def followup(scan,packet,review):
    if not (scan['schema']=='skill-findings/0.1' and scan['complete'] is True and not scan.get('errors')
            and packet['schema']=='skill-review/0.2' and review['schema']=='skill-decisions/0.2'
            and scan['skill']==review['skill']==packet['skill']=='llm-prof'
            and packet['batch']==review['batch'] and review['packet']==fingerprint(packet)
            and set(review['decisions'])==set(packet['cases'])):
        raise ValueError('review, packet or findings mismatch')
    rows=[]
    seen=set()
    for finding in scan['findings']:
        uid=finding['id']
        if uid in seen:
            raise ValueError("duplicate finding")
        seen.add(uid)
        if uid not in packet['cases']:
            continue
        old=packet['cases'][uid]['finding']
        if any(old.get(k)!=finding.get(k) for k in ('id','subject','scope','check')):
            raise ValueError('finding identity reused with different evidence scope')
        decision=review['decisions'][uid]
        if decision['status'] not in ('partial','needs_evidence','conflict'):
            continue
        prior_ids={o.get('input_id') for o in old['evidence']}
        inputs=[]
        for observation in finding['evidence']:
            key=observation['input_id']
            current=scan['inputs'][key]
            if key in prior_ids:
                state='same_report'
            elif not current.get('source_sha256'):
                state='identity_unknown'
            else:
                prior=[packet.get('inputs',{}).get(i,{}) for i in prior_ids]
                state=('same_sample' if any(a.get('source_sha256')==current['source_sha256'] for a in prior)
                       else 'identity_unknown' if any(not a.get('source_sha256') for a in prior)
                       else 'different_sample')
            inputs.append(dict(report=key,identity=state))
        rows.append(dict(id=uid,subject=finding['subject'],previous=decision['status'],
                         evidence=decision['basis'],unresolved=decision['limit'],next_check=decision['next'],
                         inputs=inputs,action='review_only'))
    return dict(schema='scan-handoff/0.1',report=fingerprint(scan),packet=review["packet"],
                prior_review=fingerprint(review),count=len(rows),items=rows)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for field in ('scan','packet','review','out'):
        p.add_argument('--'+field,type=Path,required=True)
    args=p.parse_args()
    def read(path):
        return json.loads(path.read_text(encoding='utf-8-sig'))
    data=followup(read(args.scan),read(args.packet),read(args.review))
    with args.out.open('x',encoding='utf8') as f:
        json.dump(data,f,ensure_ascii=False,indent=2,allow_nan=False)
    print('Open findings:',data['count'])
