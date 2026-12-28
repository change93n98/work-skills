"""Verify the public scope selection and temporal boundary on local fixtures."""
from contextlib import closing
from pathlib import Path
import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import learn
import learn_impact as impact


class FeedbackScopeTests(unittest.TestCase):
    def view(self,scope,verdict='harmful',kind='observed'):
        note=dict(item='note',skill='maker',revision='1',matched_tasks=1,applied_tasks=1,
                  outcomes=[dict(kind=kind,distinct_inputs=1,counts={verdict:1},next='review')])
        failed=dict(item='change',pin='a'*64,kind='observed',next='review',skill='maker',
                    metric='bad',version='v2',unit='count',direction='lower',margin=0,
                    counts={'guard_failed':1},tasks=['followup'])
        evidence=dict(knowledge=[note],changes=[failed],adoptions=[])
        result=dict(only=scope,skills=[],deferred=[],held=[],counts=dict(knowledge=0,linked=0,skills=0,held=0),
                    impact=evidence,scope='task',tasks=[],knowledge=[])
        impact.recheck(result)
        return result

    def test_knowledge_preserves_negative_feedback_without_skill_drafts(self):
        for value in ('harmful','mixed'):
            with self.subTest(value):
                result=self.view('knowledge',value)
                self.assertEqual(result['counts']['held'],1)
                self.assertEqual(result['held'][0]['topic'],'note')
                self.assertFalse(result['skills'])

    def test_skill_only_and_synthetic_limits(self):
        result=self.view('skill')
        self.assertTrue(result['skills'])
        self.assertFalse(result['held'])
        self.assertFalse(self.view('knowledge',kind='synthetic')['held'])

    def test_replay_disclaimer_also_for_knowledge_only(self):
        result=self.view('knowledge',kind='replay')
        result['impact']['changes']=[]
        self.assertIn('历史重放可验证',learn.render(result).decode('utf8'))

    def test_direct_lookup_uses_start_marker(self):
        with tempfile.TemporaryDirectory() as folder:
            state=Path(folder)
            k=state/'knowledge'
            (k/'open').mkdir(parents=True)
            task='direct-'+'2'*20
            url='https://example.feishu.cn/wiki/Page'
            with closing(sqlite3.connect(k/'knowledge.sqlite3')) as db,db:
                db.execute("CREATE TABLE reviews(task,status,ended)")
                db.execute("INSERT INTO reviews VALUES(?,'passed',300)",(task,))
                db.execute("CREATE TABLE observations(task,data)")
                db.execute("INSERT INTO observations VALUES(?,?)",(task,json.dumps(dict(refs=[dict(location=url,revision='3')]))))
            (state/'learn').mkdir()
            with closing(sqlite3.connect(state/'learn/archive.sqlite3'))as db,db:
                db.execute('CREATE TABLE journal(item,status,state,url,revision,updated)')
                db.execute("INSERT INTO journal VALUES('note','verified','indexed',?,'3',200)",(url,))
            marker=k/'open'/task
            marker.touch()
            os.utime(marker,(100,100))
            self.assertEqual(impact.capture(state,task)['eligible'],0)
            self.assertFalse(impact.report(state)['knowledge'])


if __name__=='__main__':
    unittest.main()
