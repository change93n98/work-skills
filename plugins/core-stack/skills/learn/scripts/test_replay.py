import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import learn
import learn_archive
import learn_checks as checks
import learn_map
import portfolio
from test_learn import event, task


class Replay(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.task=task('a','grower',[event()])
        self.task.update(source='session',observations=[],prior_items={})
        self.args=SimpleNamespace(sample=[],artifact=[],checks=[])
        self.note=dict(schema='learn-checks/1',task='a',skill='grower',mode='replay',checks={'size':True})
        for name in ('sample','artifact'):
            path=self.root/name
            path.write_text(name)
            getattr(self.args,name).append('a='+str(path))
            self.note[name+'_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
        self.proof=self.root/'proof.json'
        self.args.checks=['a='+str(self.proof)]
        self.save()

    def save(self):
        self.proof.write_text(json.dumps(self.note))

    def apply(self):
        checks.bind([self.task],self.args)
        data=learn.derive([self.task],'task','both')
        data['regressions']=checks.attach(data,[self.task])
        return data

    def test_require_owned_nonempty_evidence(self):
        for k,v in (('mode','live'),('skill','writer'),('task','other'),('checks',{}),('checks',{'x':1})):
            old=self.note[k]; self.note[k]=v; self.save()
            with self.assertRaises(ValueError):self.apply()
            self.note[k]=old
        self.save()
        (self.root/'sample').write_text('other')
        with self.assertRaises(ValueError):self.apply()

    def test_reject_mislabeled_receipt(self):
        self.task.update(source='ledger',task_result=dict(self.note,mode='live'))
        with self.assertRaises(ValueError):self.apply()

    def test_no_evidence_is_not_a_pass(self):
        self.args.sample=[]
        with self.assertRaises(ValueError):self.apply()
        self.args.artifact=[];self.args.checks=[]
        data=self.apply()
        p=portfolio.collect({'grower'},[data])
        self.assertEqual(p['covered'],0)
        self.assertFalse(portfolio.gate(p,['grower'],1)['passed'])

    def test_negative_guard_withholds_and_propagates(self):
        self.note['checks']['quality']=False;self.save()
        data=self.apply()
        self.assertFalse(data['knowledge'] or data['skills'])
        self.assertEqual(len(data['held']),1)
        result=portfolio.collect({'grower'},[data])
        self.assertEqual(result['skills']['grower']['gate'],'review')
        self.assertFalse(portfolio.gate(result,[],0)['passed'])

    def test_task_ids_cannot_inflate_coverage(self):
        data=self.apply()
        self.assertEqual(len(data['regressions']['grower']['cases'][0]['checks']),1)
        self.assertNotIn(str(self.root),json.dumps(data))
        report=portfolio.collect({'grower','baker'},[data,data])
        self.assertEqual((report['covered'],report['distinct_inputs']),(1,1))
        self.assertEqual(portfolio.gate(report,['baker'],1)['required_missing'],['baker'])
        self.assertTrue(portfolio.gate(report,['grower'],1)['passed'])
        self.assertFalse(portfolio.gate(report,['grower'],2)['passed'])
        self.note['checks']['quality']=False;self.save()
        with self.assertRaises(ValueError):portfolio.collect({'grower'},[data,self.apply()])

    def test_fixtures_are_separate(self):
        self.note['mode']='fixture';self.save()
        data=self.apply()
        self.assertTrue(data['knowledge'][0]['controlled_only'])
        with self.assertRaisesRegex(ValueError,'independent confirmation'):
            learn_archive.plan(data,data['knowledge'][0]['id'],{},'verified','record')
        result=portfolio.collect({'grower'},[data])
        self.assertEqual((result['covered'],result['distinct_inputs']),(0,0))
        self.assertEqual(result['skills']['grower']['gate'],'fixture_only')

    def test_evidence_is_not_an_observed_effect(self):
        data=self.apply()
        metric=dict(kind='observed',skill='grower',metric='cost',version='next',
                    counts={'worse':1},distinct_inputs=1)
        result=portfolio.collect({'grower'},[data],dict(changes=[metric]))
        self.assertEqual(result['covered'],0)
        self.assertFalse(portfolio.gate(result,[],1)['passed'])

    def test_diversity_preserves_higher_priority_and_all_proposals(self):
        data={'skills':[dict(skill=k,priority=2,id=i) for i,k in enumerate(('a','a','a'))],
              'deferred':[dict(skill='b',priority=2,id=4),dict(skill='a',priority=3,id=5)]}
        checks.distribute(data)
        self.assertEqual([x['id'] for x in data['skills']],[5,0,4])
        self.assertEqual(len(data['deferred']),2)

    def test_private_map_is_not_used_for_isolated_states(self):
        with patch.object(learn_map,'DEFAULT',self.root/'broken'):
            learn_map.DEFAULT.write_text('invalid')
            facts=self.root/'facts.json'
            facts.write_text(json.dumps(dict(schema='learn-session/0.1',tasks=[task()])))
            with patch('builtins.print'):
                self.assertEqual(learn.main(['session','--input',str(facts),'--state',str(self.root)]),0)
