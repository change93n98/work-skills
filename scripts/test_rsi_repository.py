"""Read-only package discovery and isolated workflow smoke tests, without invoking domain tools."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
CLI=ROOT/'scripts/rsi.py'


class RepositoryWorkflowTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)

    def cli(self,*args,rc=0):
        proc=subprocess.run([sys.executable,'-B',str(CLI),'--state',str(self.root/'state'),*args],
                            cwd=self.root,capture_output=True,encoding='utf8',env={**os.environ,'PYTHONUTF8':'1'})
        self.assertEqual(proc.returncode,rc,proc.stderr)
        return json.loads(proc.stdout)

    def test_all_repository_skills_can_record(self):
        catalog=self.cli('doctor','--record','check01')
        self.assertEqual(catalog['failed'],0)
        self.cli('doctor','--record','check01')
        state=self.cli('status')
        expected={f.parent.name for f in (ROOT/'plugins').glob('*/skills/*/SKILL.md')}
        self.assertEqual(set(state),expected)
        self.assertTrue(expected)
        for skill in expected:
            self.assertEqual(state[skill]['tasks'],1)
            self.assertEqual(state[skill]['counts']['passed'],1)

    def test_separate_processes_queue_and_recheck(self):
        args=['run','--skill','rsi','--check','smoke','--',sys.executable,'-c']
        self.cli(*args,'raise SystemExit(3)',rc=3)
        report=self.cli('queue','--skill','rsi','--out',str(self.root/'failed'))
        self.assertEqual(report['issues'],1)
        self.assertTrue((self.root/'failed/packet.json').is_file())
        self.cli(*args,'pass')
        self.assertEqual(self.cli('status','--skill','rsi')['rsi']['signals'],0)

    def test_learn_aliases_and_scope(self):
        data={'schema':'learn-session/0.1','tasks':[dict(task='source-a',skill='demo',
               status='passed',events=[dict(kind='method',scope='summer',topic='seeds',
               evidence='case 1',observation='dry',action='water',result='growth',
               verification='two plots',repeatable=True,step='day one')])]}
        for channel in ('knowledge','skill'):
            proc=subprocess.run([sys.executable,'-B',str(CLI),'/learn',channel,'task','source-a',
                  '--input','-','--state',str(self.root/'state')],input=json.dumps(data).encode(),
                  cwd=self.root,capture_output=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            counts=json.loads(proc.stdout)['counts']
            self.assertEqual(counts['skills'],int(channel=='skill'))
            self.assertEqual(counts['knowledge'],int(channel=='knowledge'))

    def test_stage_entry_points(self):
        for command in ('review','policy','utility','trial','release','learn','knowledge','reduce'):
            subprocess.run([sys.executable,'-B',str(CLI),command,'--help'],cwd=self.root,
                           check=True,capture_output=True)

    def test_result_commands(self):
        self.cli('begin','--skill','handoff','--check','example','--task','fixture-one')
        self.cli('end','--task','fixture-one','--status','passed','--mode','fixture','--issue','case-one')
        result=self.cli('result','--task','fixture-one')
        self.assertEqual(result['schema'],'skill-result/0.3')
        self.assertEqual(self.cli('status','--skill','handoff')['handoff']['signals'],1)
        proof=self.root/'review.txt'
        proof.write_text('independent simulated review')
        self.cli('resolve','--task','fixture-one','--key',result['observations'][0]['key'],
                 '--proof',str(proof),'--decision','dismissed')
        self.assertEqual(self.cli('status','--skill','handoff')['handoff']['signals'],0)


if __name__=='__main__':
    unittest.main()
