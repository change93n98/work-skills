"""Review, append and verify scoped Wiki links. Never rewrite an existing block."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from html import escape
from pathlib import Path
from xml.etree import ElementTree as ET
import argparse
import json
import os
import re
import sqlite3

from learn_input import label, phrase, read_data, require, rsi, readonly
import learn_archive as archive
import learn_map
import learn_curation
import kb_search as kb
import kb_space

STATE = Path.home()/'.codex/rsi-state'


def paragraph(nodes,row):
    # Construct from plain text. No arbitrary XML, arbitrary addresses or commands in a plan.
    prefix=escape(phrase(row['heading'],48))
    note=escape(phrase(row['note'],300))+'　' if row['note'] else ''
    links=[]
    for key in row['links']:
        n=nodes[key]
        links.append(f'<a href="{escape(n["url"],quote=True)}">{escape(n["label"])}</a>')
    return '<p><b>'+prefix+'</b>　'+note+' · '.join(links)+'</p>'


def validate_request(mapping,request):
    nodes=learn_map.validate(mapping)
    require(set(request)=={'schema','rows'} and request['schema']=='learn-links/1'
            and isinstance(request['rows'],list) and 0<len(request['rows'])<=100,'invalid link request')
    writers=set()
    for row in request['rows']:
        require(isinstance(row,dict) and set(row)=={'page','heading','note','links'}
                and isinstance(row['note'],str) and isinstance(row['links'],list)
                and 0<len(row['links'])<=20 and len(set(row['links']))==len(row['links']),
                'invalid paragraph')
        key=label(row['page'])
        require(key in nodes and key not in writers and nodes[key]['role']!='reference',
                'unknown, duplicate or protected page')
        writers.add(key)
        for other in row['links']:
            require(other in nodes and other!=key,'unknown or self link')
            t,a=(key,other) if nodes[key]['role']=='topic' else (other,key)
            require(nodes[t]['role']=='topic' and t in nodes[a]['topics']
                    and nodes[a]['state']!='retired','relation not in reviewed map')
            if nodes[a]['state'] in ('conflict','pending'):
                require(nodes[a]['role']=='review',
                        'unresolved material belongs in review only')
        paragraph(nodes,row)
    return nodes


def blocks(xml):
    require(not re.search(r'<!|<\?',xml),'invalid document markup')
    return list(ET.fromstring('<r>'+xml+'</r>'))


def signature(elements):
    return rsi.fingerprint([ET.tostring(el,encoding='unicode') for el in elements])


def shape(el):
    # The provider may normalize whitespace but not labels, hyperlinks or emphasis.
    return (el.tag, ' '.join((el.text or '').split()), ' '.join((el.tail or '').split()),
            el.get('href'), [shape(c) for c in el])


def inspect(wiki,url):
    node=wiki.node(url)
    info=wiki.call('docs','+fetch','--doc',node['obj_token'],'--doc-format','xml','--detail','with-ids')
    doc=info['document']
    require(doc['document_id']==node['obj_token'] and str(doc['revision_id']).isdigit()
            and not info.get('warnings') and not doc.get('tips'),'incomplete read-back')
    content=blocks(doc['content'])
    require(content and content[0].tag=='title','missing title')
    identity=dict(url=url,obj=node['obj_token'],parent=node.get('parent_node_token') or '',
                  title=node['title'])
    state=dict(identity=identity,revision=str(doc['revision_id']),digest=signature(content),length=len(content))
    return state,content


def guard(wiki):
    require(not os.environ.get('KB_REVIEW_OFFLINE'),'offline publication unavailable')
    info=wiki.call('wiki','+space-list','--page-all','--page-limit','0')
    require(any(str(x['space_id'])==wiki.sid and x.get('visibility')=='private'
                and x.get('open_sharing')=='closed' for x in info['spaces']),'private closed space required')


def read_set(wiki,nodes,keys):
    guard(wiki)
    with ThreadPoolExecutor(3) as pool:
        return dict(zip(keys,pool.map(lambda k:inspect(wiki,nodes[k]['url']),keys)))


def plan(wiki,mapping,request,bundle=None):
    nodes=validate_request(mapping,request)
    require(mapping['space_id']==wiki.sid,'wrong space')
    keys=sorted({key for row in request['rows'] for key in [row['page'],*row['links']]})
    pages=read_set(wiki,nodes,keys)
    draft=[]
    for row in request['rows']:
        key=row['page']
        _,body=pages[key]
        urls={a.get('href','').split('#')[0].split('?')[0] for el in body for a in el.iter('a')}
        cited={c.get('doc-id') for el in body for c in el.iter('cite') if c.get('type')=='doc'}
        new=[t for t in row['links'] if nodes[t]['url'] not in urls and pages[t][0]['identity']['obj'] not in cited]
        if new:
            edit=dict(row,links=new)
            draft.append(dict(edit,xml=paragraph(nodes,edit)))
    result=dict(schema='learn-link-plan/1',space_id=wiki.sid,map_sha=rsi.fingerprint(mapping),
                pages={k:v[0] for k,v in pages.items()},edits=draft)
    if bundle is not None:
        result['supplements']=supplements(result,bundle,nodes)
    return result


def supplements(doc,bundle,nodes):
    """Require the selected case and its reviewed revision. Links alone aren't new evidence."""
    c=bundle['curation']
    require(c['space_id']==doc['space_id'],'wrong supplement space')
    bindings={}
    for edit in doc['edits']:
        key=edit['page']
        if nodes[key]['role']!='case':
            continue
        target=nodes[key]['url']
        revision=doc['pages'][key]['revision']
        rows=[a for a in c['actions'] if a['action']=='supplement' and a['page']['url']==target]
        require(len(rows)==1 and rows[0]['page']['revision']==revision and edit['note'].strip(),
                'missing, changed or ambiguous supplement')
        members=[p for p in bundle['knowledge'] if p['id'] in rows[0]['members']]
        require(members and len(members)==len(rows[0]['members']) and
                all(not p.get('controlled_only') and p['kind'] in learn_curation.BUCKETS
                    and p['curation']['action']=='supplement' and p['curation']['page']['url']==target
                    for p in members),'invalid supplement members')
        bindings[key]=[dict(item=p['id'],claim=learn_curation.claim(p)) for p in members]
    require(bindings,'no applicable supplement')
    return dict(bundle=rsi.fingerprint(bundle),entries=bindings)


