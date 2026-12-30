import copy
import importlib.util
import unittest
from pathlib import Path

path=Path(__file__).resolve().parents[1]/'plugins/core-stack/skills/verify-numbers/scripts/paired.py'
spec=importlib.util.spec_from_file_location('paired',path)
paired=importlib.util.module_from_spec(spec)
spec.loader.exec_module(paired)


def example():
    return dict(schema='paired-observations/1',primary='cost',guard='yield',
                metrics={'cost':dict(direction='lower',unit='s'),'yield':dict(direction='higher',unit='t')},
                rows=[dict(group='small',case='one',metrics={'cost':[3,2],'yield':[4,2]}),
                      dict(group='large',case='one',metrics={'cost':[5,4],'yield':[4,6]})])


class PairedTests(unittest.TestCase):
    def test_keep_scopes_and_opposite_directions_separate(self):
        report=paired.summarize(example())
        self.assertEqual(report['groups']['small']['divergent'],['one'])
        self.assertEqual(report['groups']['small']['guard_worse'],['one'])
        self.assertFalse(report['groups']['large']['divergent'])
        self.assertEqual(report['verdict'],'descriptive_only')
        self.assertNotIn('comparison',report)

    def test_equal_is_not_gain(self):
        e=example()
        e['rows'][0]['metrics']['cost']=[1,1]
        group=paired.summarize(e)['groups']['small']
        self.assertEqual(group['counts']['cost']['equal'],1)
        self.assertFalse(group['divergent'])
        self.assertEqual(group['guard_worse'],['one'])

    def test_missing_or_reused_pair_and_invalid_numbers(self):
        for wrong in ([None,0],[True,3],[3,float('inf')],[2],['bad',3]):
            e=example()
            e['rows'][0]['metrics']['cost']=wrong
            with self.assertRaises(ValueError):paired.summarize(e)
        e=example()
        e['rows'].append(copy.deepcopy(e['rows'][0]))
        with self.assertRaises(ValueError):paired.summarize(e)
        with self.assertRaises(ValueError):paired.unique([('x',1),('x',2)])
