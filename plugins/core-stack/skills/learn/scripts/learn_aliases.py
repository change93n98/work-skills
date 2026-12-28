"""Exact, operator-declared, source-local manual aliases. No fuzzy merging of evidence."""
from collections import defaultdict
from pathlib import Path
import json
import copy

CONFIG=Path.home()/'.codex/kb-search/automation.json'


def aliases(path=None):
    path=Path(path or CONFIG)
    data=json.loads(path.read_text(encoding='utf-8-sig')) if path.is_file() else {}
    mapping=data.get('manual_aliases',{})
    if not isinstance(mapping,dict):
        raise ValueError('invalid manual aliases')
    for source,table in mapping.items():
        if not isinstance(table,dict) or not source:
            raise ValueError('invalid alias table')
        for old,new in table.items():
            if not isinstance(new,str) or not old or not new.strip() or new in table:
                raise ValueError('aliases must point directly to a canonical manual')
    return mapping


def normalize(events,table):
    if not table:
        return events
    result=copy.deepcopy(events)
    for event in result:
        for ref in event.get('refs',[]):
            old=ref.get('manual')
            canonical=table.get(ref.get('source'),{}).get(old)
            if canonical and canonical!=old:
                ref['original_manual']=old
                ref['manual']=canonical
    return result


def canonical(events,table,review):
    """Map scope IDs using the same classifier, preserving the raw receipts and citations."""
    if not table:
        return {}
    old,_=review.classify(events)
    new,_=review.classify(normalize(events,table))
    def key(issue):
        return (issue['kind'],issue['topic'].casefold(),tuple(issue['sources']),issue['version_filter'],
                tuple(sorted({o.get('scope','') for o in issue['origins']})))
    remap={}
    for a in old:
        if a['kind']!='conflict':
            continue
        refs={review.uid(r) for r in normalize([{'refs':a['refs']}],table)[0]['refs']}
        matches=[b['id'] for b in new if key(a)==key(b) and refs<={review.uid(v) for v in b['refs']}]
        if len(matches)==1 and matches[0]!=a['id']:
            remap[a['id']]=matches[0]
    return remap


def consolidate(db,table,review):
    """Build a reversible queue view, counting a sample once across duplicate occurrences."""
    remap={}
    if table:
        for task, in db.execute("""SELECT DISTINCT o.task FROM occurrences o
                              JOIN proposals p USING(id) WHERE p.kind='conflict'"""):
            events=[json.loads(r[0]) for r in db.execute(
                'SELECT data FROM observations WHERE task=? ORDER BY signature',(task,))]
            remap.update(canonical(events,table,review))
    rows={}
    members=defaultdict(set)
    tasks=defaultdict(set)
    samples=defaultdict(set)
    query="""SELECT p.*,o.task,s.sample,r.ended FROM proposals p JOIN occurrences o USING(id)
             LEFT JOIN samples s ON s.task=o.task AND s.id=p.id
             LEFT JOIN reviews r ON r.task=o.task ORDER BY r.ended,o.task"""
    for entry in db.execute(query):
        raw=entry['id']
        uid=remap.get(raw,raw)
        row=rows.setdefault(uid,dict(id=uid,topic=entry['topic'],kind=entry['kind'],
                                    status=entry['status'],first_task=entry['task']))
        if entry['status']=='pending':
            row['status']='pending'
        row['last_task']=entry['task']
        members[uid].add(raw)
        tasks[uid].add(entry["task"])
        if entry['sample']:
            samples[uid].add(entry['sample'])
    for uid,row in rows.items():
        row.update(tasks=len(tasks[uid]),distinct_inputs=len(samples[uid]))
        if members[uid]!={uid}:
            row['source_ids']=sorted(members[uid])
    return sorted(rows.values(),key=lambda r:(r['kind'],r['topic'],r['id']))
