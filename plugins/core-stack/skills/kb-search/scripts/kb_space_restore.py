"""Restore a verified space into a fresh private tree. No network or live catalog."""
from pathlib import Path
import collections
import html
import json
import re
import tempfile
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

import kb_restore as original
import kb_offline
import kb_snapshot as stream
import kb_space as space
import kb_vault as vault
from kb_snapshot import require, checksum, encode

HTML='''<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src 'self' file:; base-uri 'none'; form-action 'none'">
<title>{}</title><style>body{{font:16px/1.7 system-ui,"Microsoft YaHei";color:#172c42;
background:#f6f9fc;margin:0}}main{{max-width:1060px;margin:auto;background:white;padding:30px;overflow-wrap:anywhere}}
h1,h2,h3{{line-height:1.4;color:#194661}}h1{{font-size:25px}}h2{{font-size:21px}}
a{{color:#12679a;text-decoration:none}}a:hover{{text-decoration:underline}}
small,nav{{color:#557084}}table{{display:block;overflow:auto;border-collapse:collapse;width:100%}}
th,td{{border:1px solid #cedbe4;padding:6px 12px}}th,summary{{background:#ecf4f8}}
summary{{cursor:pointer;padding:7px 10px;margin:4px 0}}pre,code{{background:#edf3f7}}
pre{{padding:14px;white-space:pre-wrap}}img{{max-width:100%;max-height:900px}}aside{{padding:12px;border-left:4px solid #207389;background:#f3f9fa}}
</style><main>'''
esc=html.escape


def extension(data):
    if data.startswith(b'\x89PNG'):return '.png'
    if data.startswith(b'\xff\xd8\xff'):return '.jpg'
    if data[:3]==b'GIF':return '.gif'
    if data[:4]==b'RIFF' and data[8:12]==b'WEBP':return '.webp'
    if data.startswith(b'%PDF'):return '.pdf'
    if data.startswith(b'PK\x03\x04'):
        return '.xlsx' if b'xl/workbook.xml' in data else '.zip'
    if data.lstrip().startswith(b'{'):return '.json'
    return '.bin'


def article(p,xml,by_token,children,seq,document_nodes=None):
    def link(t):
        return '<a href="../'+t+'/index.html">'+esc(by_token[t]['title'])+'</a>'
    assets={(a['kind'],a['token']):a for a in p['assets']}
    def media(kind,t):
        a=assets[(kind,t)]
        path='../../../'+a['path']
        if kind in ('img','preview') and path.endswith(('.png','.jpg','.gif','.webp')):
            return '<img loading="lazy" alt="local image" src="'+path+'">'
        return '<a download href="'+path+'">'+esc(a.get('name') or kind)+'</a>'
    allowed={'p','h1','h2','h3','h4','h5','h6','pre','code','ul','ol','li','table',
             'thead','tbody','tr','th','td','em','b','i','u','blockquote','strong','del','sup','sub'}
    def show(n):
        token=n.get('token') or n.get('src')
        if n.tag=='title':return ''
        if n.tag=='whiteboard':
            return '<figure>'+media('preview',token)+'<figcaption>'+media('whiteboard',token)+'</figcaption></figure>'
        if n.tag in ('img','sheet','source'):return media(n.tag,token)
        if n.tag=='file' and ('source',token) in assets:return media('source',token)
        if n.tag in ('br','hr'):return '<'+n.tag+'>'
        if n.tag=='cite' and n.get('type')=='doc':
            target=(document_nodes or {}).get(n.get('doc-id'))
            return link(target) if target else esc(n.get('title',''))
        value=esc(n.text or '')+''.join(show(x)+esc(x.tail or '') for x in n)
        if n.tag=='a':
            url=urlsplit(n.get('href') or '')
            t=url.path.split('/')[-1]
            if t in by_token and by_token[t]['url']==url._replace(query='',fragment='').geturl():
                return '<a href="../'+t+'/index.html">'+value+'</a>'
            return value
        if n.tag=='latex':return '<code>'+value+'</code>'
        if n.tag=='callout':return '<aside>'+value+'</aside>'
        if n.tag in allowed:
            extra=''
            if n.tag in ('td','th'):
                extra=''.join(' '+k+'="'+v+'"' for k,v in n.attrib.items()
                              if k in ('rowspan','colspan') and re.fullmatch('[0-9]{1,3}',v))
            return '<'+n.tag+extra+'>'+value+'</'+n.tag+'>'
        return value
    t=p['parent']
    parents=[]
    while t:
        parents.append(link(t))
        t=by_token[t]['parent']
    nav='<a href="../../index.html">目录</a>'+''.join(' / '+u for u in reversed(parents))
    sub=''.join('<li>'+link(n)+'</li>' for n in children[p['node']])
    if p['kind']=='shortcut':
        content='<p>快捷入口 · '+link(p['target'])+'</p>'
    else:
        content=show(ET.fromstring('<r>'+xml+'</r>')) if xml else media('file',p['node'])
    return (HTML.format(esc(p['title']))+'<nav>'+nav+'</nav><h1>'+esc(p['title'])+
            '</h1><small>离线副本 · 版本 '+str(seq)+' · 修订 '+p['revision']+'</small>'+
            ('<ul>'+sub+'</ul>' if sub else '')+content+'</main></html>')


