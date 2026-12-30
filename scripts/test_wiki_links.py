from pathlib import Path
import json
import subprocess
import sys
from unittest.mock import patch
import unittest

scripts=Path(__file__).resolve().parents[1]/'plugins/core-stack/skills/kb-search/scripts'
sys.path.insert(0,str(scripts))
import test_space
from test_space import HOST, delta, sp, kb_backup_index, kb_space_restore

import kb_related as graph
import kb_search as kb


def row(k,scope='group',space='1'):
    return dict(kind='docx',node=k,obj='doc'+k,url=HOST+k,title=k,revision='2',space_id=space,
                root=scope,version='v1',parent='')


class Neighbors(unittest.TestCase):
    def test_cold_isolated_interpreter_bootstraps_vault_first(self):
        # Simulate isolation even on hosts with a system-wide package. Read
        # one actual relation from an in-memory inventory, without network.
        probe="""
import sys
sys.path.insert(0,sys.argv[1])
class Isolated:
    def find_spec(self,name,*args):
        if name=='cryptography' and 'kb_vault' not in sys.modules:
            raise ModuleNotFoundError('not initialized by the vault')
sys.meta_path.insert(0,Isolated())
import kb_related
host='https://example.feishu.cn/wiki/'
pages={host+k:dict(url=host+k,space_id='42',kind='docx',title=k,revision='2') for k in 'ab'}
kb_related.inventory=lambda *_:(pages,lambda row:'<a href="'+host+'b">next</a>','version')
hit=dict(url=host+'a',snapshot='version',revision='2')
kb_related.enrich(dict(type='feishu',space_backup=dict(enabled=True)),
                  dict(status='ok',mode='backup',hits=[hit]),1)
assert hit['related'][0]['url']==host+'b'
"""
        subprocess.run([sys.executable,'-I','-B','-c',probe,str(scripts)],check=True)

    def test_authentication_failure_does_not_bypass_the_vault(self):
        from kb_backup_index import InvalidTag
        src=dict(type='feishu',space_backup=dict(enabled=True))
        hit=dict(url=HOST+'a',match='body',revision='2')
        report=dict(status='ok',mode='cloud',hits=[hit])
        with patch.object(graph,'inventory',return_value=(self.pages,lambda row: self.fail_read(InvalidTag),'tip')):
            with self.assertRaisesRegex(ValueError,'invalid backup'):
                graph.enrich(src,report,3)
        self.assertNotIn('related',hit)

    @staticmethod
    def fail_read(error):
        raise error()

    def setUp(self):
        self.src=row('a')
        self.pages={p['url']:p for p in [self.src,row('b'),row('c'),row('d','elsewhere'),row('e',space='2')]}
        self.pages[HOST+'c']['version']='v2'
        self.xml='<a href="'+HOST+'b">one</a><cite type="doc" doc-id="docb"/><cite type="doc" doc-id="docc"/>'
        self.xml+='<a href="'+HOST+'a">self</a><a href="'+HOST+'d">other</a><a href="'+HOST+'e">foreign</a>'
        self.xml+='<a href="https://elsewhere.invalid">untrusted</a>'

    def test_scope_and_dedup(self):
        self.assertEqual([x['title'] for x in graph.extract(self.xml,self.src,self.pages,5,'group')],['b','c'])
        self.assertEqual([x['title'] for x in graph.extract(self.xml,self.src,self.pages,5,'group','v2')],['c'])
        self.assertEqual(len(graph.extract(self.xml,self.src,self.pages,1)),1)

    def test_closed_on_stale_revision_and_inaccessible_targets(self):
        inventory=(self.pages,lambda _:self.xml,'tip')
        src=dict(type='feishu',space_backup=dict(enabled=True),root_alias='group')
        hit=dict(url=HOST+'a',match='title',revision='1')
        report=dict(status='ok',mode='cloud',hits=[hit])
        with patch.object(graph,'inventory',return_value=inventory),patch.object(kb,'call_lark',side_effect=kb.SearchError('denied')) as call:
            graph.enrich(src,report,5)
            self.assertNotIn('related',hit)
            self.assertFalse(call.called)
            hit['revision']='2'
            graph.enrich(src,report,5)
            self.assertEqual(hit['related'],[])
            self.assertEqual(call.call_count,2)

    def test_no_network_in_backup_or_unverified_cross_generation(self):
        src=dict(type='feishu',space_backup=dict(enabled=True),root_alias='group')
        hit=dict(url=HOST+'a',match='title',revision='2',snapshot='old')
        result=dict(status='ok',mode='backup',hits=[hit])
        with patch.object(graph,'inventory',return_value=(self.pages,lambda _:self.xml,'tip')),patch.object(kb,'call_lark',side_effect=AssertionError):
            graph.enrich(src,result,3)
            self.assertNotIn('related',hit)
            hit['snapshot']='tip'
            graph.enrich(src,result,3)
            self.assertEqual(len(hit['related']),2)

    def test_disallow_entity_markup(self):
        with self.assertRaises(ValueError):graph.extract('<!DOCTYPE rdf>',self.src,self.pages,5)


