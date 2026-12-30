"""Bounded, one-hop reading hints. Never visit addresses extracted from documents."""
import hashlib
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from urllib.parse import urlsplit
import kb_catalog as catalog


def extract(xml, source, pages, limit, scope=None, version=None):
    """Only real links/citations, within the same selected collection and version."""
    if re.search('<!|<\\?',xml):
        raise ValueError('invalid XML')
    objects={p['obj']:u for u,p in pages.items() if p['kind']=='docx' and p.get('obj')}
    root=ET.fromstring('<r>'+xml+'</r>')
    result=[]
    seen={source['url']}
    # Prefer explicit links over auto-rendered document mentions. Exclude sub-page lists.
    for a in [*root.iter('a'),*root.iter('cite')]:
        if a.tag=='cite':
            if a.get('type')!='doc':
                continue
            url=objects.get(a.get('doc-id'))
        else:
            url=a.get('href','').split('#')[0].split('?')[0]
        p=pages.get(url)
        if (not p or url in seen or p['kind']!='docx' or not catalog.valid_url(url)
                or p['url']!=url or urlsplit(source['url']).hostname!=urlsplit(url).hostname
                or p['space_id']!=source['space_id'] or (scope and p.get('root')!=scope)
                or (version and str(p.get('version','')).casefold()!=version.casefold())):
            continue
        seen.add(url)
        result.append(dict(url=url,title=p['title'],revision=p['revision']))
        if len(result)>=limit:
            break
    return result


def inventory(src,report):
    """Use precisely the selected generation. Archived scope never implies online permission."""
    if src['type']=='snapshot':
        import kb_offline
        view=Path(src['root']).resolve()/'wiki-current'
        index=kb_offline.load(view/'inventory.json')
        pages=index['pages']
        def xml(row):
            token=row['node']
            if not re.fullmatch(r'[a-zA-Z0-9_-]+',token) or row['url'].rsplit('/',1)[1]!=token:
                raise ValueError('invalid node')
            p=view/'pages'/token/'document.xml'
            if not p.resolve().is_relative_to(view.resolve()):
                raise ValueError('external page')
            raw=p.read_bytes()
            if hashlib.sha256(raw).hexdigest()!=row['xml_sha']:
                raise ValueError('wrong content')
            return raw.decode('utf8')
        return pages,xml,index['summary']['version']
    import kb_space
    v=kb_space.store(src)
    release=v.choose() if report.get('mode')=='backup' else v.choose('latest')
    pages,_=kb_space.searchable(src,v,release)
    return pages,lambda row:v.get(row['xml_sha']).decode('utf8'),release['tip']


def enrich(src,report,limit,version=None):
    if (not report.get('hits') or report.get('status')!='ok'
            or (src['type']!='snapshot' and not src.get('space_backup',{}).get('enabled'))):
        return
    if src['type']=='snapshot':
        return _enrich(src,report,limit,version)
    # The backup reader loads the operator-managed dependency directory under
    # isolated Python. Do not assume another query has already initialized it.
    from kb_backup_index import InvalidTag
    try:
        return _enrich(src,report,limit,version)
    except InvalidTag as exc:
        raise ValueError('invalid backup') from exc


def _enrich(src,report,limit,version):
    import kb_search as kb
    offline=src['type']=='snapshot' or report.get('mode')=='backup'
    pages,xml,tip=inventory(src,report)
    scope=src.get('root_alias')
    for hit in report['hits']:
        row=pages.get(hit.get('url'))
        if (not row or row['kind']!='docx' or row['url']!=hit['url'] or not catalog.valid_url(row['url'])
                or str(row['revision'])!=str(hit.get('revision')) or (scope and row.get('root')!=scope)
                or (offline and hit.get('snapshot')!=tip)
                or (not offline and hit.get('match') not in ('body','title'))):
            continue
        links=extract(xml(row),row,pages,limit,scope,version)
        related=[]
        for link in links:
            if not offline:
                # Address is from the bound inventory, not from a document's free text.
                try:
                    data=kb.call_lark(src,'wiki','+node-get','--node-token',link['url'],
                                      '--space-id',str(row['space_id']))
                except kb.SearchError:
                    continue
                n=data.get('node',data)
                p=pages[link['url']]
                if (str(n.get('space_id'))!=str(row['space_id']) or n.get('node_type')!='origin'
                        or n.get('node_token')!=p['node'] or n.get('obj_token')!=p['obj']
                        or (n.get('parent_node_token') or '')!=p['parent']
                        or n.get('title')!=p['title']):
                    continue
                link['indexed_revision']=link.pop('revision')
            related.append(link)
        hit['related']=related
