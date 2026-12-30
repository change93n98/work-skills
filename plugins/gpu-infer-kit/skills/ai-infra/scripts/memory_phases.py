"""Compare observed memory per run, phase and rank. Never infer free memory from a budget."""
import argparse
import json
import math
from pathlib import Path
import re

UNITS={'B':1,'KiB':1024,'MiB':1024**2,'GiB':1024**3,'MB':10**6,'GB':10**9}
FIELDS={'free','allocated','reserved','peak','kv_budget','capacity','request'}


def check(test):
    if not test:
        raise ValueError('invalid memory-phases/1 sample, units or dimensions')


def named(s):
    return isinstance(s,str) and bool(re.fullmatch(r'[\w.-]{1,60}',s))


def unique(items):
    check(len(items)==len(dict(items)))
    return dict(items)


def measure(sample):
    check(isinstance(sample,dict) and {'phase','rank','unit'}<=sample.keys()
          and sample.keys()<=FIELDS|{'phase','rank','unit','workload','oom'})
    check(named(sample['rank']) and named(sample['phase']) and sample['unit'] in UNITS)
    check('workload' not in sample or named(sample['workload']))
    failed=sample.get('oom',False)
    check(type(failed) is bool)
    values={}
    for k in sorted(sample.keys() & FIELDS):
        v=sample[k]
        check(type(v) in (int,float) and math.isfinite(v) and v>=0)
        size=v*UNITS[sample['unit']]
        check(math.isfinite(size) and size<=2**64)
        values[k]=round(size)
    check(values and ('request' not in values or values['request']>0))
    check(failed or any(k in values for k in ('allocated','reserved','free','peak','kv_budget')))
    if 'capacity' in values:
        check(values['capacity']>0 and all(v<=values['capacity'] for k,v in values.items() if k!='request'))
    if 'allocated' in values and 'reserved' in values:
        check(values['allocated']<=values['reserved'])
    return values


def inspect(data):
    check(set(data)=={'schema','runs'} and data['schema']=='memory-phases/1'
          and isinstance(data['runs'],list) and data['runs'])
    reports=[]
    names=set()
    previous={}
    for run in data['runs']:
        check(set(run) in ({'id','samples'},{'id','samples','max_context'})
              and named(run['id']) and run['id'] not in names)
        names.add(run['id'])
        check(isinstance(run['samples'],list) and run['samples'])
        if 'max_context' in run:
            check(type(run['max_context']) is int and run['max_context']>0)
        cells={}
        failures=[]
        for index,s in enumerate(run['samples']):
            v=measure(s)
            key=(s['phase'],s['rank'],s.get('workload'))
            slot=cells.setdefault(key,dict(phase=key[0],rank=key[1],workload=key[2],observations=0))
            slot['observations']+=1
            for field in ('free','peak','kv_budget','allocated','reserved'):
                if field not in v:
                    continue
                select,prefix=(min,'min_') if field in ('free','kv_budget') else (max,'max_')
                k=prefix+field+'_bytes'
                slot[k]=select(v[field],slot.get(k,v[field]))
            if s.get('oom'):
                failures.append(dict(phase=key[0],rank=key[1],workload=key[2],sample_index=index,
                    requested_bytes=v.get('request'),same_sample_free_bytes=v.get('free')))
        # Only compare ranks observed in the same phase. Never sum reserved and allocated.
        for key,slot in cells.items():
            if key[2] is None:
                continue
            for field in ('min_free','min_kv_budget','max_peak'):
                unit=field+'_bytes'
                if unit in slot and unit in previous.get(key,{}):
                    slot[field+'_delta_bytes']=slot[unit]-previous[key][unit]
        reports.append(dict(id=run['id'],max_context=run.get('max_context'),
                            compared_with=reports[-1]['id'] if reports else None,
                            cells=list(cells.values()),recorded_oom=len(failures),
                            first_oom=failures[0] if failures else None))
        previous=cells
    return dict(schema='memory-phases-result/1',runs=reports,
                status='oom_observed' if any(r['recorded_oom'] for r in reports) else 'no_oom_recorded')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input',type=Path)
    args=parser.parse_args()
    try:
        check(args.input.is_file() and args.input.stat().st_size<=16*1024**2)
        result=inspect(json.loads(args.input.read_text(encoding='utf-8-sig'),object_pairs_hook=unique))
    except (OSError,TypeError,ValueError,KeyError,OverflowError,RecursionError):
        parser.error('expected ordered memory-phases/1 samples with explicit units')
    print(json.dumps(result,allow_nan=False))
    return int(result['status']=='oom_observed')


if __name__=='__main__':
    raise SystemExit(main())