class ShortcutTests(unittest.TestCase):
    setUp=test_space.SpaceTests.setUp
    edit=test_space.SpaceTests.edit
    first=test_space.SpaceTests.first

    def alias(self,**override):
        native=dict(space_id='99',node_type='shortcut',obj_type='docx',node_token='ref',
                    obj_token='objb',origin_space_id='99',origin_node_token='b',has_child=False,
                    title='Second path',parent_node_token='c',obj_edit_time='101')
        return sp.record(sp.binding(self.s),dict(native,**override))

    def test_shortcut_restores_as_link_and_follows_single_target_update(self):
        self.docs['c']['xml']+='<cite type="doc" doc-id="objb"/>'
        self.tree['ref']=self.alias()
        self.first()
        self.assertEqual(sp.verify(self.v,self.v.choose())['shortcuts'],1)
        self.assertEqual(len(kb_backup_index.index(self.s)[1]),3)
        self.edit('b','Plum',2)
        self.assertEqual(sp.sync(self.s)['changed'],2)
        history=lambda n:sp.inventory(self.v,self.v.choose(n))['ref']
        self.assertEqual((history(1)['revision'],history(2)['revision']),('1','2'))
        self.assertNotIn('xml_sha',history(2))
        d=self.root/'offline'
        stats=kb_space_restore.restore(self.v,d)
        self.assertEqual((stats['pages'],stats['index']['pages']),(4,3))
        self.assertIn('../b/index.html',(d/'wiki-current/pages/ref/index.html').read_text('utf8'))
        self.assertIn('../b/index.html',(d/'wiki-current/pages/c/index.html').read_text('utf8'))
        import zlib
        body=json.loads(zlib.decompress(self.v.get(self.v.choose()['tip'])))
        self.assertEqual(set(body['pages']),{'a','b','c'})
        self.assertEqual(set(body['shortcuts']),{'ref'})

    def test_reject_untrusted_shortcuts_and_keep_prior_version(self):
        self.first()
        for arg in (dict(origin_space_id='98'),dict(origin_node_token='ref'),
                    dict(has_child=True),dict(obj_type='file'),dict(origin_node_token='../b')):
            with self.assertRaises(ValueError):self.alias(**arg)
        for target in ('missing','a'):
            self.tree['ref']=self.alias(origin_node_token=target)
            with self.assertRaises(ValueError):sp.sync(self.s,full=True)
            self.assertEqual(self.v.head()['seq'],1)
        self.tree['ref']=self.alias()
        self.tree['b']=dict(self.tree['b'],kind='shortcut',target='ref')
        with self.assertRaises(ValueError):sp.sync(self.s,full=True)
        self.assertEqual(self.v.head()['seq'],1)

    def test_shortcut_delta_uses_space_queue_without_indexing_a_second_copy(self):
        self.first()
        self.tree['ref']=a=self.alias()
        with patch('kb_search.call_lark',return_value=dict(node_type='shortcut',node_token='ref',obj_token=a['obj'])):
            item=delta.fetch(self.s,HOST+'ref','99')
        delta.apply_live(self.s,item)
        self.assertEqual(sp.needs_refresh(self.s)[1],1)
        self.assertEqual(sp.sync(self.s)['read'],0)
        self.assertEqual(sp.verify(self.v,self.v.choose())['shortcuts'],1)
        self.assertEqual(sp.needs_refresh(self.s)[1],0)
