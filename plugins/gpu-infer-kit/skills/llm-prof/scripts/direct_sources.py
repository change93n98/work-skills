"""Conservative native evidence lookup shared by two isolated proposals."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from prof_analyze_perfetto import run_perfetto_query


def direct_sources(tp, index, events, allowed_launches, blocked=()):
    """Return nested CPU ops only for uncontested same-thread launches."""
    by_thread = defaultdict(list)
    evidence = {}
    for event in events:
        link = index.links[event['id']]
        ids = link['candidates']
        if (link['basis'] != 'flow+correlation' or len(ids) != 1 or link['possible'] != ids):
            continue
        rid = next(iter(ids))
        runtime = index.runtimes[rid]
        tid = runtime.get('host_thread')
        if (rid in blocked or tid is None or runtime['name'] not in allowed_launches
                or runtime['dur'] <= 0 or runtime['ts'] > event['ts']):
            continue
        by_thread[tid].append((runtime['ts'], event['id']))
        evidence[event['id']] = dict(launch=rid, scopes=[])
    if not evidence:
        return {}
    for group in by_thread.values():
        group.sort()
    sql="SELECT s.id,s.name,s.ts,s.dur,tt.utid AS host_thread FROM slice s JOIN thread_track tt ON tt.id=s.track_id WHERE s.category='cpu_op' AND s.dur>0 ORDER BY s.dur,s.id"
    for op in run_perfetto_query(tp, sql):
        group = by_thread.get(op['host_thread'])
        if not group:
            continue
        end = op['ts'] + op['dur']
        lo = bisect_left(group, (op['ts'], -1))
        hi = bisect_right(group, (end, float('inf')))
        for ts, eid in group[lo:hi]:
            hit = evidence[eid]
            if ts + index.runtimes[hit['launch']]['dur'] <= end:
                hit['scopes'].append(op)
    result = {}
    for eid, hit in evidence.items():
        scopes = sorted(hit['scopes'], key=lambda op: op['dur'])
        if not scopes:
            continue
        if any(b['dur'] <= a['dur'] or b['ts'] > a['ts'] or
               a['ts'] + a['dur'] > b['ts'] + b['dur'] for a,b in zip(scopes, scopes[1:])):
            continue
        result[eid] = dict(launch=hit['launch'], ops=[s['name'] for s in scopes],
                           cpu_ids=[s['id'] for s in scopes])
    return result
