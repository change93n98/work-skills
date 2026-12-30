"""No live Wiki, SSH, host policy or user state needed."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import os

import learn_links as l

HOST='https://example.feishu.cn/wiki/'


def node(name,role='topic',state='reference',terms=None):
    return dict(url=HOST+name,label=name,role=role,state=state,
                terms=terms or [name],topics=[] if role=='topic' else ['soil'])


def mapping():
    return dict(schema='learn-map/1',space_id='9',nodes={
        'soil':node('soil'), 'roots':node('roots','case','example'),
        'source':node('source','reference'), 'check':node('check','review','conflict')})


def request():
    return dict(schema='learn-links/1',rows=[
        dict(page='soil',heading='Practice',note='Check before planting.',links=['roots','source']),
        dict(page='roots',heading='Related',note='',links=['soil'])])


class Wiki:
    sid='9'
    src={}
    def __init__(self):
        self.data={k:[1,'<title id="heading">'+k+'</title><p id="a">Body</p>']
                   for k in mapping()['nodes']}
        self.private=True
        self.edited=[]
        self.indexed={}
        self.interrupt=False

    def node(self,url):
        name=url.split('/')[-1]
        return dict(obj_token=name,title=name,parent_node_token='')

    def call(self,*args,**kwargs):
        if args[1]=='+space-list':
            return dict(spaces=[dict(space_id=self.sid,visibility='private' if self.private else 'public',
                                     open_sharing='closed')])
        k=args[args.index('--doc')+1]
        rev,xml=self.data[k]
        if args[1]=='+fetch':
            return dict(document=dict(document_id=k,revision_id=rev,content=xml))
        if args[1]!='+update' or rev!=int(args[args.index('--revision-id')+1]):
            raise ValueError('stale revision')
        if '--dry-run' in args:
            return {}
        cmd=args[args.index('--command')+1]
        if cmd=='append':
            xml+=args[args.index('--content')+1].replace('<p>','<p id="own">',1)
        elif cmd=='block_delete' and args[args.index('--block-id')+1]=='own':
            xml=xml.split('<p id="own">')[0]
        else:
            raise AssertionError(cmd)
        self.data[k]=[rev+1,xml]
        self.edited.append((cmd,k))
        if self.interrupt:
            self.interrupt=False
            raise TimeoutError()
        return dict(result='success')

    def index(self,url,rev):
        self.indexed[url]=rev


class LinkTests(unittest.TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root=Path(root.name)
        env=patch.dict(os.environ,{})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('KB_REVIEW_OFFLINE',None)
        self.m=mapping()
        self.w=Wiki()
        self.doc=l.plan(self.w,self.m,request())
        self.pin=l.rsi.fingerprint(self.doc)

    def apply(self,**kw):
        return l.apply(self.w,self.m,self.doc,self.pin,self.root,**kw)

    def test_plan_pin_preview_retry_and_rollback(self):
        self.assertEqual(self.apply(preflight=True)['edits'],2)
        self.assertFalse(self.w.edited)
        self.assertEqual(self.apply()['changed'],2)
        self.assertEqual(self.apply()['changed'],0)
        self.assertEqual(l.plan(self.w,self.m,request())['edits'],[])
        self.assertEqual(len(self.w.indexed),2)
        self.assertEqual(self.apply(rollback=True)['changed'],2)
        self.assertEqual(self.apply(rollback=True)['changed'],0)
        self.assertEqual(self.w.data['roots'][1],Wiki().data['roots'][1])
        with self.assertRaises(ValueError):self.apply()

    def test_lost_response_resumes_without_duplicate(self):
        self.w.interrupt=True
        with self.assertRaises(TimeoutError):self.apply()
        self.assertEqual(self.apply()['changed'],1)
        self.assertEqual(len(self.w.edited),2)
        self.assertEqual(self.apply(rollback=True)['changed'],2)

    def test_pin_drift_and_permissions(self):
        self.w.private=False
        with self.assertRaises(ValueError):self.apply()
        self.w.private=True
        self.w.data['source'][0]+=1
        with self.assertRaises(ValueError):self.apply()
        self.w.data['source'][0]-=1
        self.doc['edits'][0]['note']='new'
        with self.assertRaises(ValueError):self.apply()
        self.pin=l.rsi.fingerprint(self.doc)
        with self.assertRaises(ValueError):self.apply()
        self.assertFalse(self.w.edited)

    def test_undo_never_removes_a_later_edit(self):
        with self.assertRaises(ValueError):self.apply(rollback=True)
        self.apply()
        self.w.data['roots'][1]+='<p id="new">Author</p>'
        self.w.data['roots'][0]+=1
        with self.assertRaises(ValueError):self.apply(rollback=True)
        self.assertEqual(len(self.w.edited),2)

    def test_protected_page_and_foreign_tenant(self):
        draft=request()
        draft['rows'][1]['page']='source'
        with self.assertRaises(ValueError):l.plan(self.w,self.m,draft)
        self.m['nodes']['source']['url']='https://other.feishu.cn/wiki/book'
        with self.assertRaises(ValueError):l.plan(self.w,self.m,request())

    def test_existing_citation_escapes_and_no_forged_xml(self):
        self.w.data['soil'][1]+='<cite type="doc" doc-id="source"/>'
        draft=request()
        draft['rows'][0]['note']='Keep <img> and & plain'
        plan=l.plan(self.w,self.m,draft)
        self.assertEqual(plan['edits'][0]['links'],['roots'])
        self.assertIn('&lt;img&gt;',plan['edits'][0]['xml'])

    def test_failed_index_resumes_without_editing_again(self):
        with patch.object(self.w,'index',side_effect=ValueError('paused')):
            with self.assertRaises(ValueError):self.apply()
        self.assertEqual(self.apply()['changed'],0)
        self.assertEqual(len(self.w.indexed),2)

    def test_generic_map_and_ambiguity(self):
        nodes=l.learn_map.validate(self.m)
        data=dict(title='ROOTS',basis='Check crop',kind='method')
        match=lambda **kw:l.learn_map.suggestions(nodes,dict(data,**kw))
        self.assertEqual(match()['topics'][0]['key'],'soil')
        self.assertEqual(match(kind='gap')['status'],'review_only')
        self.assertEqual(match(title='rootstock')['status'],'unmatched')
        nodes['weather']=node('weather')
        self.assertEqual([x['key'] for x in match(title='roots and weather')['topics']],['weather'])
        for k in ('color','beans','notes','rain'):
            nodes[k]=node(k,terms=['roots'])
        self.assertEqual(match()['status'],'ambiguous')
        with self.assertRaises(ValueError):
            nodes['notes']['topics']=['soil']
            l.learn_map.validate(self.m)

    def test_current_verified_case_to_reciprocal_draft(self):
        from contextlib import closing
        import learn_archive
        rules=dict(source='garden',space_id='9',parents={'method':HOST+'collection'})
        item=dict(id='x',kind='method',title='Check soil',basis='Dry',action='Measure',
                  test='Sample again',limit='One season')
        item['relations']=l.learn_map.suggestions(self.m['nodes'],item)
        data=dict(knowledge=[item],map=dict(space_id='9',fingerprint=l.rsi.fingerprint(self.m)))
        req=learn_archive.plan(data,'x',rules,'verified','sample')
        pin=l.rsi.fingerprint(req)
        self.assertIn(HOST+'soil',req['body'])
        with closing(learn_archive.history(self.root/'learn/archive.sqlite3')) as db,db:
            db.execute('INSERT INTO journal VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                       (pin,'9',HOST+'collection','x','title','hash','indexed',HOST+'new','3','verified',1))
        graph,back,k,rev=l.from_archive(self.m,req,pin,self.root,rules)
        self.assertEqual((graph['nodes'][k]['url'],rev),(HOST+'new','3'))
        self.assertEqual(back['rows'][0]['page'],'soil')
        self.assertEqual(back['rows'][0]['links'],[k])
        l.validate_request(graph,back)
        with self.assertRaises(ValueError):
            l.from_archive(self.m,req,'bad',self.root,rules)
        with closing(learn_archive.history(self.root/'learn/archive.sqlite3')) as db,db:
            db.execute("UPDATE journal SET status='retired'")
        with self.assertRaises(ValueError):
            l.from_archive(self.m,req,pin,self.root,rules)
