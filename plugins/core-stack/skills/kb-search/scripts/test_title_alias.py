"""An archive title is just a hint, never an access grant."""
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest
from unittest.mock import patch
import kb_catalog as cat
import kb_alias
import kb_search as kb
from test_catalog import doc,entry,HOST


class AliasTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"catalog.sqlite"
        self.src=dict(type="feishu",spaces=[dict(name="Demo",id="123")],catalog=str(self.path))
        cat.build([doc('page','chapter',parent='main'),doc('other','c',parent='main')],self.path)
        self.bind('page')
        self.node=dict(node_type='origin',node_token='page',space_id='123',obj_type='docx',
                       obj_token='doc',parent_node_token='main',title='Full notes')
        self.doc=dict(document=dict(document_id='doc',revision_id='7'))
        self.first=dict(results=[entry('f')])
        self.first['results'][0]['result_meta']['doc_types']='FILE'

    def bind(self,key):
        kb_alias.bind(self.src,kb_alias.key('Old caption'),HOST+key,'7',HOST+'main','Full notes')

    def test_alias_needs_visible_page_and_matching_revision(self):
        with patch('kb_search.call_lark',side_effect=[self.first,self.node,self.doc]):
            hit=kb.feishu(self.src,'Old caption',3,1)['hits'][0]
            self.assertEqual((hit['url'],hit['match'],hit['via']),(HOST+'page','title','verified_title_alias'))
        for n,d in ((dict(self.node,parent_node_token='elsewhere'),self.doc),
                    (self.node,dict(document=dict(document_id='doc',revision_id='8'))),
                    (dict(self.node,title='new title'),self.doc)):
            with patch('kb_search.call_lark',side_effect=[self.first,n,d]):
                r=kb.feishu(self.src,'Old caption',3,1)
                self.assertNotIn(HOST+'page',[h['url'] for h in r['hits']])
                self.assertEqual(r['status'],'partial')

    def test_no_ambiguous_or_disabled_fallback(self):
        with patch('kb_search.call_lark',return_value=dict(results=[])) as cli:
            self.assertEqual(kb.feishu(self.src,'Old caption',3,0)['hits'],[])
            self.bind('other')
            self.assertEqual(kb.feishu(self.src,'Old caption',3,1)['hits'],[])
            self.assertEqual(cli.call_count,2)

    def test_scoped_out_and_denied(self):
        with patch("kb_scopes.memberships",return_value=set()),patch('kb_search.call_lark',return_value={'results':[]}) as cli:
            self.assertFalse(kb.feishu(self.src,'Old caption',3,1)['hits'])
            cli.assert_called_once()
        with patch('kb_search.call_lark',side_effect=kb.SearchError("feishu_authorization")) as cli:
            with self.assertRaises(kb.SearchError):kb.feishu(self.src,'Old caption',3,1)
            cli.assert_called_once()
