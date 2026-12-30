"""Reviewed local vocabulary for connecting cases, subjects and evidence.

Only non-sensitive selectors from previously approved configuration are used.
A match is a reading suggestion. It cannot authorize a publication.
"""
from pathlib import Path
import re
from urllib.parse import urlsplit

from learn_input import label, phrase, read_data, require, rsi
from kb_catalog import normalize, valid_url

DEFAULT = Path.home()/'.codex/kb-search/learn-map.json'
ROLES = {'topic', 'case', 'reference', 'review'}
STATES = {'reference', 'example', 'verified', 'pending', 'conflict', 'retired'}


def validate(mapping):
    require(isinstance(mapping, dict) and set(mapping) == {'schema','space_id','nodes'}
            and mapping['schema'] == 'learn-map/1' and isinstance(mapping['space_id'], str)
            and mapping['space_id'].isdigit(), 'invalid map or space')
    nodes = mapping['nodes']
    require(isinstance(nodes, dict) and 0 < len(nodes) <= 5000, 'invalid map size')
    urls = set()
    for key, node in nodes.items():
        label(key)
        require(isinstance(node, dict) and set(node) == {'role','label','url','terms','topics','state'}
                and node['role'] in ROLES and node['state'] in STATES, 'invalid map node')
        phrase(node['label'], 96)
        url = node['url']
        require(valid_url(url) and url not in urls, 'invalid or duplicate wiki URL')
        urls.add(url)
        terms = node['terms']
        require(isinstance(terms, list) and len(terms) <= 64
                and all(2 <= len(normalize(phrase(t, 80))) for t in terms), 'invalid map vocabulary')
        refs = node['topics']
        require(isinstance(refs, list) and len(refs) == len(set(refs))
                and all(t in nodes and nodes[t]['role'] == 'topic' for t in refs)
                and (not refs) == (node['role']=='topic'), 'invalid topic relationships')
        require((node['role']!='topic' or node['state']=='reference')
                and (node['role']!='reference' or node['state']=='reference'), 'invalid reference status')
    require(len({urlsplit(url).netloc for url in urls}) == 1,'mixed wiki tenants')
    return nodes


def load(path):
    mapping, _ = read_data(str(path))
    validate(mapping)
    return mapping


def matches(text, term):
    needle = normalize(term)
    left = r'(?<![a-z0-9])' if re.match('[a-z0-9]', needle) else ''
    right = r'(?![a-z0-9])' if re.search('[a-z0-9]$', needle) else ''
    return bool(re.search(left + re.escape(needle) + right, text))


def suggestions(nodes, item):
    """Route by subject and scope, never by producer alone or a task identifier."""
    title, context = normalize(item['title']), normalize(item['basis'])
    ranked = []
    for key,node in nodes.items():
        if node['state']=='retired':
            continue
        hit = [t for t in node['terms'] if matches(title,t) or matches(context,t)]
        if hit:
            score = sum(3 if matches(title,t) else 1 for t in hit)
            ranked.append((-score,key,hit))
    ranked.sort()
    subjects = {k for _,k,_ in ranked if nodes[k]['role']=='topic'}
    # An unambiguous specific case can suggest its owner. A shared case
    # requires a direct subject match to avoid accidental fan-out.
    if not subjects:
        owners={nodes[k]['topics'][0] for _,k,_ in ranked if nodes[k]['role']=='case'
                and len(nodes[k]['topics'])==1 and nodes[k]['state'] in ('example','verified')}
        if len(owners)==1:
            subjects=owners
    if not subjects:
        return dict(status='unmatched',topics=[],related=[])
    if len(subjects)>3:
        return dict(status='ambiguous',topics=[],related=[],candidates=sorted(subjects))
    def summary(key):
        n=nodes[key]
        return dict(key=key, **{k:n[k] for k in ('label','url','role','state')})
    topics=[]
    related=[]
    hits = {k:t for _,k,t in ranked}
    for key in sorted(subjects):
        topics.append(dict(summary(key),terms=hits.get(key,[])))
    for _,key,terms in ranked:
        n=nodes[key]
        if n['role']!='topic' and subjects.intersection(n['topics']):
            related.append(dict(summary(key),terms=terms))
    review_only=(item.get('controlled_only') or item['kind'] in ('gap','conflict') or
                 item.get('archive',{}).get('status') in ('retired','pending','conflict'))
    return dict(status='review_only' if review_only else 'proposed', topics=topics,related=related[:10])


def attach(result, mapping):
    nodes=validate(mapping)
    result['map']={'space_id':mapping['space_id'],'fingerprint':rsi.fingerprint(mapping)}
    for item in result['knowledge']:
        item['relations']=suggestions(nodes,item)
    result['counts']['routed']=sum(p['relations']['status']=='proposed' for p in result['knowledge'])
    result['counts']['topics']=len({t['key'] for p in result['knowledge']
                                    if p['relations']['status']=='proposed' for t in p['relations']['topics']})


def render(plan,escape):
    status={'unmatched':'没有可靠的主题匹配','ambiguous':'同时命中太多主题，保留人工分流',
            'proposed':'建议双向关联，待审核','review_only':'仅供复核，不能提升为已验证方法'}[plan['status']]
    lines=['- **专题分流**　'+status]
    for node in plan['topics']+plan['related']:
        role={'topic':'技术专题','reference':'资料依据','case':'关联案例','review':'复盘'}[node['role']]
        state={'reference':'参考','example':'案例','pending':'待验证','conflict':'冲突',
               'verified':'已核验范围内','retired':'已失效'}[node['state']]
        why='、'.join(escape(t) for t in node['terms']) or '案例归属'
        lines.append(f"  - {role} · [{escape(node['label'])}]({node['url']}) · {state} · {why}")
    return lines
