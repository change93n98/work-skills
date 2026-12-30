"""A previously reviewed page is a shortcut only inside its confirmed cloud scope."""
from copy import deepcopy
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import kb_reuse as reuse


class ReuseTests(unittest.TestCase):
    def setUp(self):
        self.src=dict(type='feishu',space_scope='26',spaces=[dict(id='26',name='Example')],
            space_backup=dict(alias='library',enabled=True,space_id='26',site='https://example.feishu.cn/wiki/'))
        self.url=self.src['space_backup']['site']+'Leaf'
        self.items={'mint':dict(status='verified',url=self.url,revision='4')}
        self.node=dict(space_id='26',node_type='origin',obj_type='docx',node_token='Leaf',obj_token='Body',title='Test')
        self.doc=dict(document_id='Body',revision_id=4,content='<title>Test</title><p>Checked</p>')
        p=patch.object(reuse.learn_impact,'archives',return_value=self.items)
        p.start()
        self.addCleanup(p.stop)
        p=patch.dict(os.environ,KB_REVIEW_OFFLINE='')
        p.start()
        self.addCleanup(p.stop)

    def get(self,**changes):
        with patch.object(reuse.kb,'call_lark',side_effect=[dict(node=self.node),dict(document=self.doc)]) as call:
            r=reuse.read(None,dict(self.src,**changes),'library','mint')
            self.assertEqual(call.call_count,2)
            return r['sources']['library']['hits'][0]

    def test_exact_live_read(self):
        hit=self.get()
        self.assertEqual((hit['revision'],hit['reuse_item'],hit['excerpt']),('4','mint','Checked'))
        self.assertEqual(len(hit['document_sha256']),64)

    def test_no_request_outside_scope(self):
        with patch.object(reuse.kb,'call_lark') as cli:
            for changed in (dict(space_scope='37'),dict(root_alias='herbs'),dict(type='local'),
                            dict(space_backup=dict(self.src['space_backup'],site='https://example.feishu.cn/w'))):
                with self.assertRaises(ValueError):
                    reuse.read(None,dict(self.src,**changed),'library','mint')
            self.items['mint']['status']='retired'
            with self.assertRaises(ValueError):reuse.read(None,self.src,'library','mint')
            self.items['mint']['status']='verified'
            with patch.dict(os.environ,KB_REVIEW_OFFLINE='1'),self.assertRaises(ValueError):
                reuse.read(None,self.src,'library','mint')
            cli.assert_not_called()

    def test_no_credit_for_stale_or_ambiguous_results(self):
        row=dict(mode='cloud',status='ok',hits=[dict(match='body',url=self.url,revision=4)])
        def annotate(**override):
            report=dict(sources={'library':dict(deepcopy(row),**override)})
            reuse.annotate(report,None)
            return report['sources']['library']['hits'][0].get('reuse_item')
        self.assertEqual(annotate(),'mint')
        self.assertIsNone(annotate(mode='backup'))
        self.assertIsNone(annotate(status='partial'))
        self.items['mint']['revision']='5'
        self.assertIsNone(annotate())
        self.items['mint']['revision']='4'
        self.items['duplicate']=self.items['mint']
        self.assertIsNone(annotate())

    def test_no_stale_changed_or_partial_page(self):
        for src,overrides in [(self.node,dict(space_id='9',node_token='Other',obj_type='sheet',title='Moved',
                                             node_type='shortcut',obj_token='Another')),
                              (self.doc,dict(revision_id=5,document_id='Other',tips='partial',
                                             content='<!DOCTYPE ext>'))]:
            for key,value in overrides.items():
                with patch.dict(src,{key:value}),self.assertRaises(ValueError):
                    self.get()


if __name__=='__main__':
    unittest.main()
