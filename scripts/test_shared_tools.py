"""Exercise public CLI compatibility and cross-skill evidence handling offline."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
GPU = ROOT/'plugins/gpu-infer-kit'
CHECK = GPU/'tools/job_status.py'
COMPARE = ROOT/'scripts/shared/run_comparison.py'
LEGACY = GPU/'skills/ai-infra/scripts/compare_runs.py'


class SharedTools(unittest.TestCase):
    def check(self, tool, sample, status):
        with tempfile.TemporaryDirectory() as td:
            f=Path(td)/"case.json"
            f.write_text(sample if isinstance(sample,str) else json.dumps(sample),encoding="utf-8-sig")
            res=subprocess.run([sys.executable,"-I","-B",str(tool),str(f)],
                               capture_output=True,cwd=td,timeout=20)
            self.assertEqual(res.returncode,status,res.stderr[-220:])
            self.assertNotIn(b"Traceback",res.stderr)
            if status != 2:
                return json.loads(res.stdout)

    def test_new_and_existing_entry_match(self):
        raw=(GPU/"skills/ai-infra/references/comparison.md").read_text(encoding="utf8")
        valid=json.loads(raw.split(chr(96)*3+"json\n")[1].split(chr(96)*3)[0])
        invalid=deepcopy(valid)
        invalid["candidate"]["config"]["timing"]="changed"
        for item,rc in [(valid,0),(invalid,1)]:
            result=self.check(COMPARE,item,rc)
            self.assertEqual(result,self.check(LEGACY,item,rc))
            self.assertEqual(result["status"],"blocked" if rc else "compared")
            if rc:self.assertNotIn("ratio",result)

    def job(self,**opts):
        row={"schema":"job-observation/1","process":"gone","exit_code":0,
             "marker":"success","artifact_verified":True}
        return dict(row,**opts)

    def test_no_completion_without_evidence(self):
        for change,reason in [({},"verified"),({"exit_code":1},"conflict"),
             ({"marker":"failure","exit_code":137},"failed"),({"artifact_verified":False},"failed"),
             ({"process":"active"},"conflict"),({"artifact_verified":None},"unknown"),
             ({"process":"zombie","marker":"none","exit_code":None},"unknown")]:
            result=self.check(CHECK,self.job(**change),int(reason!="verified"))
            self.assertEqual(result["status"],reason)
            self.assertEqual(result["requires_check"],reason!="verified")

    def test_increments_and_reset(self):
        for x,state in ((0,"active_unconfirmed"),(12,"progress"),(5,"active_unconfirmed")):
            result=self.check(CHECK,self.job(process="active",marker="none",exit_code=None,
                      artifact_verified=None,progress=dict(before=5,after=x,interval_ms=1000)),1)
            self.assertEqual(result["status"],state)
            self.assertEqual(result["delta"],x-5)

    def test_invalid_or_repeated_fields(self):
        for record in (self.job(extra="sensitive"),self.job(exit_code=False),
                       self.job(progress=dict(before=1,after=2,interval_ms=0)),
                       '{"process":"active","process":"gone"}'):
            self.check(CHECK,record,2)


if __name__=="__main__":
    unittest.main()
