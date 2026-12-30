"""Find previous reviewed case IDs and re-read a known page at the bound revision."""
from pathlib import Path
import os
import sys
from xml.etree import ElementTree as ET

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'learn/scripts'))
import learn_impact
import kb_catalog
import kb_search as kb
from learn_input import rsi, require, label


def eligible(state):
    return {key:r for key,r in learn_impact.archives(state).items()
            if r.get('status') in ('verified','resolved') and kb_catalog.valid_url(r.get('url'))}


def annotate(report,state):
    """Exact, unambiguous verified references only. No lookup counts as a use."""
    items=eligible(state)
    for result in report['sources'].values():
        if result.get('mode')!='cloud' or result.get('status')!='ok':
            continue
        for hit in result.get('hits',[]):
            if hit.get('match') not in ('body','title'):
                continue
            keys=[key for key,row in items.items() if row['url']==hit.get('url') and
                  str(row['revision'])==str(hit.get('revision'))]
            if len(keys)==1:
                hit['reuse_item']=keys[0]


def read(state,source,name,item):
    """No implicit cross-root lookup. Fail closed on revocation, movement or stale versions."""
    require(not os.environ.get('KB_REVIEW_OFFLINE'),'use normal offline lookup')
    row=eligible(state).get(label(item))
    cfg=source.get('space_backup',{})
    sid=source.get('space_scope')
    require(row and source.get('type')=='feishu' and not source.get('root_alias') and
            cfg.get('enabled') is True and sid and str(cfg['space_id'])==sid
            and name==cfg.get('alias') and row['url'].rsplit('/',1)[0]+'/'==cfg['site'],
            'not in the selected space')
    spaces=[s['name'] for s in source['spaces'] if str(s['id'])==sid]
    require(len(spaces)==1,'ambiguous space')
    result=kb.call_lark(source,'wiki','+node-get','--node-token',row['url'],'--space-id',sid)
    node=result.get('node',result)
    require(not result.get('warnings') and node.get('space_id')==sid and
            node.get('node_type')=='origin' and node.get('obj_type')=='docx'
            and node.get('node_token')==row['url'].rsplit('/',1)[1] and node.get('obj_token'),
            'unconfirmed reference')
    response=kb.call_lark(source,'docs','+fetch','--doc',node['obj_token'],'--doc-format','xml')
    doc=response['document']
    require(not response.get('warnings') and not doc.get('tips') and doc['document_id']==node['obj_token']
            and str(doc['revision_id'])==str(row['revision']) and '<!' not in doc['content'],
            'reference changed or incomplete')
    root=ET.fromstring('<doc>'+doc['content']+'</doc>')
    require(root.findtext('title')==node['title'],'unexpected title')
    text='\n'.join(' '.join(el.itertext()).strip() for el in root if el.tag!='title')
    require(text.strip(),'empty reference')
    hit=dict(title=node['title'],url=row['url'],space=spaces[0],kind='DOCX',match='body',
             revision=str(row['revision']),via='verified_reuse',reuse_item=item,
             excerpt=text,document_sha256=rsi.digest(doc['content'].encode('utf8')))
    return dict(schema='kb-search/1.1',query='verified-'+rsi.fingerprint(item)[:16],
                sources={name:dict(mode='cloud',status='ok',hits=[hit],candidates=1,more=False)})
