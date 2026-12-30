"""Adapter, local knowledge, CLI and Learn share one receipt per work task."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import rsi_auto as auto
import knowledge


class FlowTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d=Path(tmp.name).resolve()
        self.repo=self.d/'repo'
        self.state=self.d/'state'
        self.path=self.repo/'plugins/sample/skills/gardener/SKILL.md'
        self.path.parent.mkdir(parents=True)
        self.path.write_text('---\nname: gardener\ndescription: demo\n---\n')
        (self.repo/'plugins/sample/plugin.json').write_text('{"name":"sample"}')
        self.raw=self.d/'input'
        self.proof=self.d/'proof'
        self.measurement=self.d/'measure'
        self.raw.write_bytes(b'private-input')
        self.proof.write_bytes(b'private-result')
        self.url='https://example.feishu.cn/wiki/Garden'
        (self.state/'learn').mkdir(parents=True)
        with closing(sqlite3.connect(self.state/'learn/archive.sqlite3')) as db,db:
            db.execute('CREATE TABLE journal(item,status,state,url,revision,updated)')
            db.execute("INSERT INTO journal VALUES('mint','verified','indexed',?,'2',101)",(self.url,))

    def submit(self,stage,lookup=False,observed='yes'):
        task=auto.start(self.repo,self.state,[self.path],'agy')['gardener']
        if lookup:
            report=dict(query='Garden',sources=dict(scope=dict(mode='cloud',status='ok',
                hits=[dict(match='body',url=self.url,excerpt='Do not store this text',revision='2')])))
            knowledge.kr.capture(task,report,dict(scope={'type':'feishu'}),self.state/'knowledge')
        data=dict(schema='skill-effect/1',task=task,skill='gardener',mode='replay',
            sample_sha256=hashlib.sha256(self.raw.read_bytes()).hexdigest(),
            artifact_sha256=hashlib.sha256(self.proof.read_bytes()).hexdigest(),
            target='knowledge',protocol='garden',role='auto',times_ns=[stage]*3,guards=dict(complete=True),
            controls_sha256='9'*64,judge_sha256='8'*64,expected=dict(verified='yes'),observed=dict(verified=observed))
        self.measurement.write_text(json.dumps(data))
        kw=dict(mode='replay',sample=self.raw,artifact=self.proof,effect=self.measurement,
                used=['mint'] if lookup else [])
        reply,=auto.end(self.repo,self.state,[task],'passed',**kw)
        self.assertEqual([reply],auto.end(self.repo,self.state,[task],'passed',**kw))
        self.assertIn('active_releases',reply['activity'])
        self.assertNotIn('private-',json.dumps(reply))
        return task,reply['effect']

    def cli(self,*args):
        proc=subprocess.run([sys.executable,'-I','-B',str(Path(__file__).with_name('rsi.py')),*map(str,args)],
            capture_output=True,env=dict(os.environ,KB_REVIEW_OFFLINE='1'),timeout=30)
        self.assertEqual(proc.returncode,0,proc.stderr[-300:])
        return json.loads(proc.stdout)

    def test_automatic_link_and_scoped_learn(self):
        a,_=self.submit(10000000)
        b,new=self.submit(8000000,True,'no')
        self.assertEqual(new['reference'],a)
        self.assertEqual(new['comparison']['verdict'],'new_errors')
        effects=self.cli('effects','--state',self.state,'report','--task',b)
        self.assertEqual(effects['activity'][0]['applied'],1)
        self.assertEqual(effects['summaries'][0]['faster'],0)
        self.assertEqual(effects,self.cli('/learn','effects','--state',self.state,'report','--task',b))
        report=self.cli('/learn','task',b,'--state',self.state,'--out',self.d/'review')
        bundle=json.loads(Path(report['report']).with_name('proposals.json').read_text(encoding='utf8'))
        self.assertEqual(bundle['effects'],effects)
        self.assertTrue(any(item['topic']=='mint' for item in bundle['held']))
        self.assertEqual([r['task'] for r in bundle['tasks']],[b])
        self.assertNotIn('Do not store',json.dumps(bundle))

    def test_malformed_optional_file_can_be_repaired(self):
        t=auto.start(self.repo,self.state,[self.path])['gardener']
        self.measurement.write_text('{}')
        with self.assertRaises(ValueError):
            auto.end(self.repo,self.state,[t],'passed',sample=self.raw,artifact=self.proof,effect=self.measurement)
        saved,=auto.end(self.repo,self.state,[t],'passed')
        self.assertEqual(saved['status'],'passed')
        self.assertFalse(self.cli('effects','--state',self.state,'report')['summaries'])

    def test_no_measurement_still_tracks_adopted_build(self):
        with closing(sqlite3.connect(self.state/'learn/feedback.sqlite3')) as db,db:
            db.execute('CREATE TABLE releases(skill,item,version,pin,old_rev,new_rev)')
            db.execute('CREATE TABLE decisions(skill,item,task,pin,action,at)')
            t=auto.start(self.repo,self.state,[self.path])['gardener']
            with closing(auto.w.connect(self.state,self.repo)) as ledger:
                rev=auto.w.fetch(ledger,t)['receipt']['revision']
            db.execute('INSERT INTO releases VALUES(?,?,?,?,?,?)',('gardener','sort','v2','5'*64,'4'*64,rev))
            db.execute('INSERT INTO decisions VALUES(?,?,?,?,?,?)',('gardener','sort','origin','5'*64,'adopted',66))
        row,=auto.end(self.repo,self.state,[t],'passed',mode='fixture')
        self.assertEqual(row['activity']['active_releases'],1)
        report=self.cli('effects','--state',self.state,'report')
        self.assertFalse(report['comparisons'])
        self.assertEqual(report['followups'][0]['target'],'skill')
        self.assertEqual(report['followups'][0]['tasks'],1)


if __name__=='__main__':
    unittest.main()
