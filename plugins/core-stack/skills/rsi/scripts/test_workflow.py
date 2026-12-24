"""Isolated, non-domain checks for the repository workflow."""
import io
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import workflow as w


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d=Path(tmp.name)
        self.repo=self.d/'repo'
        self.src=self.repo/'plugins/tools/skills/build'
        self.src.mkdir(parents=True)
        (self.src.parents[1]/'plugin.json').write_text('{"name":"tools","disabled":true}')
        (self.src/'SKILL.md').write_text('---\nname: build\ndescription: compile\n---\n')
        self.proof=self.d/'test.log'
        self.proof.write_text('private-proof')
        self.state=self.d/'ledger'
        self.db=w.connect(self.state,self.repo)
        self.addCleanup(self.db.close)
        self.skills=w.discover(self.repo)
        self.cfg=dict(skill='build',scope='v1',objective='fixed',budget=2,measurement='observed',
                      impact_unit='jobs',cost_unit='minutes',impact_floor=.95,cost_weight=.15)

    def findings(self,b):
        items=[dict(id=k,check=k,subject='private-ticket',evidence=[{'line':b}],
                    priority=v,impact=v,estimated_cost=c) for k,v,c in
                    [('package',10,1),('slow',9,12),('fast',8.9,2)]]
        return dict(skill='build',schema='skill-findings/0.1',complete=True,findings=items)

    def sample(self,n,split='dev',group=None,source=None):
        return w.begin(self.db,self.skills,'build','test',n,group or n,
                       self.findings(source or n),self.cfg,split)

    def outcomes(self):
        return {k:dict(actual_cost=c,resolved=(k=='fast')) for k,c in
                [('package',1),('slow',12),('fast',2)]}

    def events(self):
        return w.tasks(self.db,'build')

    def test_catalog_and_checks(self):
        self.assertEqual(w.audit(self.repo,self.skills)['default'],0)
        (self.src/'bad.py').write_text('not python!')
        (self.src/'read.md').write_text('[broken](no.md)')
        audit=w.audit(self.repo,self.skills)
        self.assertEqual(len(audit['skills'][0]['issues']),2)

    def test_repo_state_cannot_leak(self):
        with self.assertRaises(ValueError):w.connect(self.repo/'state',self.repo)

    def test_idempotent_durable_receipts(self):
        self.assertEqual(self.sample('a'),self.sample('a'))
        first=w.complete(self.db,'a','passed',tokens=0,retries=2)
        self.assertEqual(first,w.complete(self.db,'a','passed',tokens=0,retries=2))
        with self.assertRaises(ValueError):w.complete(self.db,'a','failed')
        second=w.connect(self.state,self.repo)
        try:
            self.assertEqual(w.fetch(second,'a')['completion']['tokens'],0)
        finally:second.close()
        self.assertEqual(w.stats(self.events())['tasks'],1)

    def test_disposition_and_rollback(self):
        self.sample('a')
        with self.assertRaises(ValueError):w.disposition(self.db,'a','adopted',self.proof)
        w.complete(self.db,'a','passed')
        w.disposition(self.db,'a','adopted',self.proof)
        w.disposition(self.db,'a','rolled_back',self.proof)
        self.assertEqual(w.stats(self.events())['counts']['rolled_back'],1)

    def test_leakage_blocked_on_entry(self):
        self.sample('a')
        with self.assertRaises(ValueError):self.sample('b','validation',source='a')
        with self.assertRaises(ValueError):self.sample('c','validation',group='a')
        (self.src/'new').write_text('changed')
        with self.assertRaises(ValueError):self.sample('d')
        self.assertEqual(len(self.events()),1)

    def test_incomplete_never_trains(self):
        self.sample('a')
        w.complete(self.db,'a','failed')
        with self.assertRaisesRegex(ValueError,'pending labels'):w.dataset(self.events(),self.cfg)
        with self.assertRaises(ValueError):w.feedback(self.db,'a',{},self.proof)
        w.feedback(self.db,'a',self.outcomes(),self.proof)
        with self.assertRaises(ValueError):w.feedback(self.db,'a',dict(self.outcomes(),slow=dict(
            resolved=False,actual_cost=1)),self.proof)

    def test_cycle_and_redaction(self):
        for split in ('dev','validation'):
            for i in range(6):
                key=split+str(i)
                self.sample(key,split)
                w.complete(self.db,key,'passed',outcomes=self.outcomes(),proof=self.proof)
        res=w.cycle(self.events(),self.cfg,self.d/'trial')
        self.assertEqual(res['state'],'ready_for_review')
        self.assertFalse(res['activated'])
        self.assertNotIn('private-',json.dumps(self.events()))
        self.assertNotIn(b'private-',(self.state/'ledger.sqlite3').read_bytes())

    def test_process_return_and_followup(self):
        event,rc=w.run_check(self.db,self.skills,'build','unit',
                             [sys.executable,'-c',"raise SystemExit(9)",'private-marker'])
        self.assertEqual(rc,9)
        self.assertEqual(w.queue('build',self.events(),self.d/'review')['issues'],1)
        self.assertNotIn('private-marker',json.dumps(self.events()))
        w.run_check(self.db,self.skills,'build','unit',[sys.executable,'-c','pass'])
        self.assertEqual(w.signals('build',self.events())['findings'],[])

    def test_out_of_order_finish(self):
        for ident in 'ab':w.begin(self.db,self.skills,'build','unit',ident,'group')
        w.complete(self.db,'b','passed')
        w.complete(self.db,'a','failed')
        self.assertEqual(len(w.signals('build',self.events())['findings']),1)

    def test_invalid_field_and_private_payload(self):
        rows=self.findings('a')
        rows['findings'][0]['priority']='private-field'
        w.begin(self.db,self.skills,'build','check','x',findings=rows)
        self.assertNotIn('private-field',json.dumps(self.events()))
        with self.assertRaises(ValueError):
            w.begin(self.db,self.skills,'build','check','z','z',rows,self.cfg,'dev')

    def test_two_level_context_in_feedback(self):
        rows=self.findings('a')
        rows['findings'][0]['context']='decode/accelerator'
        w.begin(self.db,self.skills,'build','check','a','a',rows,self.cfg,'dev')
        rows['findings'][0]['context']='/home/account/credentials'
        with self.assertRaises(ValueError):
            w.begin(self.db,self.skills,'build','check','b','b',rows,self.cfg,'dev')

    def test_queue_handoff_and_readonly_decisions(self):
        from rsi import finish
        self.sample('a')
        w.complete(self.db,'a','failed')
        doc=self.d/'evidence.txt'
        doc.write_text('test failed',encoding='utf8')
        q=w.queue('build',self.events(),self.d/'out',sources=[doc])
        packet=w.read(self.d/'out'/'packet.json')
        template=w.read(self.d/'out'/'template.json')
        uid,=q['recommended']
        template['decisions'][uid].update(status='supported',basis='failed',
             limit='one run',next='verify',references=[['test',0]])
        self.assertEqual(finish(packet,template)['counts'],{'supported':1})

    def test_record_package_twice(self):
        args=['--repo',str(self.repo),'--state',str(self.state),'doctor','--record','sample']
        with redirect_stdout(io.StringIO()):
            self.assertEqual(w.main(args),0)
            self.assertEqual(w.main(args),0)
        self.assertEqual(len(self.events()),1)


if __name__=='__main__':
    unittest.main()
