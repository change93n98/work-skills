"""Version and activate a verified V0.3 candidate. No VCS mutations or domain dependencies."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

from rsi import digest, fingerprint, read, require, write
from trial import clone, decide, generate, inventory, sha, validate_scores


def now():
    return datetime.now(timezone.utc).isoformat()


def regular(path):
    require(path.is_file() and not path.is_symlink(), f'expected regular file: {path}')
    return path


def checked(path, checksum):
    require(sha(regular(path)) == checksum, f'hash mismatch: {path}')
    return read(path)


def check_trial(run, plan_file, review_file, base, stage):
    """Bind all successful edits to original inputs and reproduce the exact trial bytes."""
    result = read(run/'result.json')
    require(result['schema'] == 'skill-trial-result/0.3' and result['complete'] is True
            and result['mode'] == 'review_only', 'incomplete trial')
    hashes = result['inputs']
    locked = read(run/'inputs.json')
    require(all(locked[k] == v for k, v in hashes.items()), 'trial lock mismatch')
    require(fingerprint(locked['data']) == hashes['fixtures'] and
            inventory(run/'samples') == locked['data'], 'trial samples changed')
    plan = checked(plan_file, hashes['plan'])
    review = checked(review_file, hashes['review'])
    require(plan == read(run/'plan.json') and review == read(run/'review.json'),
            'trial copies differ from original input')
    require(plan['schema'] == 'skill-trial/0.3' and review['schema'] == 'skill-decisions/0.2'
            and plan['review_sha256'] == hashes['review']
            and plan['skill'] == review['skill'] == result['skill'], 'review chain mismatch')
    require(locked['files'] == inventory(base) == inventory(run/'baseline')
            and fingerprint(locked['files']) == hashes['source'] == plan['source_digest'],
            'source drift since trial')
    keys = {str(i+1) for i in range(len(review['proposals']))}
    require(1 <= len(keys) <= 3 and keys == set(plan['recipes']) == set(result['proposals']),
            'incomplete proposal set')
    baseline = validate_scores(checked(run/'baseline.scores.json', result['baseline_sha256']), keys)
    require(all(baseline['guards'].values()), 'invalid baseline checks')
    edits = {}
    selected = {}

    def accept(entry, tag, targets):
        require(entry['tag'] == tag and entry['state'] == 'ready_for_review'
                and entry in result['attempts'] and set(entry['targets']) == targets,
                f'not ready: {tag}')
        require(sha(regular(run/(tag+'.patch'))) == entry['patch_sha256'], 'patch drift')
        scores = validate_scores(checked(run/(tag+'.scores.json'), entry['scores_sha256']), keys)
        require(decide(baseline, scores, targets)[0] == 'ready_for_review', f'validation failed: {tag}')

    for k in sorted(keys):
        entry = result['proposals'][k]
        if entry['state'] == 'no_change':
            require(baseline['goals'][k], 'unmet baseline goal')
            continue
        tag = entry['tag']
        require(re.fullmatch('p'+k+'-[12]', tag), f'invalid attempt: {k}')
        accept(entry, tag, {k})
        recipe = plan['recipes'][k]
        require(recipe['ids'] == review['proposals'][int(k)-1]['ids'], 'evidence mismatch')
        for edit in recipe['attempts'][int(tag[-1])-1]:
            edits[fingerprint(edit)] = edit
        selected[k] = tag
    require(selected, 'nothing to deploy')
    if len(selected) > 1:
        accept(result['combined'], 'combined', set(selected))
        winner = result['combined']
    else:
        winner = result['proposals'][next(iter(selected))]
    tag = winner['tag']
    patch = generate(base, stage/'after', list(edits.values()), plan['editable'])
    require(digest(patch.encode('utf8')) == winner['patch_sha256'], 'recreated patch differs')
    require(inventory(stage/'after') == inventory(run/tag), 'candidate drift')
    write(stage/'accepted.patch', patch)
    return dict(skill=plan['skill'], selected=selected, tag=tag, result_sha256=sha(run/'result.json'),
                patch_sha256=winner['patch_sha256'], scores_sha256=winner['scores_sha256'],
                inputs=hashes)


def disjoint(a, b):
    require(not a.is_relative_to(b) and not b.is_relative_to(a), 'overlapping paths')


def prepare(run, plan, review, target, store, version, check=None):
    require(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,79}', version) and not version.endswith('.'),
            'invalid version')
    run, target = (p.resolve(strict=True) for p in (run,target))
    store = store.resolve()
    disjoint(store,target)
    disjoint(store,run)
    disjoint(run,target)
    if check:
        disjoint(check.resolve(),target)
    store.mkdir(parents=True,exist_ok=True)
    release = store/version
    require(not release.exists(), 'version already exists')
    with tempfile.TemporaryDirectory(dir=store, prefix='.prepare-') as work:
        stage = Path(work)/'bundle'
        stage.mkdir()
        before = inventory(target)
        clone(target, stage/'before')
        proof = check_trial(run, plan, review, stage/'before', stage)
        after = inventory(stage/'after')
        changes = sorted(s for s in before.keys() | after.keys() if before.get(s) != after.get(s))
        require(changes and before.keys() <= after.keys(), 'unsupported deletion or empty release')
        require(before == inventory(stage/'before') == inventory(target), 'target changed during prepare')
        if check:
            shutil.copyfile(regular(check), stage/'check.py')
        document = dict(schema='skill-release/0.4', version=version, prepared=now(),
                        target=str(target), proof=proof, files=changes,
                        before=fingerprint(before), after=fingerprint(after),
                        check_sha256=sha(stage/'check.py') if check else None)
        write(stage/'manifest.json', document)
        pin = sha(stage/'manifest.json')
        write(stage/'manifest.sha256', pin+'\n')
        stage.rename(release)
    return dict(release=str(release), pin=pin, **document)


def inspect_release(release, target, pin):
    manifest = checked(release/'manifest.json', pin)
    require(manifest['schema']=='skill-release/0.4' and release.name==manifest['version']
            and Path(manifest['target']) == target, 'wrong release or target')
    require(sha(regular(release/'accepted.patch')) == manifest['proof']['patch_sha256'], 'patch changed')
    snapshots = {}
    for side in ('before','after'):
        folder = release/side
        require(folder.resolve() == folder, 'snapshot link')
        snapshots[side] = inventory(folder)
        require(fingerprint(snapshots[side]) == manifest[side], 'snapshot drift: '+side)
    left, right = snapshots['before'],snapshots['after']
    changed = sorted(k for k in left.keys() | right.keys() if left.get(k) != right.get(k))
    require(changed == manifest['files'] and left.keys() <= right.keys(), 'scope mismatch')
    return manifest, snapshots


@contextmanager
def lock(target):
    # Kernel lock is released on process termination. Never delete another process's lock.
    key = digest(os.fsencode(os.path.normcase(str(target))))
    directory = Path.home()/'.cache'/'rsi-locks'
    directory.mkdir(parents=True,exist_ok=True)
    with (directory/key).open('a+b') as f:
        if os.name == 'nt':
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield


def replace_file(target, snapshot, name, expected, desired):
    path = target/name
    require(path.resolve().is_relative_to(target) and not path.is_symlink(), 'redirected target')
    current = sha(regular(path)) if path.exists() else None
    if current == desired:
        return
    require(current == expected, f'unexpected edit: {name}')
    if desired is None:
        # Only a file added by this release with its exact deployed digest can be removed.
        require(expected is not None, 'invalid delete')
        path.unlink()
        return
    source = regular(snapshot/name)
    path.parent.mkdir(exist_ok=True,parents=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.rsi-', delete=False) as temp:
        tmp = Path(temp.name)
    try:
        shutil.copyfile(source,tmp)
        shutil.copymode(path if path.exists() else source,tmp)
        require(sha(tmp)==desired, f'bad staged content: {name}')
        if expected is None:
            os.link(tmp,path)
        else:
            require(sha(regular(path))==expected, f'target changed: {name}')
            os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)


def switch(release, target, pin, action, check=None, timeout=300):
    release, target = release.resolve(strict=True),target.resolve(strict=True)
    disjoint(target,release)
    with lock(target):
        manifest, snapshots = inspect_release(release,target,pin)
        pending = release/'pending.json'
        live = inventory(target)
        state = next((s for s, data in snapshots.items() if data==live), 'drift')
        response = dict(version=manifest['version'], target=str(target), state=state,
                        digest=fingerprint(live), pending=pending.exists())
        if action == 'status':
            return response
        require(action in ('apply','rollback','recover'), 'invalid operation')
        if action=='recover':
            info=read(regular(pending))
            require(info['pin']==pin and info['origin'] in snapshots, 'invalid journal')
            dest=info['origin']
            origin='before' if dest=='after' else 'after'
            for key in live.keys() | snapshots['after'].keys():
                require(live.get(key) in (snapshots['before'].get(key),snapshots['after'].get(key)),
                        f'unexpected edit during recovery: {key}')
        else:
            require(not pending.exists(), 'unfinished operation; inspect before recovery')
            dest='after' if action=='apply' else 'before'
            origin='before' if dest=='after' else 'after'
            if state==dest:
                return dict(response, operation='no_change')
            require(state==origin, 'local changes detected; preserve and reconcile before switching')
            expected=manifest['check_sha256']
            require((sha(regular(check)) if check else None) == expected, 'verification script mismatch')
            info=dict(pin=pin, origin=origin, destination=dest, operation=action, started=now())
        event_id=uuid.uuid4().hex

        def event(outcome, **details):
            write(release/'events'/(event_id+'.json'),
                  dict(time=now(), action=action, outcome=outcome, journal=info, **details))

        def restore(to, previous):
            current_side, next_side = snapshots[previous], snapshots[to]
            # Install added dependencies first, remove them last.
            for name in sorted(manifest['files'], key=lambda s:(s not in next_side,s in current_side,s)):
                replace_file(target,release/to,name,current_side.get(name),next_side.get(name))
            require(inventory(target)==next_side, 'post-switch digest mismatch')

        if action=='recover':
            restore(dest,origin)
            event('recovered', state=dest)
            pending.unlink()
        else:
            write(pending,info)
            try:
                restore(dest,origin)
                if check:
                    checked_path=check.resolve(strict=True)
                    require(sha(checked_path)==manifest['check_sha256'], 'verification script changed')
                    logfile=release/(event_id+'.log')
                    with logfile.open('xb') as log:
                        subprocess.run([sys.executable,'-B',str(checked_path),str(target),dest],
                                       stdout=log,stderr=subprocess.STDOUT,cwd=target,timeout=timeout,
                                       env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1'),check=True)
                require(inventory(target)==snapshots[dest], 'target changed during validation')
                event('verified', state=dest, digest=manifest[dest], log=logfile.name if check else None)
            except BaseException as error:
                try:
                    restore(origin,dest)
                except BaseException as undo:
                    event('recovery_required', error=str(error), restore_error=str(undo))
                    raise RuntimeError('rollback incomplete; inspect pending journal and local changes') from undo
                event('restored', state=origin, error=str(error))
                pending.unlink()
                raise
            pending.unlink()
        return dict(response, state=dest, operation=action, digest=manifest[dest], pending=False, event=event_id)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    modes=parser.add_subparsers(dest='action', required=True)
    for name in ('prepare','status','apply','rollback','recover'):
        p=modes.add_parser(name)
        p.add_argument('--target', type=Path, required=True)
        if name=='prepare':
            for arg in ('run','plan','review','store'):
                p.add_argument('--'+arg,type=Path,required=True)
            p.add_argument('--version',required=True)
        else:
            p.add_argument('--release',type=Path,required=True)
            p.add_argument('--pin',required=True)
        if name in ('apply','rollback','prepare'):
            p.add_argument('--check',type=Path)
        if name in ('apply','rollback','recover'):
            p.add_argument('--execute',action='store_true',required=True,help='Perform the authorized local change')
            p.add_argument('--timeout',type=int,default=300)
    args=vars(parser.parse_args())
    args.pop('execute',None)
    try:
        if args['action']=='prepare':
            args.pop('action')
            result=prepare(**args)
        else:
            result=switch(**args)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 1 if result.get('pending') or result.get('state')=='drift' else 0
    except (KeyError, TypeError, IndexError, ValueError, AttributeError, OSError, RuntimeError,
            subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__=='__main__':
    sys.exit(main())
