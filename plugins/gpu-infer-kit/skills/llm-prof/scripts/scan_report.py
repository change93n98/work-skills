"""Collect high-impact uncertainties from llm-prof classification JSON, without reclassification."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
import sys

from review_findings import review_queue, save_result


def reject_constant(value):
    raise ValueError(f'non-finite JSON number: {value}')


def number(value):
    if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
        raise ValueError(f'invalid nonnegative number: {value!r}')
    return value


def check_total(actual, expected, label):
    if not math.isclose(actual, number(expected), rel_tol=0, abs_tol=1e-6):
        raise ValueError(f'{label}: measured {actual}, declared {expected}')


def counts(row):
    n = number(row['record_count'])
    if int(n) != n:
        raise ValueError('non-integral record_count')
    return int(n), number(row['total_duration_us'])


def evidence_rows(report):
    """Validate the accounting before scoring. Split rows replace their parent."""
    rows = report['kernels']
    if not isinstance(rows, list) or not rows:
        raise ValueError('expected nonempty kernels list')
    durations, calls = Counter(), Counter()
    for i, row in enumerate(rows):
        name = row['name']
        n, us = counts(row)
        if not isinstance(name, str) or not name.strip() or not n:
            raise ValueError(f'invalid name/count at kernels[{i}]')
        parts = row.get('category_parts') or [row]
        if row.get('classification', {}).get('allocations') and not row.get('category_parts'):
            raise ValueError(f'missing category_parts at kernels[{i}]')
        part_n, part_us = 0, 0.0
        check_ids = any('event_ids' in part for part in parts)
        seen = set()
        for j, part in enumerate(parts):
            count, dur = counts(part)
            if not count or part.get('name', name) != name:
                raise ValueError(f'invalid part at kernels[{i}]')
            part_n += count
            part_us += dur
            detail = part['classification']
            category = detail['category']
            if check_ids:
                ids = part.get('event_ids')
                if not isinstance(ids, list) or len(ids) != count:
                    raise ValueError(f'incomplete event IDs at kernels[{i}]')
                seen.update(ids)
                if len(seen) != part_n:
                    raise ValueError(f'reused event IDs at kernels[{i}]')
            if category is not None and part.get('category', category) != category:
                raise ValueError(f'category mismatch at kernels[{i}]')
            durations[category] += dur
            calls[category] += count
            if category is not None:
                if detail['confidence'] not in ('high', 'medium', 'low', 'unknown'):
                    raise ValueError('invalid confidence')
                yield name, detail, dur, count, [i, j if row.get('category_parts') else None]
        if part_n != n:
            raise ValueError(f'part count mismatch at kernels[{i}]')
        check_total(part_us, us, f'part duration at kernels[{i}]')

    total = math.fsum(durations.values())
    check_total(math.fsum(v for k, v in durations.items() if k is not None),
                report['busy_total_duration_us'], 'busy duration')
    if 'raw_total_duration_us' in report:
        check_total(total, report['raw_total_duration_us'], 'raw duration')
    if 'summary' in report:
        checked = set()
        for row in report['summary']:
            cat = row['category']
            if cat in checked or cat is None:
                raise ValueError('duplicate/empty summary category')
            checked.add(cat)
            check_total(durations[cat], row['total_duration_us'], cat)
            if calls[cat] != row['record_count']:
                raise ValueError(f'count mismatch for {cat}')
        if set(calls) - checked - {None}:
            raise ValueError('missing summary category')
    if 'excluded' in report:
        check_total(durations[None], report['excluded']['total_duration_us'], 'excluded')
        if calls[None] != report['excluded']['record_count']:
            raise ValueError('excluded count mismatch')


def candidate_portion(detail, flags, choices, dur, count):
    candidate = detail.get('gdn_graph_candidate')
    if candidate is None:
        return dur, count, {}
    n, us = counts(candidate)
    if n > count or us > dur + 1e-6 or (not n and us):
        raise ValueError('graph candidate exceeds the owning classification part')
    if (flags != ['multiple_categories'] or detail['category'] == 'GDN'
            or set(choices) != {detail['category'], 'GDN'}
            or candidate.get('basis') != 'graph-replay-without-per-operator-source'
            or detail.get('launch_confidence') == 'ambiguous'
            or detail.get('context_evidence', {}).get('launch_conflicts')):
        return dur, count, {}
    # A subtype caveat does not create an independent main-category ambiguity.
    if any(reason not in (
        'Fused norm mode is not fully identified by this kernel symbol',
        'Graph replay does not prove that these shared-symbol calls belong to GDN.'
    ) for reason in detail.get('ambiguity_reasons', [])):
        return dur, count, {}
    return us, n, dict(whole_part_us=dur, whole_part_calls=count,
                       attribution='graph-replay-candidate')


def inspect(report, digest, threshold):
    meta = report.get('metadata', {})
    for field in ('rank','source_sha256','graph_mode','library_sha256','library_version'):
        if report.get(field) is not None and meta.get(field) is not None and report[field]!=meta[field]:
            raise ValueError("conflicting capture metadata: "+field)
    rules = report['classification_rules']
    busy = number(report['busy_total_duration_us'])
    if not busy:
        raise ValueError('zero busy duration, cannot score')
    scope = dict(platform=rules['platform'], rules_version=rules['version'],
                 rules_sha256=rules['sha256'], graph_mode=report.get('graph_mode') or meta.get('graph_mode'),
                 library_sha256=meta.get('library_sha256') or report.get('library_sha256'),
                 library_version=meta.get('library_version') or report.get('library_version'))
    if not all(isinstance(scope[k], str) and scope[k] for k in ('platform','rules_version','rules_sha256')):
        raise ValueError('missing classification provenance')
    source = report.get('source')
    stage = meta.get('stage') or report.get('stage')
    context = dict(source=source, stage=stage, rank=report.get('rank', meta.get('rank')),
                   start=meta.get('absolute_start_ts_ns'), end=meta.get('absolute_end_ts_ns'),
                   source_sha256=report.get('source_sha256') or meta.get('source_sha256'),
                   busy_us=busy, **scope)
    groups = defaultdict(list)
    notes_only = 0
    for name, detail, dur, count, address in evidence_rows(report):
        choices = detail.get('category_candidates') or []
        notes = detail.get('ambiguity_reasons') or []
        if not all(isinstance(xs, list) and all(isinstance(x, str) for x in xs)
                   for xs in (choices, notes)):
            raise ValueError('invalid candidates or ambiguity reasons')
        flags = []
        confidence = detail['confidence']
        if confidence in ('low','unknown'):
            flags.append(confidence)
        if len(set(choices) | {detail['category']}) > 1:
            flags.append('multiple_categories')
        if flags:
            us, n, extra = candidate_portion(detail, flags, choices, dur, count)
            if extra:
                extra.update(row_us=report['kernels'][address[0]]['total_duration_us'],
                             row_calls=report['kernels'][address[0]]['record_count'])
            groups[name].append(dict(us=us, calls=n, **extra, at=address, category=detail['category'],
                                     flags=flags, candidates=choices, reasons=notes,
                                     confidence=confidence, rule_id=detail['rule_id']))
        elif notes:
            notes_only += 1
    found = []
    for name, parts in groups.items():
        us = math.fsum(p['us'] for p in parts)
        pct = us / busy * 100
        if us <= 0 or pct < threshold:
            continue
        flags = sorted({f for p in parts for f in p['flags']})
        candidates = sorted({c for p in parts for c in [p['category'], *p['candidates']]})
        check = ('category_ambiguity' if 'multiple_categories' in flags else
                 'unknown' if 'unknown' in flags else 'low_confidence')
        issue_scope = dict(**scope, candidates=candidates,
                           rule_ids=sorted({p['rule_id'] for p in parts}))
        found.append(dict(check=check, subject=name, scope=issue_scope,
                          evidence=dict(input_id=digest, priority=pct, share_pct=pct,
                                        uncertain_us=us, flags=flags, parts=parts)))
    return dict(**context, notes_only=notes_only, below_threshold=len(groups)-len(found)), found


def scan(paths, threshold=1.0):
    if not 0 <= threshold <= 100:
        raise ValueError('threshold must be between 0 and 100 percent')
    inputs, errors, observations = {}, [], []
    paths = sorted({str(Path(p).resolve()) for p in paths})
    if not paths:
        raise ValueError('no reports supplied')
    for path in paths:
        try:
            raw = Path(path).read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            if digest in inputs:
                inputs[digest]['paths'].append(path)
                continue
            report = json.loads(raw.decode('utf-8-sig'), parse_constant=reject_constant)
            context, found = inspect(report, digest, threshold)
            json.dumps([context, found], allow_nan=False, ensure_ascii=False).encode('utf8')
            inputs[digest] = dict(paths=[path], hits=len(found), **context)
            observations.extend(found)
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError) as exc:
            errors.append(dict(path=path, error=str(exc)))
    result = review_queue('llm-prof', observations)
    result.update(threshold_pct=threshold, complete=not errors, inputs=inputs, errors=errors,
                  stats=dict(files=len(paths), duplicates=sum(len(v['paths'])-1 for v in inputs.values()),
                             scored=len(inputs), rejected=len(errors),
                             flagged=sum(bool(v['hits']) for v in inputs.values()),
                             observations=len(observations), issues=len(result['findings'])))
    return result


def run(paths, output, threshold=1.0, *, identity=None):
    result = scan(paths, threshold)
    from profile_metadata import missing,merge
    if identity and result['complete']:
        if len(result['inputs'])!=1 or set(identity)-{'source_sha256','rank'}:
            raise ValueError('expected one directly selected trace')
        info=next(iter(result['inputs'].values()))
        info.update(merge({k:info.get(k) for k in identity},identity))
    for key,fields in missing(result).items():
        print("Capture metadata unavailable",key[:12],", ".join(fields),file=sys.stderr)
    save_result(result, output)
    print('Scan:', output, result['stats'])
    for item in result['findings'][:3]:
        print(f"  {item['id']} {item['check']} {item['priority']:.3f}% {item['subject'][:96]}")
    if result['errors']:
        print('Incomplete scan. See errors in findings JSON.', file=sys.stderr)
        return 2
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reports', nargs='*', type=Path)
    parser.add_argument('--manifest', type=Path, help='UTF-8 list, one report per line relative to list file')
    parser.add_argument('--threshold-pct', type=float, default=1.0)
    parser.add_argument('--output', required=True, type=Path, help='New findings JSON, never replaces a file')
    args = parser.parse_args(argv)
    try:
        if args.manifest:
            lines = args.manifest.read_text(encoding='utf-8-sig').splitlines()
            args.reports.extend(args.manifest.parent / s.strip() for s in lines if s.strip())
        return run(args.reports, args.output, args.threshold_pct)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    sys.exit(main())
