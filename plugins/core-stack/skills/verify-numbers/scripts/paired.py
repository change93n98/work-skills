"""Describe paired observations without pooling workloads or inferring causality."""
import argparse
import json
import math
from pathlib import Path
import sys


def need(value):
    if not value:
        raise ValueError('expected unique groups/cases, numeric pairs and explicit units/directions')


def unique(items):
    values=dict(items)
    need(len(values)==len(items))
    return values


def summarize(data):
    need(data.get('schema')=='paired-observations/1' and set(data)=={
        'schema','primary','guard','metrics','rows'})
    m=data['metrics']
    need(isinstance(m,dict) and data['primary'] in m and data['guard'] in m
         and data['primary']!=data['guard'] and isinstance(data['rows'],list) and data['rows'])
    for k,meta in m.items():
        need(k.strip() and set(meta)=={'direction','unit'} and meta['direction'] in ('lower','higher')
             and isinstance(meta['unit'],str) and meta['unit'].strip())
    groups={}
    seen=set()
    for row in data['rows']:
        need(set(row)=={'group','case','metrics'} and all(isinstance(row[n],str) and
             0<len(row[n].strip())<=96 for n in ('group','case')))
        key=row['group'],row['case']
        need(key not in seen and set(row['metrics'])==set(m))
        seen.add(key)
        group=groups.setdefault(row['group'],dict(pairs=0,divergent=[],guard_worse=[],
            counts={k:dict(lower=0,higher=0,equal=0) for k in m}))
        group['pairs']+=1
        outcomes={}
        for k,values in row['metrics'].items():
            need(isinstance(values,list) and len(values)==2 and
                 all(type(v) in (float,int) and math.isfinite(v) for v in values))
            before,after=values
            direction='equal' if before==after else 'higher' if after>before else 'lower'
            group['counts'][k][direction]+=1
            outcomes[k]=0 if direction=='equal' else 1 if direction==m[k]['direction'] else -1
        a,b=outcomes[data['primary']],outcomes[data['guard']]
        if a*b<0:
            group['divergent'].append(row['case'])
        if b<0:
            group['guard_worse'].append(row['case'])
    # These are directional observations. They cannot supply Learn's verified speedup contract.
    return dict(schema='paired-summary/1',metrics=m,primary=data['primary'],guard=data['guard'],
                groups=groups,rows=len(seen),verdict='descriptive_only')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input',type=Path)
    args=parser.parse_args()
    try:
        need(args.input.is_file() and args.input.stat().st_size<=16*1024**2)
        report=summarize(json.loads(args.input.read_text(encoding='utf-8-sig'),object_pairs_hook=unique))
    except (TypeError,KeyError,ValueError,AttributeError,OverflowError,RecursionError,OSError):
        parser.error('verify the paired-observations/1 input')
    print(json.dumps(report,allow_nan=False))
