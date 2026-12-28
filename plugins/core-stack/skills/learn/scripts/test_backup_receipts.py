"""Publication is only recorded as indexed once an enabled space backup has caught up."""
import sys
from pathlib import Path
import tempfile
from contextlib import closing
from unittest.mock import patch
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_archive import RULES,FakeWiki,sample
import learn_archive as ar
import learn_feedback
import kb_space
from learn_input import rsi


class BackupReceipts(unittest.TestCase):
    def test_pending_reuses_page_and_confirms_revision(self):
        api=FakeWiki()
        api.src=dict(space_backup={'enabled':True})
        doc=ar.plan(dict(knowledge=[sample()]),'x',RULES,'verified','Checked')
        pin=rsi.fingerprint(doc)
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            path=state/'learn/archive.sqlite3'
            with patch('kb_space.update',side_effect=[dict(status='pending'),dict(status='current',seq=5)]):
                with self.assertRaises(ValueError):ar.archive(doc,pin,RULES,api,path)
                with closing(ar.history(path)) as db:
                    self.assertEqual(db.execute("SELECT state FROM journal").fetchone()[0],"verified")
                response=ar.archive(doc,pin,RULES,api,path)
            self.assertFalse(response['created'])
            self.assertEqual(api.writes,1)
            report=dict(knowledge=[sample()],skills=[],deferred=[],counts={})
            fb=learn_feedback.annotate(report,state)
            self.assertEqual(fb["knowledge"][0]['archive']['backup_seq'],5)

    def test_disabled_backup_preserves_basic_publishing(self):
        api=FakeWiki()
        api.src={}
        doc=ar.plan(dict(knowledge=[sample()]),'x',RULES,'verified','Checked')
        with tempfile.TemporaryDirectory() as tmp,patch('kb_space.update') as hook:
            ar.archive(doc,rsi.fingerprint(doc),RULES,api,Path(tmp)/'test.db')
            hook.assert_not_called()


if __name__=='__main__':unittest.main()