def restore(v,output,selector=None,originals=False):
    dest=Path(output).expanduser().absolute()
    require(not dest.exists() and not dest.is_symlink(),'use a new destination')
    require(not dest.resolve().is_relative_to(v.root.resolve()),'keep plaintext outside backup')
    release=v.choose(selector)
    result=space.verify(v,release)
    tree=space.inventory(v,release)
    cfg=space.profile(v,release)
    origin=release['origin']
    roots=cfg['roots']
    src=dict(roots=roots,spaces=[dict(name=cfg['name'],id=origin['space_id'])],
             space_backup=dict(origin,enabled=True))
    tags=space.roots(src,tree)
    dest.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage=Path(tmp)/'restore'
        stage.mkdir(mode=0o700)
        view=stage/'wiki-current'
        assets=stage/'assets'
        assets.mkdir()
        by_hash={}
        children=collections.defaultdict(list)
        document_nodes={p['obj']:k for k,p in tree.items() if p['kind']=='docx'}
        for token,p in tree.items():
            children[p['parent']].append(token)
            require(not re.fullmatch('CON|NUL|AUX|PRN|LPT[0-9]|COM[0-9]',token,re.I),'unsafe node name')
            for a in p['assets']:
                h=a['sha']
                if h not in by_hash:
                    data=v.get(h)
                    path=assets/(h+extension(data))
                    with path.open('xb') as f:f.write(data)
                    require(checksum(path.read_bytes())==h,'asset write error')
                    by_hash[h]=path
                a['path']=by_hash[h].relative_to(stage).as_posix()
        sections=[]
        locator={}
        for token,p in tree.items():
            path=view/'pages'/token
            path.mkdir(parents=True)
            p['root']=tags[token]
            xml=''
            if p['kind']=='docx':
                data=v.get(p['xml_sha'])
                (path/'document.xml').write_bytes(data)
                require(checksum((path/'document.xml').read_bytes())==p['xml_sha'],'document write error')
                xml=data.decode('utf8')
                (path/'reading.md').write_text(stream.preview(xml),encoding='utf8')
                if p.get('manual') or p.get('version'):
                    sections.append(dict(urls=[p['url']],manual=p.get('manual',''),version=p.get('version','')))
            (path/'page.json').write_bytes(encode(p))
            (path/'index.html').write_text(article(p,xml,tree,children,result['seq'],document_nodes),encoding='utf8')
            locator[p['url']]=p
        def entries(t):
            items=[]
            for child in sorted(children[t],key=lambda x:tree[x]['title'].casefold()):
                title=esc(tree[child]['title'])
                ref='<a href="pages/'+child+'/index.html">'+title+'</a>'
                if children[child]:
                    items.append('<details><summary>'+ref+' · '+str(len(children[child]))+'</summary>'+
                                 entries(child)+'</details>')
                else:items.append('<li>'+ref+'</li>')
            return '<ul>'+''.join(items)+'</ul>'
        toc=HTML.format(esc(cfg['name']))+'<h1>'+esc(cfg['name'])+' · 离线目录</h1>'
        toc+='<p>恢复点 '+str(result['seq'])+' · '+esc(release['created'])+' · '+str(len(tree))+' 个节点</p>'
        toc+='<p>点击左侧箭头展开目录，点击标题阅读本机副本。原始文档与附件保存在同一恢复目录。</p>'
        (view/'index.html').write_text(toc+entries('')+'</main></html>',encoding='utf8')
        metadata=dict(roots=dict(roots,**{cfg['name']:origin['site']}),sections=sections)
        (view/'source-map.json').write_bytes(encode(metadata))
        result.update(version=release['tip'],distinct_assets=len(by_hash),originals=0)
        if originals:
            key=cfg.get('original')
            require(key in by_hash,'pinned source archive unavailable')
            spec=vault.unpack_manifest(by_hash[key].read_bytes())
            require(spec['roots']==roots,'untrusted source archive')
            require(sum(v[1] for v in spec['items'].values())<=8*1024**3,'oversized source archive')
            seen=set()
            for package in spec['packages']:
                original.extract(by_hash[package['sha']],package,spec['items'],stage/'originals',seen)
            require(seen==set(spec['items']),'incomplete source restoration')
            result['originals']=len(seen)
            result['markdown']=sum(k.lower().endswith('.md') for k in seen)
        (view/'inventory.json').write_bytes(encode(dict(summary=result,pages=locator)))
        result['index']=kb_offline.rebuild(stage)
        require(result['index']['pages']==result['documents'],'index count mismatch')
        require(not dest.exists() and not dest.is_symlink(),'destination changed')
        stage.rename(dest)
    return result
