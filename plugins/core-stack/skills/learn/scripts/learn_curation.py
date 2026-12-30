"""Local, explainable routing. No write access or system-specific vocabulary is needed."""
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
import time
from urllib.parse import urlsplit
import re

import kb_catalog as catalog
from learn_input import label, phrase, read_data, readonly, require, rsi

DEFAULT = Path.home()/'.codex/kb-search/learn-policy.json'
BUCKETS = {'fix','method','optimization'}
LABELS = dict(create='新增', supplement='补充原页', reuse='复用', review='人工复核')
ROUTES = dict(fix='故障与排查',method='实践方法',optimization='优化案例',
              pending='待验证',conflict='冲突')


def policy(path):
    data=read_data(str(path))[0]
    validate(data)
    return data


def validate(data):
    require(isinstance(data,dict) and set(data)=={'schema','space_id','concepts','routes','steps'}
            and data['schema']=='learn-policy/1' and isinstance(data['space_id'],str)
            and data['space_id'].isdigit(),'bad classification policy')
    for block in ('concepts','routes','steps'):
        rules=data[block]
        require(isinstance(rules,dict) and len(rules)<=256,'invalid rule set')
        for key,r in rules.items():
            label(key)
            if block=='concepts':
                require(isinstance(r,list) and 0<len(r)<=48
                        and all(len(phrase(t,80))>=2 for t in r),'invalid vocabulary')
                continue
            require(isinstance(r,dict) and phrase(r['title'],96),'invalid category title')
            if block=='routes':
                require(set(r)=={'title','all','bucket','combine'} and r['bucket'] in BUCKETS
                        and type(r['combine']) is bool and isinstance(r['all'],list)
                        and 2<=len(r['all'])==len(set(r['all']))<=12
                        and set(r['all'])<=data['concepts'].keys(),'invalid concept rule')
            else:
                require(set(r)=={'title','aliases'} and isinstance(r['aliases'],list)
                        and 0<len(r['aliases'])<=64 and all(phrase(t,100) for t in r['aliases']),
                        'invalid step aliases')


def case_index(src,routing):
    """Use the selected authenticated inventory. Never follow links in a candidate."""
    import kb_space
    from kb_backup_index import InvalidTag
    space=str(routing['space_id'])
    try:
        vault=kb_space.store(src)
        release=vault.choose()
        require(release['tip']==vault.choose('latest')['tip'],'selected inventory is historical')
        origin=kb_space.binding(src)
        require(origin['space_id']==space and release['origin']==origin,'unbound case inventory')
        pages=kb_space.inventory(vault,release)
    except InvalidTag as error:
        raise ValueError('cannot authenticate case inventory') from error
    parents={}
    for category in sorted(BUCKETS):
        url=routing['parents'][category]
        node=pages.get(url.rsplit('/',1)[-1])
        require(node and node['url']==url and node['kind']=='docx' and node['node'] not in parents,
                'missing or ambiguous case folder')
        parents[node['node']]=category
    rows=[]
    for key,p in sorted(pages.items()):
        if p['kind']!='docx' or key in parents:
            continue
        parent=p['parent']
        while parent and parent not in parents:
            parent=pages[parent]['parent']
        if parent:
            rows.append(dict(title=p['title'],url=p['url'],revision=p['revision'],
                             bucket=parents[parent],version=p.get('version') or ''))
    return dict(schema='learn-catalog/1',space_id=space,seq=release['seq'],pages=rows)


def check_index(index,space):
    require(index.get('schema')=='learn-catalog/1' and index['space_id']==space
            and type(index['seq']) is int and index['seq']>0 and isinstance(index['pages'],list),
            'unconfirmed case index')
    seen=set()
    for p in index['pages']:
        require(set(p)=={'title','url','revision','bucket','version'} and p['bucket'] in BUCKETS
                and catalog.valid_url(p['url']) and p['url'] not in seen and phrase(p['title'])
                and isinstance(p['revision'],str) and p['revision'].isdigit()
                and isinstance(p['version'],str),'invalid case record')
        seen.add(p['url'])
    require(len({urlsplit(u).hostname for u in seen})<=1,'mixed case collections')


def tags(text,cfg):
    """Count disjoint spans only. A compound phrase is not two independent signals."""
    text=catalog.normalize(text)
    spans=[]
    for key,terms in cfg['concepts'].items():
        for term in terms:
            word=catalog.normalize(term)
            left=r'(?<![a-z0-9])' if re.match('[a-z0-9]',word) else ''
            right=r'(?![a-z0-9])' if re.search('[a-z0-9]$',word) else ''
            for hit in re.finditer(left+re.escape(word)+right,text):
                spans.append((-len(word),hit.start(),key))
    used=set()
    found=set()
    for size,start,key in sorted(spans):
        area=range(start,start-size)
        if used.isdisjoint(area):
            found.add(key)
            used.update(area)
    return found


