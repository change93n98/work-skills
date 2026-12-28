import unittest
from copy import deepcopy
from compare_replay import compare


def example():
    f='b'*64
    return dict(schema='skill-findings/0.1',skill='llm-prof',complete=True,stats=dict(issues=1),
                inputs={f:dict(rank=0,source_sha256='c'*64,platform='test',stage='d',start='2',end='5',
                               rules_version='4',rules_sha256='a'*64,paths=['old'])},
                findings=[dict(id='one',priority=7,evidence=[dict(input_id=f)])])


class ReplayTests(unittest.TestCase):
    def test_only_path_ignored(self):
        x=example()
        y=deepcopy(x)
        next(iter(y['inputs'].values()))['paths']=['new']
        self.assertEqual(compare(x,y)['state'],'identical')
        for field,value in [('rank',1),('rules_version','5'),('end','9'),('source_sha256','e'*64)]:
            z=deepcopy(y)
            next(iter(z['inputs'].values()))[field]=value
            self.assertEqual(compare(z,y)['state'],'different')
        y['findings'][0]['priority']=6
        self.assertEqual(compare(x,y)['state'],'different')

    def test_unknown_and_rejected(self):
        x=example()
        del next(iter(x['inputs'].values()))['rank']
        self.assertEqual(compare(x,x)['state'],'identity_unknown')
        x['complete']=False
        with self.assertRaises(ValueError):compare(x,x)
