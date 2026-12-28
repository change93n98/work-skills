import unittest
from review_followup import followup,fingerprint


def scenario():
    f=dict(id='x',subject='Example',scope={'tag':'Set'},check='review',evidence=[dict(input_id='note')])
    scan=dict(schema='skill-findings/0.1',complete=True,skill='llm-prof',inputs=dict(note={}),findings=[f])
    packet=dict(schema='skill-review/0.2',skill='llm-prof',batch='A',cases=dict(x=dict(finding=f)))
    prior=dict(schema='skill-decisions/0.2',skill='llm-prof',batch='A',packet=fingerprint(packet),
               decisions=dict(x=dict(status='partial',basis='seen',limit='unknown',next='test')))
    return scan,packet,prior


class FollowupTests(unittest.TestCase):
    def test_partial_and_resolved(self):
        s,p,r=scenario()
        a=followup(s,p,r)
        self.assertEqual(a['items'][0]['inputs'][0]['identity'],'same_report')
        self.assertEqual(a['items'][0]['next_check'],'test')
        r['decisions']['x']['status']='supported'
        self.assertEqual(followup(s,p,r)['count'],0)

    def test_mismatch(self):
        s,p,r=scenario()
        s['findings'][0]=dict(s['findings'][0],scope=dict(tag='other'))
        with self.assertRaises(ValueError):followup(s,p,r)
        s,p,r=scenario()
        p['extra']='changed'
        with self.assertRaises(ValueError):followup(s,p,r)
