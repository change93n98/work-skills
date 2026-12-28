from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import learn_feedback as fb
import learn
from learn_archive import history


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root=Path(d.name)
        (self.root/'learn').mkdir()

    def report(self):
        return dict(skills=[dict(id='abc',tasks=['first'],skill='gardening')],
                    knowledge=[dict(id='x')],counts={},deferred=[])

    def event(self,status):
        with closing(sqlite3.connect(self.root/'learn/feedback.sqlite3')) as db,db:
            db.execute('CREATE TABLE IF NOT EXISTS decisions(skill TEXT,item TEXT,task TEXT,version TEXT,action TEXT)')
            db.execute('INSERT INTO decisions VALUES(?,?,?,?,?)',('gardening','abc','first','1',status))

    def test_only_same_adopted_task_suppressed(self):
        self.event('adopted')
        r=fb.annotate(self.report(),self.root)
        self.assertEqual((len(r['skills']),len(r['adopted'])),(0,1))
        new=self.report()
        new['skills'][0]['tasks'].append('second')
        self.assertEqual(len(fb.annotate(new,self.root)['skills']),1)
        other=self.report()
        other['skills'][0]['skill']='elsewhere'
        self.assertEqual(len(fb.annotate(other,self.root)['skills']),1)
        self.event('rolled_back')
        self.assertEqual(len(fb.annotate(self.report(),self.root)['skills']),1)

    def test_rendered_archives_do_not_look_new(self):
        doc=dict(scope='session',only='both',counts=dict(knowledge=1,skills=0,linked=0,archived=1),
                 tasks=[],knowledge=[dict(title='Label',id='one',skill='helper',basis='confirmed',
                 target='garden',action='x',test='y',limit='z',evidence=['case'],
                 disposition='draft',category='method',archive=dict(status='verified',
                 url='https://example.feishu.cn/wiki/book',revision='1'))],held=[],skills=[],deferred=[])
        text=learn.render(doc).decode('utf8')
        self.assertIn('已归档 · 已验证',text)
        self.assertNotIn('新草案',text)

    def test_archived_pending_stays_distinct_from_verified(self):
        with closing(history(self.root/'learn/archive.sqlite3')) as db,db:
            for i,state in enumerate(('indexed','reserved')):
                db.execute('INSERT INTO journal(pin,item,status,state,url) VALUES(?,?,?,?,?)',
                           (str(i),'x','pending' if i==0 else 'resolved',state,'url-'+str(i)))
        item=fb.annotate(self.report(),self.root)['knowledge'][0]
        self.assertEqual(item['archive']['status'],'pending')
        self.assertEqual(item['archive']['url'],'url-0')
