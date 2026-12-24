"""Prepare a local knowledge review, then validate explicit reviewer decisions. Python 3.10+."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re


def require(test, message):
    if not test:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def fingerprint(value):
    return digest(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode('utf8'))


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), 'duplicate JSON object key')
    return result


def read(path):
    data = json.loads(Path(path).read_text(encoding='utf-8-sig'), object_pairs_hook=unique)
    require(isinstance(data, dict), f'{path}: expected object')
    fingerprint(data)  # reject non-finite numbers
    return data


def text(value):
    return isinstance(value, str) and bool(value.strip())


def validate(data):
    require(text(data.get('skill')), 'skill is required')
    require(data.get('complete') is True and not data.get('errors'), 'incomplete input')
    require(data.get('schema') == 'skill-findings/0.1', 'expected skill-findings/0.1')
    rows = data['findings']
    require(isinstance(rows, list) and isinstance(data.get('inputs', {}), dict), 'invalid findings or inputs')
    if 'issues' in data.get('stats', {}):
        require(len(rows) == data['stats']['issues'], 'inconsistent issue count')
    seen = set()
    for row in rows:
        uid = row['id']
        require(text(uid) and uid not in seen, f'invalid or duplicate id {uid}')
        seen.add(uid)
        require(text(row['subject']) and text(row['check']), f'{uid}: missing subject/check')
        require(isinstance(row['evidence'], list) and row['evidence'], f'{uid}: missing evidence')
        for item in row['evidence']:
            require(isinstance(item, dict) and item, f'{uid}: expected evidence object')
            if 'input_id' in item:
                require(item['input_id'] in data.get('inputs', {}), f'{uid}: unknown input')
    return seen


def documents(roots, sources):
    """Only explicit roots and files. Never follow paths found in a report."""
    files = set()
    for source in sources:
        require(source.is_file(), f'unavailable source: {source}')
        files.add(source.resolve())
    for root in roots:
        root = root.resolve()
        require(root.is_dir(), f'unavailable knowledge root: {root}')
        def fail(error):
            raise error
        for folder, dirs, names in os.walk(root, onerror=fail):
            base = Path(folder)
            dirs[:] = [s for s in dirs if not s.startswith('.') and s not in ('node_modules', 'tools')
                       and not (base/s).is_symlink() and not getattr(base/s, 'is_junction', lambda: False)()]
            for name in names:
                if name.startswith('.') or not name.lower().endswith('.md'):
                    continue
                path = base / name
                if path.is_file() and path.resolve().is_relative_to(root):
                    files.add(path.resolve())
    for path in sorted(files):
        raw = path.read_bytes()
        body = raw.decode('utf-8-sig')
        header = body.split('---', 2)[1] if body.startswith('---') and body.count('---') >= 2 else ''
        meta = {k: v.strip().strip('"') for k,v in re.findall(r'^(title|source|version):[ \t]*(.+)$', header, re.M)}
        yield path, dict(sha256=digest(raw), **meta), body


def prepare(data, queries, roots=(), sources=(), limit=3):
    ids = validate(data)
    require(not (queries.keys() - ids), 'queries contain unrelated IDs')
    require(type(limit) is int and 1 <= limit <= 20, 'limit must be 1..20')
    cases = {}
    terms = {}
    for row in data['findings']:
        uid = row['id']
        words = queries.get(uid, [row['subject']])
        require(isinstance(words, list) and words and all(text(w) for w in words), f'{uid}: bad queries')
        cases[uid] = dict(finding=row, matches={word: [] for word in words})
        for w in dict.fromkeys(words):
            terms.setdefault(w, []).append(uid)
    count = 0
    indexed = {}
    for path, meta, body in documents(roots, sources):
        count += 1
        folded = body.casefold()
        lines = None
        for word, owners in terms.items():
            if word.casefold() not in folded:
                continue
            if lines is None:
                lines = body.splitlines()
            for n, line in enumerate(lines, 1):
                start = line.casefold().find(word.casefold())
                if start < 0:
                    continue
                for uid in owners:
                    hits = cases[uid]['matches'][word]
                    if len(hits) < limit:
                        indexed[str(path)] = meta
                        hits.append(dict(path=str(path), line=n,
                                         excerpt=line[max(0,start-60):start+140].strip()))
                break  # one excerpt per document per term
    return dict(schema='skill-review/0.2', skill=data['skill'], batch=fingerprint(data),
                document_count=count, documents=indexed, cases=cases, inputs=data.get('inputs', {}))


def check_files(packet):
    """Optional explicit trust step for a locally generated packet."""
    for path, meta in packet['documents'].items():
        require(digest(Path(path).read_bytes()) == meta['sha256'], f'stale document: {path}')
    for key, item in packet['inputs'].items():
        if re.fullmatch('[0-9a-f]{64}', key) and item.get('paths'):
            require(digest(Path(item['paths'][0]).read_bytes()) == key, f'stale input: {key}')


STATES = ('supported', 'partial', 'needs_evidence', 'no_change', 'conflict')


def finish(packet, review):
    require(packet['schema'] == 'skill-review/0.2', 'invalid packet')
    require(review['packet'] == fingerprint(packet), 'packet changed, review again')
    cases = packet['cases']
    decisions = review['decisions']
    require(isinstance(decisions, dict) and decisions.keys() == cases.keys(),
            'supply exactly one decision for every finding')
    for uid, dec in decisions.items():
        require(isinstance(dec, dict) and dec['status'] in STATES and all(text(dec[k]) for k in ('basis', 'limit', 'next')),
                f'{uid}: missing decision, evidence, limits or next action')
        hits = cases[uid]['matches']
        require(isinstance(dec['references'], list), f'{uid}: references must be a list')
        for ref in dec['references']:
            require(isinstance(ref, list) and len(ref)==2, f'{uid}: bad reference')
            word, index = ref
            require(word in hits and type(index) is int and 0 <= index < len(hits[word]),
                    f'{uid}: invalid reference')
        if dec['status'] in ('supported', 'conflict', 'partial'):
            require(dec['references'], f'{uid}: cite checked evidence or leave unresolved')
    proposals = review['proposals']
    require(isinstance(proposals, list) and len(proposals) <= 3, 'retro allows up to three proposals')
    for p in proposals:
        require(isinstance(p['ids'], list) and p['ids'] and set(p['ids']) <= cases.keys(), 'proposal lacks valid evidence')
        require(all(decisions[uid]['status'] != 'no_change' for uid in p['ids']), 'proposal targets no_change')
        require(all(text(p[k]) for k in ('impact','evidence','target','action','reason','test')),
                'proposal requires impact, evidence, target, action, rationale and test')
    return dict(schema='skill-decisions/0.2', skill=packet['skill'], batch=packet['batch'],
                mode='propose_only', counts=dict(Counter(d['status'] for d in decisions.values())),
                **{k: review[k] for k in ('packet','decisions','proposals')})


def render(packet, result):
    lines = [f"# {packet['skill']} · V0.2 复核", '', '仅供审阅，未执行改动。', '',
             ' · '.join(f'{s} {n}' for s,n in result['counts'].items()) or 'NO_CHANGE', '']
    for number, (uid, case) in enumerate(packet['cases'].items(), 1):
        dec = result['decisions'][uid]
        title = dec.get('title') or case['finding']['subject']
        lines.extend([f"## {number}. {title}",'',f"{dec['status']} · {uid}",'',
                      dec['basis'],'',dec['limit'],'',dec['next'],''])
        for word,index in dec['references']:
            hit = case['matches'][word][index]
            path = Path(hit['path'])
            doc = packet['documents'][str(path)]
            item = f"- [{path.name} L{hit['line']}]({path.as_posix().replace(' ', '%20')})"
            if str(doc.get('source','')).startswith(('https://','http://')):
                item += f" · [原文 {doc.get('version','')}]({doc['source']})"
            lines.append(item)
        lines.append('')
    lines += ['## Retro 改进提案','']
    if not result['proposals']:
        lines.append('NO_CHANGE')
    for i,p in enumerate(result['proposals'], 1):
        lines += [f"### {i}. {p['impact']}",'',p['evidence'],'',f"目标 `{p['target']}`",'',
                  p['action'],'',p['reason'],'',p['test'],'','依据 ' + ', '.join(p['ids']),'']
    return '\n'.join(lines)+'\n'


def write(path, content):
    data = (content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, indent=2)+'\n').encode('utf8')
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open('xb') as out:
            out.write(data)
    except FileExistsError:
        require(path.read_bytes() == data, f'choose a new output: {path}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='mode', required=True)
    prep = sub.add_parser('prepare')
    prep.add_argument('findings', type=Path)
    prep.add_argument('--queries', type=Path)
    prep.add_argument('--knowledge', type=Path, action='append', default=[])
    prep.add_argument('--source', type=Path, action='append', default=[])
    prep.add_argument('--limit', type=int, default=3)
    prep.add_argument('--policy', type=Path, help='Explicitly selected, validated review policy')
    prep.add_argument('--objective')
    prep.add_argument('--scope')
    done = sub.add_parser('finish')
    done.add_argument('packet', type=Path)
    done.add_argument('decisions', type=Path)
    done.add_argument('--verify-files', action='store_true', help='Recheck paths from your trusted local packet')
    for child in (prep, done):
        child.add_argument('--out', type=Path, required=True)
    a = parser.parse_args()
    try:
        if a.mode == 'prepare':
            data=read(a.findings)
            ranking=None
            if a.policy:
                profile=read(a.policy)
                if profile.get('schema')=='review-value-evaluation/0.6':
                    from utility import prioritize
                else:
                    from policy import prioritize
                ranking=prioritize(data,profile,a.objective,a.scope)
            else:
                require(not a.scope and not a.objective,'scope and objective require --policy')
            packet = prepare(data, read(a.queries) if a.queries else {}, a.knowledge, a.source, a.limit)
            if ranking:
                packet['ranking']=ranking
                packet['cases']={uid:packet['cases'][uid] for uid in ranking['order']}
            template = dict(packet=fingerprint(packet), decisions={uid:dict(status='',basis='',limit='',next='',references=[])
                             for uid in packet['cases']}, proposals=[])
            write(a.out/'packet.json', packet)
            write(a.out/'template.json', template)
            print(len(packet['cases']), 'cases,',packet['document_count'],'documents. Review all cases before finish.')
        else:
            packet = read(a.packet)
            if a.verify_files:
                check_files(packet)
            result = finish(packet, read(a.decisions))
            md = render(packet, result)
            write(a.out/'review.json', result)
            write(a.out/'retro.md', md)
            print(result['counts'], len(result['proposals']), 'proposals. No changes applied.')
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
