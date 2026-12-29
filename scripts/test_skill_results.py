"""Offline cross-producer, old receipt, handoff and Learn checks."""
from contextlib import closing
from pathlib import Path
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import rsi_auto as auto

w = auto.w
repo = Path(__file__).resolve().parents[1]


class ResultTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.state = self.folder / "state"
        self.catalog = w.discover(repo)
        self.sample = self.folder / "private-path.input"
        self.sample.write_bytes(b"fixture-input")
        self.artifact = self.folder / "private-path.output"
        self.artifact.write_text("not-in-record")
        self.owner = "handoff"
        self.path = self.catalog[self.owner]["path"] / "SKILL.md"
        self.ids = list(auto.start(repo, self.state, [self.path]).values())
        self.report = self.folder / 'scan.json'
        self.data = dict(schema="skill-findings/0.1", skill=self.owner, complete=True,
                         findings=[dict(id="case-one",check="count",subject="private topic",
                                        evidence=[dict(command="do not run",path="private location")])])
        self.save()

    def save(self):
        self.report.write_text(json.dumps(self.data),encoding="utf8")

    def close(self, **kwargs):
        return auto.end(repo,self.state,self.ids,"passed",**kwargs)[0]

    def test_every_installed_producer_receives_review_without_invoking_it(self):
        names = sorted(self.catalog)
        paths = [self.catalog[k]['path']/'SKILL.md' for k in names]
        for client in ("codex","agy"):
            entries = auto.start(repo,self.state,paths,client)
            self.assertEqual(set(names),set(entries))
            for name,task in entries.items():
                result, = auto.end(repo,self.state,[task],"passed",artifact=self.artifact,
                                   issues=["count"],mode="fixture")
                r = result["result"]
                self.assertEqual((r["schema"], r["skill"], r["check"], r["coverage"]),
                                 ("skill-result/0.3",name,client+"-skill-use","artifact"))
                self.assertEqual(result["review"]["issues"],1)
                self.assertEqual(result["knowledge"]["status"],"passed")

    def test_explicit_findings_are_bound_and_private(self):
        args = dict(sample=self.sample,artifact=self.artifact,findings=self.report,mode="replay")
        end = self.close(**args)
        self.assertEqual(end,self.close(**args))
        with closing(w.connect(self.state,repo)) as db:
            saved = w.fetch(db,self.ids[0])
            summary = w.task_result.view(saved)
            self.assertEqual(summary["artifact_sha256"],hashlib.sha256(self.artifact.read_bytes()).hexdigest())
            self.assertEqual(summary["report_sha256"],hashlib.sha256(self.report.read_bytes()).hexdigest())
            self.assertEqual(saved["completion"]["status"],"passed")
            self.assertNotIn("private",json.dumps(saved))
            self.assertNotIn("do not run",json.dumps(saved))
            self.assertEqual(len(w.signals(self.owner,[saved])["findings"]),1)
        self.artifact.write_text('different')
        with self.assertRaises(ValueError):
            self.close(**args)

    def test_reject_mismatches_before_writing(self):
        for key,val in (("complete",False),("skill","another"),("sample_sha256","0"*64),
                        ("errors",["bad"]),("schema","wrong")):
            original = self.data.copy()
            self.data[key]=val
            self.save()
            with self.assertRaises(ValueError):
                self.close(findings=self.report,sample=self.sample)
            self.data=original
        with closing(w.connect(self.state,repo)) as db:
            self.assertIsNone(w.fetch(db,self.ids[0])["completion"])
        with self.assertRaises(ValueError):
            auto.end(repo,self.state,self.ids+["other"],"passed",artifact=self.artifact)
        self.assertEqual(self.close()["result"]["coverage"],"receipt_only")

    def test_grouping_and_independent_closure(self):
        with closing(w.connect(self.state,repo)) as db:
            for i in range(3):
                tid = w.begin(db,self.catalog,self.owner,"probe")["task"]
                if i==2:
                    self.sample.write_text("holdout")
                w.complete(db,tid,"passed",sample=self.sample,findings=self.report,mode="replay")
            def current():
                return w.signals(self.owner,w.tasks(db,self.owner))["findings"]
            self.assertEqual(current()[0]["priority"],2)
            key=w.task_result.view(w.fetch(db,tid))["observations"][0]["key"]
            with self.assertRaises(ValueError):
                w.resolve_observation(db,tid,key,"verified",self.report)
            w.resolve_observation(db,tid,key,"verified",self.artifact)
            self.assertEqual(current()[0]["priority"],1)
            with self.assertRaises(ValueError):
                w.resolve_observation(db,tid,key,"dismissed",self.artifact)

    def test_reported_findings_can_close_individually(self):
        first=self.close(issues=['first','second'])
        key=first['result']['observations'][0]['key']
        with closing(w.connect(self.state,repo)) as db:
            w.resolve_observation(db,self.ids[0],key,'verified',self.artifact)
        next_run=self.close(issues=['second','first'])
        self.assertEqual(next_run['review']['issues'],1)
        self.assertNotEqual(next_run['review']['out'],first['review']['out'])

    def test_previous_ledger_stays_readable(self):
        with closing(w.connect(self.state,repo)) as db:
            legacy=dict(at=w.now(),proof_sha256=None,retries=None,corrections=None,status="passed")
            with db:
                db.execute('UPDATE tasks SET completion=? WHERE task=?',(json.dumps(legacy),self.ids[0]))
            self.assertEqual(w.task_result.view(w.fetch(db,self.ids[0]))['mode'],'legacy')
            self.assertEqual(w.fetch(db,self.ids[0])['completion'],legacy)

    def test_learn_requires_the_attached_digest(self):
        self.close(findings=self.report)
        cmd=[sys.executable,'-I','-B',str(repo/'scripts/rsi.py'),'learn','task',self.ids[0],
             '--state',str(self.state),'--findings',self.ids[0]+'='+str(self.report)]
        a=subprocess.run(cmd,cwd=self.folder,capture_output=True)
        self.assertEqual(a.returncode,0,a.stderr)
        self.data['findings'][0]['subject']='tampered'
        self.save()
        b=subprocess.run(cmd,cwd=self.folder,capture_output=True)
        self.assertNotEqual(b.returncode,0)
        self.assertIn(b'not bound', b.stderr)

    def test_normal_knowledge_collection_is_consumed_on_finish(self):
        import knowledge
        kb_dir=self.folder/'kb'
        kb_dir.mkdir()
        (kb_dir/'notes.md').write_text("FixtureLesson")
        src={"local-test":dict(type="local",root=str(kb_dir))}
        self.data['findings'][0]['subject']='FixtureLesson'
        self.save()
        observations=knowledge.collect(self.report,src,{},sample=self.sample)
        knowledge.kr.stage(self.state/'knowledge', self.ids[0], observations)
        result=self.close()
        self.assertEqual(result['result']['coverage'],'findings')
        self.assertEqual(result['review']['issues'],1)
        self.assertNotIn("FixtureLesson", json.dumps(result["result"]))

    def test_metadata_identity_preserves_different_fields_and_revisions(self):
        old_path=sys.path[:]
        self.addCleanup(lambda: sys.path.__setitem__(slice(None),old_path))
        sys.path.insert(0,str(repo/'plugins/core-stack/skills/learn/scripts'))
        import derive
        def source(tid,count,revision="rev",missing="field"):
            report=dict(findings=[dict(id=str(i),scope={missing:None}) for i in range(count)])
            return derive.report_signals(dict(task=tid,skill="example",revision=revision,
                                              report=report,report_sha="a"*64))[0]
        merged=derive.collapse([source("a",2),source("b",6)])
        self.assertEqual(len(merged),1)
        self.assertEqual(merged[0]["tasks"],["a","b"])
        self.assertEqual(len(derive.collapse([source("a",2),source("b",2,"other"),
                                              source("c",2,missing="another")])),3)


if __name__=='__main__':
    unittest.main()