def check_plan(wiki,mapping,doc,pin):
    require(doc['schema']=='learn-link-plan/1' and rsi.fingerprint(doc)==pin and
            doc['space_id']==wiki.sid==mapping['space_id'] and
            doc['map_sha']==rsi.fingerprint(mapping),'unapproved plan or changed map')
    rows=[{k:v for k,v in edit.items() if k!='xml'} for edit in doc['edits']]
    nodes=validate_request(mapping,dict(schema='learn-links/1',rows=rows))
    for key,page in doc['pages'].items():
        require(nodes[key]['url']==page['identity']['url'],'changed endpoint')
    for edit in doc['edits']:
        require(all(k in doc['pages'] for k in [edit['page'],*edit['links']])
                and paragraph(nodes,edit)==edit['xml'],'unreviewed edit')
    return nodes


def update(wiki,before,edit,block=None,dry=False):
    args=['docs','+update','--doc',before['identity']['obj'],'--doc-format','xml',
          '--revision-id',before['revision']]
    if block is not None:
        require(re.fullmatch('[A-Za-z0-9_-]+',block),'invalid block id')
        args+=['--command','block_delete','--block-id',block]
    else:
        args+=['--command','append','--content',edit['xml']]
    if dry:
        wiki.call(*args,'--dry-run')
        return
    data=wiki.call(*args,timeout=90)
    require(data.get('result')=='success' and not data.get('warnings'),'uncertain write; verify before resuming')


def appended(before,current,content,edit):
    """Verify every previous block and the exact one appended by this plan."""
    if (current['identity']!=before['identity'] or int(current['revision'])<=int(before['revision'])
            or len(content)!=before['length']+1 or signature(content[:-1])!=before['digest']
            or shape(content[-1])!=shape(blocks(edit['xml'])[0])):
        return None
    return content[-1].get('id')


def journal(state):
    directory=state/'learn'
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    db=sqlite3.connect(directory/'links.sqlite3',timeout=15)
    db.execute('PRAGMA trusted_schema=OFF')
    db.execute('CREATE TABLE IF NOT EXISTS changes(pin TEXT, page TEXT, stage TEXT,'
               'revision TEXT, block TEXT, digest TEXT, PRIMARY KEY(pin,page))')
    return db


