"""Local promotion and rollback tests with a synthetic text formatting skill."""
from pathlib import Path
import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import release
import trial


class ReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        root = Path(cls.temp.name)
        cls.run_path = root/'trial'
        cls.plan = root/'plan.json'
        cls.review = root/'review.json'
        src, samples, judge = root/'formatter', root/'samples', root/'judge.py'
        trial.write(src/'style.txt','left')
        trial.write(src/'limits.txt','limit')
        trial.write(samples/'expected','right')
        trial.write(judge, """from pathlib import Path
import json, sys
src, data, result = map(Path,sys.argv[1:])
ok=(src/'style.txt').read_text()==(data/'expected').read_text()
result.write_text(json.dumps(dict(goals={'1':ok}, guards={'limits':(src/'limits.txt').read_text()=='limit'},
    holdout={'1':(src/'extra.txt').is_file()})),encoding='utf8')
""")
        trial.write(cls.review,dict(schema='skill-decisions/0.2',skill='formatter',mode='propose_only',
                                    proposals=[dict(ids=['format'])]))
        trial.write(cls.plan,dict(schema='skill-trial/0.3',skill='formatter',
             source_digest=trial.fingerprint(trial.inventory(src)),review_sha256=trial.sha(cls.review),
             editable=['style.txt','extra.txt'],recipes={'1':dict(ids=['format'],attempts=[[
                dict(file='style.txt',before='left',after='right'),
                dict(file='extra.txt',before='',after='backup')]])}))
        trial.trial(cls.review,cls.plan,src,samples,judge,cls.run_path)

    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.store=self.root/'versions'
        self.store.mkdir()
        self.live=self.root/'active'
        self.bundle=self.store/'v1'
        trial.clone(self.run_path/'baseline', self.live)
        self.before=trial.inventory(self.live)

    def prepare(self,check=None, run=None):
        rec=release.prepare(run or self.run_path,self.plan,self.review,self.live,self.store,'v1',check)
        self.pin=rec['pin']

    def switch(self,action,check=None):
        return release.switch(self.bundle,self.live,self.pin,action,check)

    def test_round_trip_and_repeat(self):
        self.prepare()
        self.assertEqual(self.switch('status')['state'],'before')
        self.assertEqual(self.switch('apply')['state'],'after')
        self.assertEqual(self.switch('apply')['operation'],'no_change')
        self.assertEqual(trial.inventory(self.live),trial.inventory(self.run_path/'p1-1'))
        self.switch('rollback')
        self.assertEqual(trial.inventory(self.live),self.before)
        self.assertFalse((self.live/'extra.txt').exists())
        self.switch('apply')
        self.assertEqual(len(list((self.bundle/'events').glob('*.json'))),3)

    def test_refuse_modified_file_and_preserve_new_work(self):
        self.prepare()
        self.switch('apply')
        (self.live/'extra.txt').write_text('manual edit')
        self.assertEqual(self.switch('status')['state'],'drift')
        with self.assertRaises(ValueError):
            self.switch('rollback')
        self.assertEqual((self.live/'extra.txt').read_text(),'manual edit')

    def test_pin_and_target_binding(self):
        self.prepare()
        with self.assertRaises(ValueError):
            release.switch(self.bundle,self.live,'wrong','apply')
        with self.assertRaises(ValueError):
            release.switch(self.bundle,self.run_path/'baseline',self.pin,'apply')
        with self.assertRaises(ValueError):
            self.prepare()

    def test_refuse_tampered_trial(self):
        run=self.root/'altered'
        trial.clone(self.run_path,run)
        (run/'p1-1'/'extra.txt').write_text('unverified change')
        with self.assertRaisesRegex(ValueError,'candidate drift'):
            self.prepare(run=run)
        self.assertFalse(self.bundle.exists())

    def test_refuse_changed_trial_samples(self):
        run=self.root/'altered'
        trial.clone(self.run_path,run)
        (run/'samples'/'expected').write_text('changed')
        with self.assertRaisesRegex(ValueError,'samples changed'):
            self.prepare(run=run)

    def test_refuse_failed_trial(self):
        run=self.root/'failed'
        trial.clone(self.run_path,run)
        result=trial.read(run/'result.json')
        result['proposals']['1']['state']='needs_evidence'
        (run/'result.json').write_text(json.dumps(result))
        with self.assertRaises(ValueError):
            self.prepare(run=run)

    def test_refuse_edited_backup(self):
        self.prepare()
        (self.bundle/'before'/'style.txt').write_text('untrusted')
        with self.assertRaisesRegex(ValueError,'snapshot drift'):
            self.switch('apply')
        self.assertEqual(trial.inventory(self.live),self.before)

    def test_failed_validation_restores_prior_side(self):
        checker=self.root/'check.py'
        trial.write(checker, 'raise SystemExit(1)')
        self.prepare(checker)
        with self.assertRaises(ValueError):
            self.switch('apply')
        with self.assertRaises(subprocess.CalledProcessError):
            self.switch('apply',checker)
        self.assertEqual(trial.inventory(self.live),self.before)
        self.assertFalse((self.bundle/'pending.json').exists())
        self.assertEqual(trial.read(next((self.bundle/'events').glob('*.json')))['outcome'],'restored')

    def test_failed_write_does_not_leave_mixed_versions(self):
        self.prepare()
        original=release.replace_file
        def fail(target,snapshot,name,*rest):
            if name=='style.txt' and snapshot.name=='after':
                raise OSError('simulated interruption')
            original(target,snapshot,name,*rest)
        with patch.object(release,'replace_file',side_effect=fail), self.assertRaises(OSError):
            self.switch('apply')
        self.assertEqual(trial.inventory(self.live),self.before)

    def test_recover_interrupted_update(self):
        self.prepare()
        trial.write(self.bundle/'pending.json',dict(pin=self.pin,origin='before'))
        trial.write(self.live/'extra.txt','backup')
        with self.assertRaises(ValueError):
            self.switch('apply')
        self.switch('recover')
        self.assertEqual(trial.inventory(self.live),self.before)


if __name__=='__main__':
    unittest.main()