def classify(item,cfg):
    """Require a conjunction of concepts. Do not decide ties by file order."""
    title=tags(item['title'],cfg)
    observation=tags(item['basis'],cfg)
    action=tags(item.get('action',''),cfg)
    choices=[]
    for key,rule in cfg['routes'].items():
        needed=set(rule['all'])
        if needed<=title|observation|action and (needed&title or
                (needed&observation and needed&action)):
            choices.append(((len(needed&title),len(needed)),key))
    if not choices:
        return None
    winners=[key for score,key in choices if score==max(c[0] for c in choices)]
    return winners[0] if len(winners)==1 else 'ambiguous'


def claim(item):
    # Keep numeric signs, measurement units, versions and limitations in the key.
    return rsi.fingerprint([catalog.normalize(item.get(k,'')) for k in
                            ('kind','title','basis','action','test','limit','version')])


def record(db,space,rows,pin,*,undo=False,supplement=False):
    rows=list(rows)
    db.execute("""CREATE TABLE IF NOT EXISTS curated(
        space TEXT, claim TEXT, item TEXT, url TEXT, revision TEXT, pin TEXT, active INTEGER,
        PRIMARY KEY(space,claim,item,pin))""")
    for r in rows:
        if undo:
            db.execute('UPDATE curated SET active=0 WHERE space=? AND pin=? AND item=?',
                       (space,pin,r['item']))
        else:
            db.execute('INSERT OR REPLACE INTO curated VALUES(?,?,?,?,?,?,1)',
                       (space,r['claim'],r['item'],r['url'],r['revision'],pin))
    if supplement:
        # One addressable unit per page per publication, not one credit per claim.
        db.execute("""CREATE TABLE IF NOT EXISTS supplements(
            space TEXT,item TEXT,pin TEXT,url TEXT,revision TEXT,updated INTEGER,active INTEGER,
            PRIMARY KEY(space,pin,url))""")
        grouped=defaultdict(list)
        for row in rows:
            grouped[(row['url'],row['revision'])].append(row['item'])
        for (url,revision),members in grouped.items():
            uid=members[0] if len(members)==1 else rsi.fingerprint(['learn-group/1',sorted(members)])[:24]
            if undo:
                db.execute('UPDATE supplements SET active=0 WHERE space=? AND pin=? AND url=?',
                           (space,pin,url))
            else:
                db.execute('INSERT OR IGNORE INTO supplements VALUES(?,?,?,?,?,?,1)',
                           (space,uid,pin,url,revision,int(time.time())))


