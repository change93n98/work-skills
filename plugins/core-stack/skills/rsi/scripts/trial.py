"""Reversible, offline proposal trials. Only run trusted local code and judges."""
import argparse
import difflib
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
import subprocess
import sys

from rsi import fingerprint, read, require, text, write


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def inventory(root):
    """A content manifest, including tests. Links and special files are not trial inputs."""
    result = {}
    def fail(error):
        raise error
    for folder, dirs, files in os.walk(root, onerror=fail):
        dirs[:] = [s for s in dirs if s not in ('.git', '__pycache__')]
        for name in dirs + files:
            path = Path(folder) / name
            require(not path.is_symlink() and not getattr(path, 'is_junction', lambda: False)()
                    and path.resolve().is_relative_to(root), f'linked path: {path}')
        for name in files:
            path = Path(folder) / name
            require(path.is_file(), f'not a regular file: {path}')
            result[path.relative_to(root).as_posix()] = sha(path)
    require(result, f'empty source or fixtures: {root}')
    return result


def clone(src, dst):
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns('.git', '__pycache__'))


def generate(base, target, edits, allowed):
    """Replace exact spans once. No commands or paths are taken from review prose."""
    clone(base, target)
    changes = {}
    for edit in edits:
        name = edit['file']
        require(text(name) and name in allowed and not PureWindowsPath(name).drive
                and '\\' not in name and ':' not in name and '..' not in Path(name).parts
                and not Path(name).is_absolute(), f'outside edit scope: {name}')
        path = target / name
        require(path.resolve().is_relative_to(target), f'outside candidate: {name}')
        old, new = edit['before'], edit['after']
        require(isinstance(old, str) and isinstance(new, str) and old != new, 'invalid replacement')
        if not old:
            require(not path.exists() and name not in changes and text(new), f'expected a new file: {name}')
            path.parent.mkdir(parents=True, exist_ok=True)
            raw = ''
        else:
            raw = path.read_bytes().decode('utf8')
            sep = '\r\n' if '\r\n' in raw else '\n'
            old, new = [s.replace('\r\n','\n').replace('\n',sep) for s in (old,new)]
            require(raw.count(old) == 1, f'stale or ambiguous edit: {name}')
        start = raw.index(old)
        stop = start+len(old)
        spans = changes.setdefault(name, [])
        require(all(stop<=left or start>=right for left,right,_ in spans),
                f'overlapping edits: {name}')
        spans.append((start,stop,new))
    patch = []
    for name, spans in sorted(changes.items()):
        src = base / name
        raw = src.read_bytes().decode('utf8') if src.is_file() else ''
        for start,stop,new in sorted(spans, reverse=True):
            raw = raw[:start]+new+raw[stop:]
        (target/name).write_bytes(raw.encode('utf8'))
        before = src.read_text(encoding='utf8').splitlines(True) if src.is_file() else []
        after = (target/name).read_text(encoding='utf8').splitlines(True)
        for line in difflib.unified_diff(before, after, 'a/'+name if src.is_file() else '/dev/null', 'b/'+name):
            patch.append(line if line.endswith('\n') else line+'\n\\ No newline at end of file\n')
    require(patch, 'no effective edits')
    return ''.join(patch)


def validate_scores(data, keys):
    for key in ('goals', 'guards'):
        values = data[key]
        require(isinstance(values, dict) and values and all(type(v) is bool for v in values.values()),
                f'{key} needs nonempty boolean checks')
    require(set(data['goals']) == keys, 'goal coverage changed')
    tests = data.get('holdout', {})
    require(isinstance(tests,dict) and set(tests) <= keys and
            all(type(v) is bool or v is None for v in tests.values()), 'invalid holdout')
    return data


def decide(before, after, targets):
    old, new = before['goals'], after['goals']
    require(before['guards'].keys() == after['guards'].keys(), 'guard coverage changed')
    reasons = [key for key,passed in after['guards'].items() if not passed]
    reasons += ['regression:'+k for k in old if old[k] and not new[k]]
    reasons += ['miss:'+k for k in targets if not new[k]]
    holdout = after.get('holdout', {})
    reasons += ['holdout:'+k for k in targets if holdout.get(k) is False]
    reasons += ['lost-holdout:'+k for k,v in before.get('holdout',{}).items()
                if v is True and holdout.get(k) is not True]
    if reasons:
        return 'rejected', sorted(set(reasons))
    if all(old[k] for k in targets):
        return 'no_change', []
    missing = sorted(k for k in targets if holdout.get(k) is None)
    return ('needs_evidence', missing) if missing else ('ready_for_review', [])