def receipt(db,pin,key,stage,cur,block):
    with db:
        db.execute('INSERT OR REPLACE INTO changes VALUES(?,?,?,?,?,?)',
                   (pin,key,stage,cur['revision'],block,cur['digest']))


def from_archive(mapping,request,pin,state,rules):
    """A verified, current, already-linked case may suggest a reciprocal reference."""
    ref=request.get('subjects',{})
    require(rsi.fingerprint(request)==pin and request['schema']==archive.TAG
            and request['status']=='verified' and request['source']==rules['source']
            and request['parent']==rules['parents'][request['category']]
            and request['space_id']==mapping['space_id']==str(rules['space_id'])
            and ref.get('map_sha')==rsi.fingerprint(mapping),'unverified archive or changed map')
    with closing(readonly(state/'learn/archive.sqlite3')) as db:
        db.row_factory=sqlite3.Row
        last=db.execute('SELECT * FROM journal WHERE item=? AND space=? ORDER BY rowid DESC LIMIT 1',
                        (request['item'],mapping['space_id'])).fetchone()
    require(last and last['pin']==pin and last['status']=='verified' and last['state']=='indexed'
            and last['parent']==request['parent'],'not the latest archived item')
    urls={a.get('href') for a in archive.xml_info(request['body'])[1].iter('a')}
    key='case-'+pin[:24]
    nodes=learn_map.validate(mapping).copy()
    require(key not in nodes and ref['targets'] and all(nodes[t]['role']=='topic'
            and nodes[t]['url']==url and url in urls for t,url in ref['targets'].items()),
            'missing forward reference')
    nodes[key]=dict(label=phrase(request['title'],96),role='case',state='verified',
                    terms=[],url=last['url'],topics=sorted(ref['targets']))
    draft=dict(schema='learn-links/1',rows=[dict(page=t,heading='相关实战',note='',links=[key])
                                           for t in sorted(ref['targets'])])
    return dict(mapping,nodes=nodes),draft,key,last['revision']


def apply(wiki,mapping,doc,pin,state,*,rollback=False,preflight=False,bundle=None):
    nodes=check_plan(wiki,mapping,doc,pin)
    if bundle is not None or doc.get('supplements'):
        require(bundle is not None and supplements(doc,bundle,nodes)==doc.get('supplements'),
                'wrong supplement bundle')
    pages=read_set(wiki,nodes,sorted(doc['pages']))
    edits={e['page']:e for e in doc['edits']}
    with closing(journal(state)) as db:
        saved={key:(stage,rev,block,digest) for key,stage,rev,block,digest in
               db.execute('SELECT page,stage,revision,block,digest FROM changes WHERE pin=?',(pin,))}
        require(not rollback or saved,'no matching publication receipt')
        pending=[]
        verified={}
        # Batch guard before the first mutation. The server also checks each revision.
        for key,(cur,body) in pages.items():
            before=doc['pages'][key]
            edit=edits.get(key)
            old=saved.get(key)
            if not edit or not old:
                require(cur==before,'page drift; review a new plan')
                if edit and not rollback:
                    pending.append((key,cur,None))
                continue
            stage,rev,block,digest=old
            require(cur['identity']==before['identity'],'replaced or moved page')
            exact=(cur['revision'],cur['digest'])==(rev,digest)
            if stage=='reserved' and cur==before:
                if not rollback:
                    pending.append((key,cur,None))
                continue
            if stage in ('removing','removed','restored') and cur['digest']==before['digest']:
                require(rollback and (stage=='removing' or exact),'already rolled back or changed')
                verified[key]=(cur,'removed',block)
                continue
            target=appended(before,cur,body,edit)
            require(target and (stage=='reserved' or (exact and block==target)),'changed or missing appended block')
            require(stage!='removing' or rollback,'rollback in progress')
            if rollback:
                pending.append((key,cur,target))
            else:
                verified[key]=(cur,'linked',target)
        if preflight:
            for key,cur,target in pending:
                update(wiki,cur,edits[key],target,dry=True)
            return dict(status='preview',edits=len(pending),rollback=rollback)
        for key,cur,target in pending:
            before=doc['pages'][key]
            edit=edits[key]
            receipt(db,pin,key,'removing' if rollback else 'reserved',cur,target)
            update(wiki,cur,edit,target)
            after,content=inspect(wiki,nodes[key]['url'])
            if rollback:
                require(after['identity']==before['identity'] and after['digest']==before['digest']
                        and int(after['revision'])>int(cur['revision']),'rollback read-back mismatch')
                stage='removed'
            else:
                target=appended(before,after,content,edit)
                require(target,'link read-back mismatch')
                stage='linked'
            receipt(db,pin,key,stage,after,target)
            verified[key]=(after,stage,target)
        results={}
        for key,(entry,stage,block) in verified.items():
            if saved.get(key,('',))[0]==('restored' if rollback else 'indexed'):
                results[key]=entry['revision']
                continue
            receipt(db,pin,key,stage,entry,block)
            wiki.index(entry['identity']['url'],entry['revision'])
            results[key]=entry['revision']
        version=None
        if results and kb_space.active(wiki.src):
            sync=kb_space.sync(wiki.src,writer_timeout=120)
            require(sync['status']=='current','space backup pending; resume the same plan')
            version=sync['seq']
            v=kb_space.store(wiki.src)
            inventory=kb_space.inventory(v,v.choose(version))
            for key,rev in results.items():
                row=inventory[nodes[key]['url'].rsplit('/',1)[1]]
                require(row['revision']==rev and row['url']==nodes[key]['url']
                        and row['obj']==doc['pages'][key]['identity']['obj'],'backup read-back mismatch')
        if doc.get('supplements'):
            bound=[dict(v,url=nodes[k]['url'],revision=results[k])
                   for k,items in doc['supplements']['entries'].items() if k in results for v in items]
            with closing(archive.history(state/'learn/archive.sqlite3')) as journal_db,journal_db:
                learn_curation.record(journal_db,wiki.sid,bound,pin,undo=rollback,supplement=True)
        for key,(entry,stage,block) in verified.items():
            receipt(db,pin,key,'restored' if rollback else 'indexed',entry,block)
        return dict(status='restored' if rollback else 'indexed',changed=len(pending),
                    checked=len(results),backup_seq=version,revisions=results)


