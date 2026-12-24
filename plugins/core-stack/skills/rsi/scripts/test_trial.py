"""Independent non-domain trial using an arithmetic formatter."""
from pathlib import Path
import tempfile
import unittest
import json

import trial


class TrialTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.source = self.d/'formatter'
        self.samples = self.d/'tests'
        self.judge = self.d/'judge.py'
        self.review = self.d/'review.json'
        self.plan = self.d/'plan.json'
        trial.write(self.source/'format.py', 'def fmt(x): return str(x)\n')
        trial.write(self.samples/'case.txt', '1')
        trial.write(self.judge, """from pathlib import Path
import sys, runpy, json
src, data, out = map(Path,sys.argv[1:])
fmt = runpy.run_path(str(src/'format.py'))['fmt']
n = int((data/'case.txt').read_text())
res=dict(goals={'1':fmt(n)=='01'}, guards={'negative':fmt(-n)=='-1'}, holdout={'1':fmt(9)=='09'})
out.write_text(json.dumps(res),encoding='utf8')
""")
        trial.write(self.review, dict(schema='skill-decisions/0.2', mode='propose_only', skill='formatter',
                                      proposals=[dict(ids=['X'])]))
        def edit(new):
            return [dict(file='format.py',before='str(x)',after=new)]
        self.plan_data=dict(schema='skill-trial/0.3', skill='formatter', editable=['format.py'],
                           source_digest=trial.fingerprint(trial.inventory(self.source)),
                           review_sha256=trial.sha(self.review),
                           recipes={'1':dict(ids=['X'],attempts=[edit("'0'+str(x)"),edit("str(x).zfill(2)")])})

    def run_case(self):
        trial.write(self.plan,self.plan_data)
        return trial.trial(self.review,self.plan,self.source,self.samples,self.judge,self.d/'out')

    def test_reject_then_repair(self):
        res = self.run_case()
        self.assertEqual([a['state'] for a in res['attempts']],['rejected','ready_for_review'])
        self.assertEqual(res['attempts'][0]['reasons'], ['negative'])
        self.assertEqual((self.source/'format.py').read_text(),'def fmt(x): return str(x)\n')
        self.assertTrue((self.d/'out/p1-2.patch').is_file())
        with self.assertRaises(FileExistsError):
            self.run_case()

    def test_missing_holdout_and_regression(self):
        before=dict(goals={'1':False,'2':True}, guards={'ok':True})
        after=dict(goals={'1':True,'2':True}, guards={'ok':True})
        self.assertEqual(trial.decide(before,after,{'1'})[0],'needs_evidence')
        after['goals']['2']=False
        self.assertEqual(trial.decide(before,after,{'1'})[0],'rejected')
        with self.assertRaises(ValueError):
            trial.validate_scores(dict(goals={'1':True},guards={'pass':1}),{'1'})

    def test_overlapping_edits_preserve_results(self):
        review=trial.read(self.review)
        review['proposals'].append(dict(ids=['Y']))
        self.review.write_text(json.dumps(review))
        self.plan_data['review_sha256']=trial.sha(self.review)
        self.plan_data['recipes']['2']=dict(ids=['Y'],attempts=[[dict(
            file='format.py',before='str(x)',after="format(x,'02d')")]])
        self.judge.write_text(self.judge.read_text().replace('out.write_text',
            "res['goals']['2']=res['goals']['1']\nres['holdout']['2']=res['holdout']['1']\nout.write_text"))
        res=self.run_case()
        self.assertTrue(all(r['state']=='ready_for_review' for r in res['proposals'].values()))
        self.assertEqual(res['combined']['state'],'rejected')

    def test_stale_review(self):
        self.review.write_text(self.review.read_text()+' ')
        with self.assertRaisesRegex(ValueError,'review changed'):
            self.run_case()

    def test_changed_fixtures_stop_run(self):
        self.judge.write_text(self.judge.read_text()+"\n(data/'case.txt').write_text('2')\n")
        with self.assertRaisesRegex(ValueError,'frozen inputs changed'):
            self.run_case()
        self.assertEqual((self.samples/'case.txt').read_text(),'1')
        self.assertFalse((self.d/'out/result.json').exists())

    def test_outside_edit_forbidden(self):
        bad='../outside.py'
        with self.assertRaisesRegex(ValueError,'outside edit scope'):
            trial.generate(self.source,self.d/'dst',[dict(file=bad,before='',after='x')],[bad])
        self.assertFalse((self.d/'outside.py').exists())


if __name__=='__main__':
    unittest.main()