def trial(review_path, plan_path, source, fixtures, judge, out, timeout=300):
    review, plan = read(review_path), read(plan_path)
    require(review['schema']=='skill-decisions/0.2' and review['mode']=='propose_only',
            'expected a V0.2 review')
    require(plan['review_sha256']==sha(review_path), 'review changed')
    require(plan['schema']=='skill-trial/0.3' and plan['skill']==review['skill'], 'wrong trial scope')
    proposals=review['proposals']
    require(1 <= len(proposals) <= 3, 'expected one to three proposals')
    keys={str(i+1) for i in range(len(proposals))}
    require(set(plan['recipes'])==keys, 'one recipe per proposal required')
    allowed=plan['editable']
    require(isinstance(allowed,list) and allowed and all(text(s) for s in allowed), 'missing editable files')
    for k in sorted(keys):
        entry=plan['recipes'][k]
        require(entry['ids']==proposals[int(k)-1]['ids'], 'proposal evidence mismatch')
        require(isinstance(entry['attempts'],list) and 1 <= len(entry['attempts']) <= 2,
                'one or two attempts per proposal')
        require(all(isinstance(t,list) and t for t in entry['attempts']), 'empty candidate')
    source,fixtures,judge,out = [p.resolve() for p in (source,fixtures,judge,out)]
    for root in (source, fixtures):
        require(not out.is_relative_to(root) and not root.is_relative_to(out), 'overlapping directories')
    require(not judge.is_relative_to(source) and not fixtures.is_relative_to(source)
            and not source.is_relative_to(fixtures), 'judge and fixtures must be outside source')
    require(timeout > 0 and judge.is_file(), 'invalid judge or timeout')
    out.mkdir(parents=True, exist_ok=False)
    base = out/'baseline'
    clone_source = inventory(source)
    require(plan['source_digest']==fingerprint(clone_source), 'source changed since recipe generation')
    frozen = inventory(fixtures)
    def lock():
        return dict(source=fingerprint(inventory(source)), fixtures=fingerprint(inventory(fixtures)),
                    judge=sha(judge), plan=sha(plan_path), review=sha(review_path))
    initial=lock()
    require(initial['fixtures']==fingerprint(frozen) and initial['source']==plan['source_digest']
            and initial['review']==plan['review_sha256'], 'inputs changed during freeze')
    clone(source,base)
    samples=out/'samples'
    clone(fixtures,samples)
    require(inventory(samples)==frozen, 'sample snapshot mismatch')
    require(inventory(base)==clone_source, 'snapshot mismatch')
    write(out/'inputs.json',dict(**initial, files=clone_source, data=frozen,
                                 python=sys.version, executable=sys.executable))
    write(out/'plan.json',plan)
    write(out/'review.json',review)
    result=dict(schema='skill-trial-result/0.3', skill=review['skill'], mode='review_only',
                complete=False, inputs=initial, attempts=[], proposals={}, combined=None)
    write(out/'runner.py',Path(__file__).read_text(encoding='utf8'))
    write(out/'rsi.py',Path(__file__).with_name('rsi.py').read_text(encoding='utf8'))
    def check_tree():
        require(lock()==initial and inventory(base)==clone_source and inventory(samples)==frozen,
                'frozen inputs changed; discard run')

    def evaluate(path, tag):
        trial_files = inventory(path)
        output = out/(tag+'.scores.json')
        run = subprocess.run([sys.executable, '-B', str(judge), str(path), str(samples), str(output)],
                             cwd=path, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             timeout=timeout, shell=False, env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1'))
        (out/(tag+'.log')).write_bytes(run.stdout)
        require(run.returncode==0 and output.is_file(), f'evaluation failed: {tag}.log')
        require(inventory(path)==trial_files, f'evaluator changed {tag}')
        check_tree()
        return validate_scores(read(output), keys)

    baseline=evaluate(base,'baseline')
    result['baseline_sha256']=sha(out/'baseline.scores.json')
    require(all(baseline['guards'].values()), 'baseline must pass all protected checks')
    accepted=[]
    def attempt(tag, edits, targets):
        dst=out/tag
        try:
            patch=generate(base,dst,edits,allowed)
        except ValueError as error:
            if tag != 'combined':
                raise
            record=dict(tag=tag, targets=sorted(targets), state='rejected',
                        reasons=['combination conflict: '+str(error)])
            result['attempts'].append(record)
            return record
        write(out/(tag+'.patch'),patch)
        scores=evaluate(dst,tag)
        state,reasons=decide(baseline,scores,targets)
        record=dict(tag=tag,targets=sorted(targets),state=state,reasons=reasons,
                    patch_sha256=sha(out/(tag+'.patch')), scores_sha256=sha(out/(tag+'.scores.json')))
        result['attempts'].append(record)
        print(tag,state,reasons,flush=True)
        return record

    for k in sorted(keys):
        if baseline['goals'][k]:
            result['proposals'][k]=dict(state='no_change')
            continue
        for i,edits in enumerate(plan['recipes'][k]['attempts'],1):
            record=attempt(f'p{k}-{i}',edits,{k})
            result['proposals'][k]=record
            if record['state']!='rejected':
                accepted.append((k,edits))
                break
    if len(accepted)>1:
        # Identical prerequisite edits shared by two proposals are applied once.
        merged={fingerprint(e):e for _,edits in accepted for e in edits}
        result['combined']=attempt('combined',list(merged.values()),{k for k,_ in accepted})
    check_tree()
    result['complete']=True
    write(out/'result.json',result)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('review','plan','source','fixtures','judge','out'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--timeout',type=int,default=300)
    args=parser.parse_args()
    try:
        res=trial(args.review,args.plan,args.source,args.fixtures,args.judge,args.out,args.timeout)
        final=list(res['proposals'].values()) + ([res['combined']] if res['combined'] else [])
        return 1 if any(x['state'] in ('rejected','needs_evidence') for x in final) else 0
    except (ValueError,KeyError,TypeError,AttributeError,OSError,subprocess.TimeoutExpired) as exc:
        parser.error(str(exc))


if __name__=='__main__':
    sys.exit(main())