def main(argv):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation',choices=['plan','check','apply','undo'])
    parser.add_argument('--map',type=Path,default=learn_map.DEFAULT)
    parser.add_argument('--rules',type=Path,default=archive.DEFAULT)
    parser.add_argument('--sources',type=Path,default=kb.CONFIG)
    parser.add_argument('--state',type=Path,default=STATE)
    parser.add_argument('--request',type=Path)
    parser.add_argument('--bundle',type=Path,help='bind an approved supplement to reviewed proposals')
    parser.add_argument('--from-archive',type=Path)
    parser.add_argument('--archive-pin')
    parser.add_argument('--plan',type=Path,required=True)
    parser.add_argument('--pin')
    parser.add_argument('--execute',action='store_true')
    args=parser.parse_args(argv)
    src,sid,rules=archive.config(args.rules,args.sources)
    wiki=archive.Wiki(src,sid)
    mapping=learn_map.load(args.map)
    bundle=archive.checked_bundle(args.bundle) if args.bundle else None
    require(bool(args.from_archive)==bool(args.archive_pin) and not (args.from_archive and args.request),
            'supply one source of edits')
    if args.from_archive:
        prior=read_data(args.from_archive)[0]
        mapping,request,key,rev=from_archive(mapping,prior,args.archive_pin,args.state,rules)
    if args.operation=='plan':
        require((args.request or args.from_archive) and not args.execute,'supply a reviewed request')
        doc=plan(wiki,mapping,read_data(args.request)[0] if args.request else request,bundle)
        if args.from_archive:
            require(doc['pages'][key]['revision']==rev and
                    doc['pages'][key]['identity']['parent']==prior['parent'].rsplit('/',1)[1],
                    'archived source changed')
        with args.plan.open('x',encoding='utf8') as out:
            json.dump(doc,out,ensure_ascii=False,indent=2)
        result=dict(edits=len(doc['edits']),links=sum(len(x['links']) for x in doc['edits']),
                    pin=rsi.fingerprint(doc))
    else:
        require(args.pin and not args.request and (args.operation!='check' or not args.execute),
                'supply the approved plan digest')
        result=apply(wiki,mapping,read_data(args.plan)[0],args.pin,args.state,
                     rollback=args.operation=='undo',preflight=not args.execute,bundle=bundle)
    print(json.dumps(result,ensure_ascii=False))
    return 0
