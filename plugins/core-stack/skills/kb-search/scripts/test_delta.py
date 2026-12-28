"""Local tests for catalog updates, including data loss and stale results."""
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import kb_catalog as cat
import kb_delta as delta


def doc(name='a',revision=1,word='Initial'):
    return dict(space_id='123',url='https://example.feishu.cn/wiki/'+name,revision=revision,
                parent='manual',xml='<title>Guide</title><h1>'+word+'</h1>')


class Deltas(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'index.db'
        cat.build([doc(),doc('b',1,'Control')],self.path)
        self.cfg=dict(spaces=[dict(id='123',name='manuals')],catalog=str(self.path),type='feishu')

    def apply(self,*rows):
        return delta.apply(rows,self.path,['123'])

    def lookup(self,term):
        return cat.lookup(self.path,['123'],term)

    def test_insert_update_replay_and_stale(self):
        old=self.lookup('Control')
        self.assertEqual(self.apply(doc())['unchanged'],1)
        result=self.apply(doc('a',2,'Revision'),doc('c',3,'Third'))
        self.assertEqual((result['inserted'],result['updated']),(1,1))
        self.assertEqual(self.apply(doc())['stale'],1)
        self.assertEqual(self.lookup('Control'),old)
        self.assertFalse(self.lookup('Initial'))
        self.assertTrue(self.lookup('Third'))
        self.assertTrue(self.lookup('Revision'))

    def test_drop_last_term_and_context(self):
        self.apply(doc('a',2,'New')|dict(context='Winter'))
        self.assertTrue(cat.lookup(self.path,['123'],'New','winter')[doc()['url']][4])
        self.apply(doc('a',3,'Next'))
        self.assertFalse(self.lookup('New'))
        self.assertEqual(cat.lookup(self.path,['123'],'Next','winter')[doc()['url']][4],0)

    def test_delete_and_restore(self):
        self.assertEqual(self.apply(doc('a',2)|{'deleted':True})['removed'],1)
        self.assertFalse(self.lookup('Initial'))
        self.assertEqual(self.apply(doc('a',2))['stale'],1)
        self.assertEqual(self.apply(doc('a',3))['inserted'],1)

    def test_atomic_batch_rollback(self):
        with self.assertRaises(ValueError):
            self.apply(doc('a',2,'Nope'),doc('c')|{'space_id':'999'})
        self.assertTrue(self.lookup('Initial'))
        self.assertFalse(self.lookup('Nope'))
        with self.assertRaises(cat.ET.ParseError):
            self.apply(doc('a',2,'Unclosed')|{'xml':'<h1>'})
        self.assertTrue(self.lookup('Initial'))

    @patch('kb_delta.fetch')
    @patch('kb_delta.kb.call_lark')
    def test_remote_change_only_and_retry(self,cli,fetch):
        row=dict(entity_type='WIKI',result_meta=dict(doc_types='DOCX',update_time=101,
                 url=doc()['url']+'?visible_space_id=123'))
        cli.return_value=dict(results=[row],has_more=False)
        fetch.side_effect=[kb_error(),doc('a',2,'Alpha'),doc('a',3,'Beta')]
        a=delta.recent(self.cfg)
        self.assertEqual((a['failed'],a['pending']),(1,1))
        self.assertEqual(delta.recent(self.cfg)['changed'],1)
        self.assertEqual(delta.recent(self.cfg)['changed'],0)
        row['result_meta']['update_time']=102
        self.assertEqual(delta.recent(self.cfg)['changed'],1)
        self.assertTrue(self.lookup('Beta'))
        self.assertFalse(self.lookup('Alpha'))
        self.assertEqual(fetch.call_count,3)

    @patch('kb_delta.kb.call_lark')
    def test_no_foreign_reads(self,cli):
        with self.assertRaises(ValueError):delta.fetch(self.cfg,doc()['url'],'999')
        with self.assertRaises(ValueError):delta.fetch(self.cfg,'https://bad.invalid/wiki/test','123')
        cli.assert_not_called()

    def test_missing_file_does_not_create_index(self):
        missing=self.path.with_name('other')
        with self.assertRaises(ValueError):delta.apply([],missing,[])
        self.assertFalse(missing.exists())


def kb_error():
    return delta.kb.SearchError('feishu_timeout')


if __name__=='__main__':unittest.main()