def receipts(state,space):
    path=state/'learn/archive.sqlite3'
    if not path.is_file():
        return {}
    with closing(readonly(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='curated'").fetchone():
            return {}
        return {key:(url,rev) for key,url,rev in db.execute(
            'SELECT claim,url,revision FROM curated WHERE active=1 AND space=? ORDER BY rowid',(space,))}


def provenance(result,rows):
    modes={x['task']:((x.get('replay') or x.get('attachment') or {}).get('mode','session'),
                      x.get('revision','')) for x in result['tasks']}
    return tuple(sorted({modes.get(t,('unknown','')) for x in rows for t in x['tasks']}))


def consolidate_skills(result,cfg):
    """Join reviewed step aliases within one producer, priority and revision only."""
    buckets=defaultdict(list)
    items=result['skills']+result['deferred']
    for p in items:
        step=catalog.normalize(p['target'].rsplit(' / ',1)[-1])
        matches=[k for k,r in cfg['steps'].items()
                 if step in {catalog.normalize(a) for a in r['aliases']}]
        mode=provenance(result,[p])
        shared=len(matches)==1 and len(mode)==1 and p['kind'] in ('manual','retry','failure','correction')
        buckets[(p['skill'],p['priority'],mode,p.get('version',''),matches[0] if shared else None,
                 None if shared else p['id'])].append(p)
    final=[]
    for key,group in buckets.items():
        if len(group)==1:
            final.append(group[0])
            continue
        group.sort(key=lambda x:x['id'])
        name=cfg['steps'][key[-2]]['title']
        rec=dict(group[0],title=name,target=key[0]+' / '+name,kind='combined',
                 id=rsi.fingerprint(['learn-step/1',key[0],key[-2],[r['id'] for r in group]])[:24])
        for field in ('basis','action','test','limit'):
            rec[field]=' / '.join(dict.fromkeys(r[field] for r in group))
        for field in ('tasks','evidence'):
            rec[field]=sorted({s for r in group for s in r[field]})
        rec['members']=[{k:r[k] for k in ('id','tasks','title','target','test')} for r in group]
        final.append(rec)
    result['skills'],result['deferred']=final[:3],final[3:]
    result['counts'].update(skill_inputs=len(items),skills=min(3,len(final)),
                            deferred=max(0,len(final)-3),merged_skills=len(items)-len(final))


def consolidate(result,cfg,index,known):
    validate(cfg)
    if 'map' in result:
        require(result['map']['space_id']==cfg['space_id'],'skill map and policy mismatch')
    consolidate_skills(result,cfg)
    if result['only']=='skill':
        return
    if index is not None:
        check_index(index,cfg['space_id'])
    pages={} if index is None else {p['url']:p for p in index['pages']}
    by_title=defaultdict(list)
    concepts=defaultdict(list)
    for page in pages.values():
        by_title[catalog.normalize(page['title'])].append(page)
        found=tags(page['title'],cfg)
        for key,rule in cfg['routes'].items():
            if set(rule['all'])<=found:
                concepts[key].append(page)
    groups=defaultdict(list)
    for p in result['knowledge']:
        category=classify(p,cfg)
        rule=cfg['routes'].get(category)
        bucket=rule['bucket'] if rule else p['category']
        key=claim(p)
        archived=p.get('archive',{})
        previous=known.get(key)
        if archived:
            previous=(archived['url'],archived['revision'])
        page=None
        candidates=[]
        if p['category'] not in BUCKETS or p.get('controlled_only') or archived.get('status') in ('pending','conflict','retired'):
            action,reason='review','evidence_boundary'
            bucket=p['category']
        elif index is None:
            action,reason='review','catalog_unavailable'
        elif previous:
            page=pages.get(previous[0])
            if page and page['revision']==str(previous[1]) and page['bucket']==bucket:
                action,reason='reuse','same_claim_revision'
            else:
                action,reason='review','archived_revision_changed'
        elif category=='ambiguous':
            action,reason='review','ambiguous_route'
        else:
            exact=by_title[catalog.normalize(p['title'])]
            candidates=exact or concepts.get(category,[])
            if len(candidates)>1:
                action,reason='review','ambiguous_pages'
            elif candidates:
                page=candidates[0]
                if page['bucket']!=bucket or page['version']!=p.get('version',''):
                    action,reason='review','scope_mismatch'
                else:
                    action,reason='supplement','matching_title' if exact else 'matching_concepts'
            else:
                action,reason='create','no_matching_case'
        source=provenance(result,[p])
        merge=bool(rule and rule['combine']) and len(source)==1 and p['kind']=='method'
        unit=('group',category) if merge else ('claim',key)
        if action in ('review','reuse'):
            unit=('claim',key)
        identity=(unit,bucket,action,page['url'] if page else None,p.get('version',''),source)
        detail=dict(action=action,reason=reason,bucket=bucket,claim=key,
                    rule=category,matched=rule['all'] if rule else [])
        if page:
            detail['page']=page
        elif candidates:
            detail['candidates']=candidates
        p['curation']=detail
        groups[identity].append(p)
    actions=[]
    for key,items in groups.items():
        items.sort(key=lambda x:x['id'])
        base=items[0]
        c=base['curation']
        rule=cfg['routes'].get(c['rule'])
        ids=[x['id'] for x in items]
        uid=ids[0] if len(ids)==1 else rsi.fingerprint(['learn-group/1',ids])[:24]
        actions.append(dict(id=uid,action=c['action'],reason=c['reason'],bucket=c['bucket'],
                            title=rule['title'] if rule and len(items)>1 else base['title'],
                            members=ids,tasks=sorted({k for p in items for k in p['tasks']}),
                            page=c.get('page'),claims=[dict(item=p['id'],claim=claim(p)) for p in items]))
        for item in items:
            item['curation']['group']=uid
    tally=Counter(a['action'] for a in actions)
    result['curation']=dict(schema='learn-curation/1',space_id=cfg['space_id'],
                             fingerprint=rsi.fingerprint(cfg),snapshot=index['seq'] if index else None,
                             actions=actions)
    result['counts'].update(knowledge_actions=tally['create']+tally['supplement'],
                            merged_knowledge=len(result['knowledge'])-len(actions),
                            **{name:tally[name] for name in LABELS})


def render(result,escape):
    obj=result.get('curation')
    if not obj or not obj['actions']:
        return []
    rows=['','## 归档计划','',
          '每组保留原始提案、反例与任务。仅做本地建议，发布前核实目标和修订。','']
    why={'evidence_boundary':'证据状态不允许推广','catalog_unavailable':'缺少已核实目录',
         'same_claim_revision':'同一经验已归档，修订一致','archived_revision_changed':'原文缺失或版本已变',
         'ambiguous_route':'命中多个同等类别','ambiguous_pages':'多篇候选需消歧',
         'scope_mismatch':'目录或适用版本不一致','matching_title':'已有同名页面',
         'matching_concepts':'旧文覆盖核心概念，检查新增依据','no_matching_case':'指定范围未找到同类案例'}
    c=result['counts']
    rows.append(f"新增 {c['create']} 页，补充 {c['supplement']} 页，复用 {c['reuse']} 组，人工复核 {c['review']} 组。")
    if not c['knowledge_actions'] and not c['review']:
        rows.append('NO_CHANGE · 本批没有新的知识写入。')
    rows.append('')
    for item in obj['actions']:
        where=ROUTES[item['bucket']]
        if item['page']:
            p=item['page']
            where+=f" · [{escape(p['title'])}]({p['url']}) · r{p['revision']}"
        rows+=['- '+LABELS[item['action']]+' · '+escape(item['title'])+' · '+where,
               '  - '+item['id']+' · '+', '.join(item['tasks'])+' · '+why[item['reason']]]
    return rows
