"""Compare two complete scans of one input each, ignoring only the report storage paths."""
from pathlib import Path
import argparse
import hashlib
import json
import re


def compare(left,right):
    def inspect(data):
        if not (data['schema']=='skill-findings/0.1' and data['skill']=='llm-prof' and
                data['complete'] is True and not data.get('errors') and len(data['inputs'])==1
                and data['stats']['issues']==len(data['findings'])):
            raise ValueError("one complete scan with one report per side required")
        key,context=next(iter(data['inputs'].items()))
        if not re.fullmatch('[a-f0-9]{64}',key) or any(
                obs.get('input_id')!=key for r in data['findings'] for obs in r['evidence']):
            raise ValueError("unbound finding")
        view={k:v for k,v in context.items() if k!='paths'}
        body=dict(data,inputs={key:view})
        return view,hashlib.sha256(json.dumps(body,ensure_ascii=False,sort_keys=True,
                   allow_nan=False).encode('utf8')).hexdigest(),body
    a,ha,va=inspect(left)
    b,hb,vb=inspect(right)
    required=('source_sha256','stage','rank','start','end','rules_sha256','rules_version','platform')
    keys=required+('library_version','library_sha256','graph_mode')
    missing=[k for k in required if any(x.get(k) is None or x[k]=='' for x in (a,b))]
    for x in (a,b):
        for k in ('source_sha256','rules_sha256'):
            if x.get(k) and not re.fullmatch('[0-9a-f]{64}',str(x[k])) and k not in missing:
                missing.append(k)
        if (type(x.get('rank')) is not int or x['rank']<0) and 'rank' not in missing:
            missing.append('rank')
        if (not all(str(x.get(k,'')).isdigit() for k in ('start','end')) or
                int(x['start'])>=int(x['end'])) and 'window' not in missing:
            missing.append('window')
    different=[k for k in keys if a.get(k)!=b.get(k)]
    changed=[k for k in sorted(va.keys()|vb.keys()) if va.get(k)!=vb.get(k)]
    if ha!=hb or different:
        state='different'
    elif missing:
        state='identity_unknown'
    else:
        state='identical'
    return dict(schema='replay-comparison/0.1',state=state,normalized_equal=ha==hb,
                missing=missing,identity_changes=different,changed=changed,
                ignored=['inputs.*.paths'],left=ha,right=hb)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('left',type=Path)
    p.add_argument('right',type=Path)
    p.add_argument('--out',type=Path)
    args=p.parse_args()
    result=compare(*(json.loads(x.read_text(encoding='utf-8-sig')) for x in (args.left,args.right)))
    if args.out:
        with args.out.open('x',encoding='utf8') as f:
            json.dump(result,f,ensure_ascii=False,indent=2)
    print(json.dumps(result,ensure_ascii=False))
    raise SystemExit({'identical':0,'different':1,'identity_unknown':2}[result['state']])
