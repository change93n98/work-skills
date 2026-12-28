"""Offline tests for the optional local Codex skill-use adapter."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import rsi_auto as auto


class AutoTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d=Path(tmp.name).resolve()
        self.repo=d/'repo'
        self.state=d/'state'
        self.paths=[]
        for s in ('build','rsi'):
            path=self.repo/'plugins/test/skills'/s/'SKILL.md'
            path.parent.mkdir(parents=True)
            path.write_text('---\nname: '+s+'\ndescription: smoke\n---\n',encoding='utf8')
            self.paths.append(path)
        (self.repo/'plugins/test/plugin.json').write_text('{"name":"test"}',encoding='utf8')
        self.foreign=d/'other/build/SKILL.md'
        self.foreign.parent.mkdir(parents=True)
        self.foreign.write_bytes(self.paths[0].read_bytes())

    def test_foreign_or_catalog_is_not_usage(self):
        self.assertEqual(auto.start(self.repo,self.state,[self.foreign,self.paths[0].parent]),{})
        self.assertFalse(self.state.exists())

    def test_distinct_use_and_retry_safe_finish(self):
        grouped=auto.start(self.repo,self.state,self.paths+self.paths+[self.foreign])
        self.assertEqual(set(grouped),{'build','rsi'})
        ids=list(grouped.values())
        self.assertEqual(len(auto.end(self.repo,self.state,ids,'passed')),2)
        auto.end(self.repo,self.state,ids,'passed')
        self.assertFalse((self.state/'auto-review').exists())
        again=auto.start(self.repo,self.state,self.paths)
        self.assertNotEqual(again['build'],grouped['build'])
        db=auto.w.connect(self.state,self.repo)
        try:
            self.assertEqual(len(auto.w.tasks(db,'rsi')),2)
            self.assertIsNone(auto.w.fetch(db,again['build'])['completion'])
        finally:db.close()

    def test_actual_failures_and_corrections_issue_a_packet(self):
        for status,retries,corrections in [('failed',0,0),('blocked',0,0),('passed',2,0),('passed',0,1)]:
            task=auto.start(self.repo,self.state,[self.paths[0]])['build']
            first=auto.end(self.repo,self.state,[task],status,retries,corrections)
            self.assertEqual(first,auto.end(self.repo,self.state,[task],status,retries,corrections))
            self.assertTrue((Path(first[0]['review']['out'])/'packet.json').is_file())
            with self.assertRaises(ValueError):
                auto.end(self.repo,self.state,[task],'passed',3,3)

    def test_never_finishes_manual_tasks(self):
        db=auto.w.connect(self.state,self.repo)
        try:
            auto.w.begin(db,auto.w.discover(self.repo),'build','manual',task='manual')
        finally:db.close()
        with self.assertRaises(ValueError):
            auto.end(self.repo,self.state,['manual'],'failed')


if __name__=='__main__':
    unittest.main()
