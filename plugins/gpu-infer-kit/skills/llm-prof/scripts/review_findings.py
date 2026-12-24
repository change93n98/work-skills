"""Skill-neutral V0.1 review queue. Observations are evidence, never edit requests."""
import hashlib
import json
from pathlib import Path


def fingerprint(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                     separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def review_queue(skill, observations):
    """Aggregate by problem and input. Keep every occurrence but only recommend three."""
    issues = {}
    for item in observations:
        key = {field: item[field] for field in ('check', 'subject', 'scope')}
        uid = fingerprint([skill, key])[:20]
        issue = issues.setdefault(uid, dict(id=uid, **key, state='needs_review', evidence=[]))
        issue['evidence'].append(item['evidence'])
    for issue in issues.values():
        issue['evidence'].sort(key=lambda e: (-e['priority'], e['input_id']))
        issue['priority'] = issue['evidence'][0]['priority']
    ranked = sorted(issues.values(), key=lambda issue: (-issue['priority'], issue['id']))
    return dict(schema='skill-findings/0.1', skill=skill, findings=ranked,
                recommended=[issue['id'] for issue in ranked[:3]])


def save_result(result, output):
    """A replay is idempotent. Never replace mismatched data, including source files."""
    path = Path(output)
    data = (json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open('xb') as stream:
            stream.write(data)
    except FileExistsError:
        if path.read_bytes() != data:
            raise ValueError(f'{path} already exists with different content, use another output')
