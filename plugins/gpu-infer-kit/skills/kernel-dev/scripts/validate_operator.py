"""Check operator evidence without executing a kernel or guessing end-to-end effects."""
import argparse
from importlib.util import spec_from_file_location, module_from_spec
import json
import math
from pathlib import Path
import re

ROOT=Path(__file__).resolve().parent


def module(name,file):
    spec=spec_from_file_location(name,file)
    mod=module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# Resolve the two installed helpers relative to the real skill, never from an input.
numeric=module('numeric_evidence',ROOT/'check_tensor.py')
timing=module('timing_evidence',ROOT.parents[1]/'ai-infra/scripts/compare_runs.py')


def require(test):
    if not test:
        raise ValueError('invalid operator-evidence/1 data')


def unique(pairs):
    require(len(pairs)==len(dict(pairs)))
    return dict(pairs)


def verify(data):
    required={'schema','tensor','tolerance','trace','comparison'}
    require(isinstance(data,dict) and required<=data.keys()<=required|{'end_to_end'}
            and data['schema']=='operator-evidence/1')
    limits=data['tolerance']
    require(set(limits)=={'atol','rtol'})
    boundary=numeric.check(data['tensor'],limits['atol'],limits['rtol'])
    blockers=[] if boundary['passed'] else ['reference_mismatch']
    trace=data['trace']
    require(set(trace)=={'calls','sample_sha256','baseline','candidate','max_errors','error_bound'})
    calls=trace['calls']
    require(type(calls) is int and 0<calls<=100000 and
            re.fullmatch('[a-f0-9]{64}',trace['sample_sha256']))
    comparison=data['comparison']
    measured=timing.compare(comparison)
    if measured['status']!='compared':
        blockers.append('controls_or_guards')
    require(comparison['factor'] not in {'device','runtime','precision','checksum','workload','timing','scope'})
    errors=trace['max_errors']
    require(set(errors)=={'baseline','candidate'}
            and all(type(z) in (float,int) and math.isfinite(z) and z>=0
                    for z in [*errors.values(),trace['error_bound']]))
    counts={}
    for side in ('baseline','candidate'):
        part=trace[side]
        require(set(part)=={'expected','observed'} and all(isinstance(part[k],list) for k in part)
                and part['expected'] and all(isinstance(x,str) and 0<len(x.strip())<=256
                                              for k in part for x in part[k]))
        cfg=comparison[side]['config']
        if cfg['scope']!='kernel' or cfg.get('checksum')!=trace['sample_sha256']:
            blockers.append(side+'_unbound_input')
        if errors[side]>trace['error_bound']:
            blockers.append(side+'_error_bound')
        # Count both the calls and all launches. Never expand untrusted repeat counts.
        count=len(part['observed'])
        width=len(part['expected'])
        counts[side]=dict(launches=count,per_call=count//calls if count%calls==0 else None)
        if count!=calls*width or any(x!=part['expected'][i%width] for i,x in enumerate(part['observed'])):
            blockers.append(side+'_dispatch')
    if trace['baseline']['expected']==trace['candidate']['expected']:
        # Same launch pattern is legitimate for tuning; it supplies no evidence of fusion.
        counts['same_pattern']=True
    result=dict(schema='operator-validation/1',reference=boundary,calls=calls,dispatch=counts,
                blockers=blockers,end_to_end='unmeasured')
    if not blockers:
        result['kernel']=measured
    if 'end_to_end' in data:
        external=data['end_to_end']
        whole=timing.compare(external)
        require(all(external[s]['config']['scope']=='end_to_end' for s in ('baseline','candidate')))
        if whole['status']!='compared':
            blockers.append('end_to_end_guard')
            result['end_to_end']='blocked'
        elif not blockers:
            result['end_to_end']=whole
            if whole['improvement_pct']<0:
                blockers.append('end_to_end_regression')
    result['status']='blocked' if blockers else 'checked'
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('input',type=Path)
    args=p.parse_args()
    try:
        require(args.input.is_file() and args.input.stat().st_size<=32*1024**2)
        data=json.loads(args.input.read_text(encoding='utf-8-sig'),object_pairs_hook=unique)
        report=verify(data)
    except (TypeError,ValueError,KeyError,AttributeError,OverflowError,OSError,RecursionError):
        p.error('check the measurement, independent reference and dispatch evidence')
    print(json.dumps(report,allow_nan=False))
    return int(report['status']!='checked')


if __name__=='__main__':
    raise SystemExit(main())
