"""Fictional food sorting exercise. Never calls a model, shell adapter or external provider."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import ablation as ab


class AblationTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.out=self.root/"private"
        self.case=dict(id="one",skill="sorter",sample_sha256="9"*64,full="private old text",
                       thin="short text",question="one test question",guards=["fresh"],
                       expected=dict(fresh="ripe",kind="fruit"))
        self.spec=dict(schema="skill-ablation/1",mode="fixture",protocol="food-v1",
                       controls=dict(model="local",settings=dict(tools=False),judge="labels",runtime="test",
                                     entry_digests={"sorter":{"thin":"a"*64}}),
                       common="read only",cases=[self.case],repeats=3,min_input_pct=2,time_floor_pct=5)
        self.pin=ab.freeze(self.spec,self.out)
        self.plan=ab.opened(self.out,self.pin)

    def user(self,row=None):
        row=row or self.plan["schedule"][0]
        return dict(id=row["id"],controls=self.plan["controls"],elapsed_ns=10000000,
            prompt_sha256=self.plan["cases"][row["case"]]["prompts"][row["arm"]],
            tool_calls=0,clean=True,fresh=True,answers=dict(self.case["expected"]),
            usage=dict(input_tokens=100,cached_input_tokens=80,output_tokens=25,reasoning_output_tokens=15))

    def complete(self,change=None):
        for row in self.plan["schedule"]:
            data=self.user(row)
            if row["arm"]=="thin":
                data["usage"].update(input_tokens=90,cached_input_tokens=10)
            if change:
                change(data,row)
            ab.submit(self.out,self.pin,data)
        return ab.score(self.out,self.pin)

    def test_three_arms_and_hidden_gold(self):
        arms=ab.ARMS
        for arm in arms:
            for row in self.plan["schedule"]:
                if row["arm"]!=arm:
                    continue
                prompt=ab.request(self.spec,self.plan,row["id"])
                for name in ("ripe","sorter","fruit",row["id"]):
                    self.assertNotIn(name,prompt)
                self.assertTrue(prompt.startswith("read only"))
                self.assertEqual("short text" in prompt,arm=="thin")
                self.assertEqual("private old text" in prompt,arm=="full")
        condition=[r["arm"] for r in self.plan["schedule"]]
        for i in range(3):self.assertEqual(set(condition[i::3]),set(arms))
        for s in ("private old text","short text","fruit","ripe","one test question"):
            self.assertNotIn(s,(self.out/"plan.json").read_text())

    def test_preregistration(self):
        self.assertEqual(ab.build(self.spec),self.plan)
        for name,val in (("repeats",1),("repeats",True),("repeats",4),("mode","live"),
                         ("min_input_pct",0),("common",""),("controls",{})):
            with self.assertRaises(ValueError):ab.build(dict(self.spec,**{name:val}))
        for datum in [dict(id="two"),dict(sample_sha256="2"*64),dict(id="two",sample_sha256="2"*64)]:
            with self.assertRaises(ValueError):
                ab.build(dict(self.spec,cases=[self.case,dict(self.case,**datum)]))
        for key,value in (("guards",[]),("guards",["missing"]),("thin",self.case["full"]),
                          ("expected",{}),("skill","../else"),("sample_sha256","x")):
            with self.assertRaises(ValueError):
                ab.build(dict(self.spec,cases=[dict(self.case,**{key:value})]))
        for key in ("full","thin","question"):
            spec=deepcopy(self.spec);spec["cases"][0][key]+=" changed"
            with self.assertRaises(ValueError):ab.execute(spec,self.out,self.pin,lambda _:self.fail())
        with self.assertRaises(ValueError):ab.progress(self.out,"f"*64)

    def test_resumable_and_idempotent(self):
        data=self.user()
        ab.submit(self.out,self.pin,data)
        ab.submit(self.out,self.pin,data)
        self.assertEqual(ab.progress(self.out,self.pin)["finished"],1)
        with self.assertRaises(ValueError):ab.submit(self.out,self.pin,dict(data,elapsed_ns=12))
        with self.assertRaises(ValueError):ab.submit(self.out,self.pin,self.user(self.plan["schedule"][2]))
        with self.assertRaises(ValueError):ab.score(self.out,self.pin)
        messages=[]
        def fake(text):
            messages.append(text)
            return {k:v for k,v in data.items() if k in ("answers","tool_calls","fresh","clean","usage")}
        self.assertEqual(ab.execute(self.spec,self.out,self.pin,fake,limit=2)["finished"],3)
        self.assertEqual(ab.execute(self.spec,self.out,self.pin,fake)["finished"],9)
        self.assertEqual(len(messages),8)
        self.assertEqual(ab.execute(self.spec,self.out,self.pin,fake)["finished"],9)
        self.assertEqual(len(messages),8)
        self.assertFalse(ab.score(self.out,self.pin)["publish"])
        for file in (self.out/"runs").iterdir():
            self.assertNotIn("fruit",file.read_text())

    def test_can_resume_after_backend_failure(self):
        def interrupted(_):raise RuntimeError("test")
        with self.assertRaises(RuntimeError):ab.execute(self.spec,self.out,self.pin,interrupted)
        self.assertEqual(ab.progress(self.out,self.pin)["finished"],0)

    def test_malformed_telemetry_and_leaks(self):
        data=self.user()
        for k,v in [("prompt_sha256","bad"),("controls","bad"),("fresh",False),("tool_calls",1),
                    ("clean",False),("elapsed_ns",True),("elapsed_ns",0),("answers",{"kind":"fruit"}),
                    ("notes","private"),("usage",{})]:
            with self.assertRaises(ValueError):ab.submit(self.out,self.pin,dict(data,**{k:v}))
        for k,v in [("input_tokens",True),("input_tokens",0),("cached_input_tokens",105),
                    ("reasoning_output_tokens",35),("output_tokens",0),("other",1)]:
            with self.assertRaises(ValueError):
                ab.submit(self.out,self.pin,dict(data,usage=dict(data["usage"],**{k:v})))
        self.assertEqual(ab.progress(self.out,self.pin)["finished"],0)

    def test_usage_inclusion_and_cache_inversion(self):
        report=self.complete()
        full,thin=[report["totals"][k] for k in ("full","thin")]
        self.assertEqual(full["actual_sum"]["total_tokens"],375)
        self.assertEqual(thin["actual_sum"]["total_tokens"],345)
        self.assertEqual(thin["actual_sum"]["reasoning_output_tokens"],45)
        self.assertIsNone(thin["actual_sum"]["cache_write_input_tokens"])
        self.assertEqual(thin["median_sum"]["uncached_input_tokens"],80)
        case=report["cases"]["one"]
        self.assertEqual(case["next"],"test_smaller_on_holdout")
        self.assertEqual(case["full_vs_thin"]["saved"]["input_tokens"]["pct"],10)
        self.assertLess(case["full_vs_thin"]["saved"]["uncached_input_tokens"]["pct"],0)
        self.assertIn("sorter",ab.render(report))

    def test_equal_error_count_does_not_hide_a_new_error(self):
        def change(d,r):
            if r["arm"]=="full":d["answers"]["kind"]="other"
            if r["arm"]=="thin":
                d["answers"]["fresh"]="bad"
                d["elapsed_ns"]=50
        report=self.complete(change)
        case=report["cases"]["one"]
        self.assertEqual(case["next"],"review_quality")
        self.assertEqual(case["full_vs_thin"]["fixed"],["kind"])
        self.assertEqual(case["full_vs_thin"]["introduced"],["fresh"])
        self.assertEqual(report["totals"]["thin"]["guard_failures"],3)

    def test_one_error_and_speed_penalty(self):
        def change(d,r):
            if r["arm"]=="minimal" and r["repeat"]==2:d["answers"]["kind"]="wrong"
            if r["arm"]=="thin":d["elapsed_ns"]*=2
        case=self.complete(change)["cases"]["one"]
        self.assertEqual(case["next"],"review_cost")
        self.assertEqual(case["thin_vs_minimal"]["worsened"],["kind"])
        self.assertEqual(case["thin_vs_minimal"]["introduced"],[])

    def test_not_a_claim_about_another_skill(self):
        self.complete()
        for digest,binding in (("a"*64,"declared_extract"),(ab.digest(b"short text"),"exact_text"),
                               ("9"*64,"unmatched"),(None,"unavailable")):
            src={"files":{"sorter/SKILL.md":{"sha256":digest}}}
            view=ab.for_audit(src,self.out,self.pin,self.spec)
            self.assertEqual(view["rows"][0]["binding"],binding)
        with self.assertRaises(ValueError):
            ab.for_audit(src,self.out,self.pin,dict(self.spec,common="drift"))

    def test_disk_drift_is_detected(self):
        original=self.complete()
        f=next((self.out/"runs").glob("*.json"))
        data=ab.load(f)
        data["elapsed_ns"]+=1
        f.write_text(json.dumps(data))
        with self.assertRaises(ValueError):ab.score(self.out,self.pin,original["evidence"])
        data["prompt_sha256"]="a"*64
        f.write_text(json.dumps(data))
        with self.assertRaises(ValueError):ab.score(self.out,self.pin)
        f.unlink()
        with self.assertRaises(ValueError):ab.score(self.out,self.pin)

    def test_multiple_cases_balanced_and_no_replacement(self):
        other=dict(self.case,id="two",question="Second decision",skill="other",sample_sha256="7"*64)
        plan=ab.build(dict(self.spec,cases=[self.case,other],repeats=6))
        self.assertEqual(len(set(x["id"] for x in plan["schedule"])),36)
        for key in ("one","two"):
            r=[row["arm"] for row in plan["schedule"] if row["case"]==key]
            for i in range(3):self.assertEqual(Counter(r[i::3]),dict.fromkeys(ab.ARMS,2))
        with self.assertRaises(FileExistsError):ab.freeze(self.spec,self.out)
        with self.assertRaises(ValueError):ab.directory(ab.ROOT/'test-run')

    def test_cli_and_learn_read_the_same_study(self):
        expected=self.complete()
        for path in (["ablate"],["/learn","ablate"]):
            p=subprocess.run([sys.executable,"-I","-B",str(ab.ROOT/"scripts/rsi.py"),*path,
                         "report","--study",str(self.out),"--pin",self.pin],
                         capture_output=True,timeout=30,cwd=self.root)
            self.assertEqual(p.returncode,0,p.stderr[-160:])
            self.assertEqual(json.loads(p.stdout),expected)


if __name__=="__main__":
    unittest.main()
