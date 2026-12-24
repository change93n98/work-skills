"""Synthetic formatting diagnostics. Costs are minutes, impact is affected documents."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
import utility as u


def history(prefix='train',n=6):
    data=dict(schema='review-value-history/0.6',skill='format',scope='docs',objective='fixed',
              measurement='observed',impact_unit='documents',cost_unit='minutes',budget=2,
              impact_floor=.95,cost_weight=.15,batches=[])
    for i in range(n):
        items=[dict(id=uid,check=uid,priority=v,impact=v,estimated_cost=cost)
               for uid,v,cost in [('A',100,2),('B',80,10),('C',79,3),('D',10,1)]]
        data['batches'].append(dict(batch=prefix+str(i),group=prefix+'-group-'+str(i),items=items,
            outcomes={r['id']:dict(resolved=r['id'] in ('C','D'),actual_cost=r['estimated_cost']) for r in items}))
    return data


def findings():
    return dict(schema='skill-findings/0.1',complete=True,skill='format',impact_unit='documents',cost_unit='minutes',
                findings=[dict(r,subject=r['id'],evidence=[{'case':'demo'}]) for r in history()['batches'][0]['items']])


class UtilityTests(unittest.TestCase):
    def setUp(self):
        self.h=history()
        self.plan=u.learn(self.h)
        self.val=history('test')
        self.ev=u.evaluate(self.plan,self.val)

    def test_normal_operation(self):
        self.assertEqual(self.ev['state'],'ready_for_review')
        self.assertEqual(self.ev['metrics']['improved'],6)
        sel=u.prioritize(findings(),self.ev,'fixed','docs')
        self.assertEqual(sel['recommended'],['A','C'])
        self.assertEqual(sel['before'],['A','B'])
        self.assertEqual(set(sel['order']), set('ABCD'))
        self.assertTrue(all(0<x['success_estimate']<1 for x in sel['estimates']))

    def test_impact_cost_and_protection(self):
        for change in (dict(impact=20),dict(estimated_cost=11)):
            d=findings()
            d['findings'][2].update(change)
            self.assertEqual(u.prioritize(d,self.ev,'fixed','docs')['recommended'],['A','B'])
        d=findings()
        d['findings'][1]['pinned']=True
        self.assertEqual(u.prioritize(d,self.ev,'fixed','docs')['recommended'],['A','B'])
        d['findings'][3]['pinned']=True
        with self.assertRaises(ValueError):u.prioritize(d,self.ev,'fixed','docs')

    def test_compared_fairly_under_same_cost(self):
        items=findings()['findings']
        items[2]['estimated_cost']=10
        s=u.select(items,self.h,self.plan['model'])
        self.assertEqual(s['recommended'],['A','C'])
        self.assertEqual(u.select(items,self.h,dict(rule='check',rates={},penalty=.05))['recommended'],['A','B'])
        items[2]['estimated_cost']=1
        self.assertEqual(u.select(items,self.h,dict(rule='check',rates={},penalty=.05))['recommended'],['A','C'])

    def test_reject_observed_overrun_even_if_forecast_was_cheap(self):
        for b in self.val['batches']:b['outcomes']['C']['actual_cost']=20
        ev=u.evaluate(self.plan,self.val)
        self.assertEqual(ev['state'],'rejected')
        self.assertEqual(ev['results'][0]['after'],['A','C'])

    def test_history_constraints(self):
        for field,value in [('impact',0),('estimated_cost',float('nan')),('resolved',True)]:
            h=history()
            h['batches'][0]['items'][0][field]=value
            with self.assertRaises(ValueError):u.learn(h)
        for field,value in [('resolved',None),('actual_cost',0)]:
            h=history()
            h['batches'][0]['outcomes']['B'][field]=value
            with self.assertRaises(ValueError):u.learn(h)

    def test_label_and_measured_cost_not_in_features(self):
        old=self.ev['results']
        for b in self.val['batches']:
            for v in b['outcomes'].values():
                v['resolved']=not v['resolved']
                v['actual_cost']+=10
        result=u.evaluate(self.plan,self.val)
        self.assertEqual([x['after'] for x in old],[x['after'] for x in result['results']])
        self.assertEqual(result['state'],'rejected')

    def test_no_unreviewed_activation(self):
        for mode in ['replay','proxy']:
            ev=u.evaluate(u.learn(dict(self.h,measurement=mode)),dict(self.val,measurement=mode))
            self.assertIn('diagnostic_only',ev['reasons'])
            with self.assertRaises(ValueError):u.prioritize(findings(),ev,'fixed','docs')
        with self.assertRaises(ValueError):u.prioritize(dict(findings(),cost_unit='hours'),self.ev,'fixed','docs')
        with self.assertRaises(ValueError):u.prioritize(findings(),self.ev,'other','docs')
        with self.assertRaises(ValueError):u.evaluate(dict(self.plan,selected='change'),self.val)
        self.assertEqual(u.evaluate(self.plan,history('tiny',1))['state'],'needs_evidence')

    def test_group_and_ancestor_leakage(self):
        for k in ('batch','group'):
            h=history('fresh')
            h['batches'][0][k]=self.h['batches'][0][k]
            with self.assertRaises(ValueError):u.evaluate(self.plan,h)
            with self.assertRaises(ValueError):u.learn(h,self.ev)
            with self.assertRaises(ValueError):u.evaluate(u.learn(history('third'),self.ev),h)

    def test_never_override_declared_scope_or_budget(self):
        for key,val in [('budget',1),('scope','other'),('objective','false'),('impact_floor',.5)]:
            with self.assertRaises(ValueError):
                u.prioritize(dict(findings(),**{key:val}),self.ev,'fixed','docs')

    def test_empty_and_small_batches(self):
        h=history('empty')
        for b in h['batches']:b.update(items=[],outcomes={})
        self.assertEqual(u.evaluate(self.plan,h)['metrics']['base']['slots'],0)
        self.assertEqual(u.select([],h,self.plan['model'])['recommended'],[])

    def test_cli_prepare(self):
        with TemporaryDirectory() as tmp:
            d=Path(tmp)
            for name,content in [('data',findings()),('plan',self.ev)]:
                (d/name).write_text(json.dumps(content),encoding='utf8')
            cmd=[sys.executable,'-B',str(Path(__file__).with_name('rsi.py')),'prepare',str(d/'data'),
                 '--policy',str(d/'plan'),'--objective','fixed','--scope','docs','--out',str(d/'run')]
            subprocess.run(cmd,check=True,capture_output=True)
            packet=json.loads((d/'run/packet.json').read_text(encoding='utf8'))
            self.assertEqual(list(packet['cases']),['A','C','B','D'])
            self.assertEqual(packet['ranking']['recommended'],['A','C'])


if __name__=='__main__':
    unittest.main()
