"""A formatter with recurring diagnostics, independent from any profiling producer."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from policy import capture, check_history, evaluate, learn, prioritize, seal
from rsi import prepare, finish, fingerprint


def history(prefix, n=6, target='C'):
    batches=[]
    for i in range(n):
        items=[dict(id=uid,check=kind,priority=5-j) for j,(uid,kind) in
               enumerate(zip('ABCD', ['urgent','manual','automatic','manual']))]
        batches.append(dict(batch=f'b-{prefix}{i}', group=f'g-{prefix}{i}',items=items,
                            outcomes={k:k==target for k in 'ABCD'}))
    return dict(schema='review-history/0.5',skill='formatter',scope='toy',objective='fixed',
                budget=2,batches=batches)


def findings():
    return dict(skill='formatter',schema='skill-findings/0.1',complete=True,
                findings=[dict(x,subject='item '+x['id'], evidence=[{'row':1}])
                          for x in history('q')['batches'][0]['items']])


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.plan=learn(history('development'))
        self.evaluation=evaluate(self.plan,history('validation'))

    def test_end_to_end(self):
        self.assertEqual(self.evaluation['state'],'ready_for_review')
        self.assertEqual(self.evaluation['metrics']['hits'],6)
        self.assertEqual(self.evaluation['metrics']['base_hits'],0)
        data=findings()
        result=prioritize(data,self.evaluation,'fixed','toy')
        self.assertEqual(result['recommended'],['A','C'])
        self.assertEqual(result['before'],['A','B'])
        self.assertEqual(set(result['order']),set('ABCD'))
        self.assertEqual(data,findings())

    def test_protected_items(self):
        data=findings()
        data['findings'][-1]['pinned']=True
        result=prioritize(data,self.evaluation,'fixed','toy')
        self.assertEqual(result['recommended'],result['before'])
        self.assertEqual(result['recommended'],['A','D'])
        data['findings'][1]['pinned']=True
        with self.assertRaises(ValueError):
            prioritize(data,self.evaluation,'fixed','toy')

    def test_missing_or_duplicate_outcome(self):
        data=history('dev')
        del data['batches'][0]['outcomes']['C']
        with self.assertRaises(ValueError): check_history(data)
        data=history('dev')
        data['batches'].append(data['batches'][0])
        with self.assertRaises(ValueError): check_history(data)

    def test_group_isolation(self):
        data=history('holdout')
        data['batches'][0]['group']='g-development0'
        with self.assertRaises(ValueError): evaluate(self.plan,data)
        data=history('holdout')
        data['batches'][0]['batch']='b-development2'
        with self.assertRaises(ValueError): evaluate(self.plan,data)

    def test_across_generations(self):
        for source in ['development','validation']:
            data=history('later')
            data['batches'][0]['batch']='b-'+source+'2'
            with self.assertRaises(ValueError): learn(data,self.evaluation)
            next_plan=learn(history('another'),self.evaluation)
            with self.assertRaises(ValueError): evaluate(next_plan,data)
        self.assertEqual(next_plan['selected'],'incumbent')

    def test_loss_and_insufficient_evidence(self):
        for batches,expected in [(history('negative',target='B'),'rejected'),
                                 (history('few',4),'needs_evidence'),
                                 (history('flat',target='A'),'needs_evidence')]:
            judged=evaluate(self.plan,batches)
            self.assertEqual(judged['state'],expected)
            with self.assertRaises(ValueError):
                prioritize(findings(),judged,'fixed','toy')
        data=history('mixed',10)
        data['batches'][0]['outcomes']=history('bad',1,'B')['batches'][0]['outcomes']
        self.assertEqual(evaluate(self.plan,data)['state'],'rejected')

    def test_equal_dev_keeps_current(self):
        plan=learn(history('flat',target='A'))
        self.assertEqual(evaluate(plan,history('test'))['state'],'no_change')

    def test_frozen_plan_and_scope(self):
        with self.assertRaises(ValueError): evaluate(self.plan,dict(history('test'),budget=1))
        with self.assertRaises(ValueError): prioritize(findings(),self.evaluation,'other','toy')
        with self.assertRaises(ValueError): evaluate(dict(self.plan,selected='other'),history('test'))
        with self.assertRaises(ValueError): prioritize(findings(),dict(self.evaluation,state='edited'),'fixed','toy')
        with self.assertRaises(ValueError): prioritize(dict(findings(),skill='another'),self.evaluation,'fixed','toy')

    def test_outcome_order_not_a_feature(self):
        a=evaluate(self.plan,history('test',target='A'))
        b=evaluate(self.plan,history('test',target='C'))
        self.assertEqual([r['after'] for r in a['results']],[r['after'] for r in b['results']])

    def test_reviewer_feedback(self):
        packet=prepare(findings(),{})
        notes={uid:dict(status='needs_evidence',basis='absent',limit='test',next='collect',references=[])
               for uid in packet['cases']}
        review=finish(packet,dict(packet=fingerprint(packet),decisions=notes,proposals=[]))
        data=capture([('case',packet,review)],'standard',2)
        self.assertEqual(data['batches'][0]['outcomes'],dict.fromkeys('ABCD',False))
        with self.assertRaises(ValueError): capture([('case',packet,dict(review,batch='wrong'))],'standard',2)

    def test_cli_keeps_all_cases(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name,content in [('policy',self.evaluation),('input',findings())]:
                (root/name).write_text(json.dumps(content),encoding='utf8')
            cmd=[sys.executable,'-B',str(Path(__file__).with_name('rsi.py')),'prepare',str(root/'input'),
                 '--policy',str(root/'policy'),'--scope','toy','--objective','fixed','--out',str(root/'run')]
            subprocess.run(cmd,check=True,stdout=subprocess.PIPE)
            packet=json.loads((root/'run/packet.json').read_text(encoding='utf8'))
            self.assertEqual(list(packet['cases']),['A','C','B','D'])
            self.assertEqual(packet['ranking']['recommended'],['A','C'])


if __name__=='__main__':
    unittest.main()
