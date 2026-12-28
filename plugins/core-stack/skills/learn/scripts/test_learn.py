"""Offline tests on invented workflows; never open the user's skill ledger."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import learn
import learn_input as inp


def task(name='task-recompile-query',skill='importer',events=None):
    return dict(task=name,skill=skill,status="passed",events=[] if events is None else events)


def event(kind="fix",**overrides):
    data=dict(kind=kind,topic="quoted rows",scope="multiline input",observation="record splits",
              action="parse quotes",result="one intact record",verification="two fixtures passed",
              step="reader",evidence="case 12",repeatable=True)
    data.update(overrides)
    return data


def session(*tasks):
    return dict(schema='learn-session/0.1',tasks=list(tasks))


class LearnTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.tid='auto-'+'f'*20

    def call(self,*args,data=None,ok=True):
        cmd=[sys.executable,'-I','-B',str(Path(learn.__file__)),*args,'--state',str(self.base)]
        if data is not None:
            cmd+=['--input','-']
        p=subprocess.run(cmd,capture_output=True,input=json.dumps(data).encode() if data is not None else None)
        if not ok:
            self.assertNotEqual(p.returncode,0)
            return p.stderr.decode()
        self.assertEqual(p.returncode,0,p.stderr.decode())
        result=json.loads(p.stdout)
        dest=Path(result["report"]).parent
        return result,inp.rsi.read(dest/'proposals.json'),dest

    def fake_ledger(self,closed=True):
        with closing(sqlite3.connect(self.base/'ledger.sqlite3')) as db,db:
            db.execute("CREATE TABLE tasks(task TEXT,receipt TEXT,completion TEXT)")
            receipt=dict(task=self.tid,skill="importer",revision="r1",check="measure")
            db.execute('INSERT INTO tasks VALUES(?,?,?)',(self.tid,json.dumps(receipt),
                       json.dumps(dict(status="passed",retries=2,corrections=0)) if closed else None))

    def test_session_target_isolation_and_packet(self):
        a=task(events=[event()])
        b=task("task-20261224-004","baker",[event("method",topic="isolated-marker")])
        full,r,_=self.call("session",data=session(b,a))
        self.assertEqual((len(r['tasks']),len(r['knowledge']),len(r['skills'])),(2,2,2))
        self.assertTrue(self.call("session",data=session(a,b))[0]['reused'])
        _,t,folder=self.call("task",a['task'],data=session(a,b))
        self.assertEqual(len(t['tasks']),1)
        for f in folder.rglob('*'):
            if f.is_file():self.assertNotIn(b'isolated-marker',f.read_bytes())
        selected=t['skills'][0]
        self.assertIn(selected['id'],[p['id'] for p in r['skills']])
        packet=inp.rsi.read(folder/'rsi/importer/packet.json')
        inp.rsi.check_files(packet)
        self.assertEqual(set(packet['cases']),{selected['id']})
        template=inp.rsi.read(folder/'rsi/importer/template.json')
        self.assertEqual(template['packet'],inp.rsi.fingerprint(packet))
        self.assertEqual(template['decisions'][selected['id']]['status'],'')

    def test_empty_scope_and_wrong_id_fail_closed(self):
        self.fake_ledger()
        self.call('session',ok=False)
        self.call('task',self.tid,data=session(),ok=False)
        self.call('task','j2',data=session(task()),ok=False)
        self.call('session',data=session(task(),task()),ok=False)
        self.assertFalse((self.base/'learn').exists())

    def test_readonly_ledger_and_mismatched_report(self):
        self.fake_ledger()
        path=self.base/'ledger.sqlite3'
        old=path.read_bytes()
        _,r,_=self.call('task',self.tid)
        self.assertEqual((len(r['skills']),len(r['held'])),(0,1))
        self.assertEqual(path.read_bytes(),old)
        report=self.base/'file.json'
        report.write_text(json.dumps(dict(schema='skill-findings/0.1',skill='importer',complete=True,findings=[])))
        error=self.call('task',self.tid,'--findings',self.tid+'='+str(report),ok=False)
        self.assertIn('digest',error)
        self.call('task',self.tid,'--findings','unknown='+str(report),ok=False)
        self.assertEqual(path.read_bytes(),old)

    def test_no_inference_from_unfinished_task(self):
        self.fake_ledger(False)
        self.call('task',self.tid,ok=False)

    def test_receipt_must_match_skill_and_scope(self):
        self.fake_ledger()
        batch=self.base/'r.json'
        batch.write_text(json.dumps([dict(task=self.tid,skill='other')]))
        self.call('session','--receipts',str(batch),ok=False)
        batch.write_text(json.dumps([dict(task=self.tid,skill='importer')]))
        self.call('session','--receipts',str(batch),data=session(task()),ok=False)
        _,result,_=self.call('task',self.tid,'--receipts',str(batch),data=session(task(self.tid,events=[event()])))
        self.assertEqual(result['counts']['knowledge'],1)

    def test_no_change(self):
        out,r,folder=self.call(data=session(task()))
        self.assertFalse(r['skills'] or r['knowledge'])
        self.assertIn("NO_CHANGE",(folder/'proposals.md').read_text(encoding='utf8'))

    def test_split_outputs_and_validation_gate(self):
        a=task(events=[event(),event('retry',repeatable=False)])
        a.update(retries=4)
        _,r,d=self.call('--only','knowledge',data=session(a))
        self.assertFalse(r['skills'] or r['held'] or (d/'rsi').exists())
        self.assertEqual(len(r['knowledge']),1)
        _,r,d=self.call('--only','skill',data=session(a))
        self.assertFalse(r['knowledge'])
        self.assertEqual(len(r['skills']),1)
        self.assertEqual(len(r['held']),1)

    def test_do_not_learn_unverified_or_one_off_signals(self):
        events=[event("retry",repeatable=False),event(verification='not run'),event(result='未验证')]
        _,r,_=self.call(data=session(task(events=events)))
        self.assertFalse(r['skills'] or r['knowledge'])
        self.assertEqual(len(r['held']),3)
        self.assertTrue(self.call(data=session(task(events=events[::-1])))[0]['reused'])
        events[0]['topic']='another case'
        self.assertFalse(self.call(data=session(task(events=events)))[0]['reused'])

    def test_optimization_requires_an_improved_same_basis_measurement(self):
        delta=dict(metric='duration',before=43,after=25,unit='ms',direction='lower',comparable=True)
        events=[event("optimization",repeatable=False,comparison=d) for d in
                (delta,dict(delta,comparable=False),dict(delta,after=49),dict(delta,after=43),{})]
        _,r,_=self.call(data=session(task(events=events)))
        self.assertEqual((len(r['knowledge']),len(r['held'])),(1,4))
        self.assertIn("43 ms",r['knowledge'][0]['basis'])
        self.assertIn("25 ms",r['knowledge'][0]['basis'])

    def test_dedup_and_top_three(self):
        events=[event('manual',topic=str(i)) for i in range(5)]
        _,r,_=self.call(data=session(task(events=events),task('same-activity',events=events)))
        self.assertEqual((len(r['skills']),len(r['deferred'])),(3,2))
        self.assertEqual(len(r['skills'][0]['tasks']),2)

    def test_no_raw_conversation_or_credentials(self):
        for x in (dict(transcript="raw"),dict(command="run"),dict(action="Bearer PrivateValue"),
                  dict(topic="sk-PrivateValue012345"),dict(evidence="C:/Users/user/case.txt")):
            msg=self.call(data=session(task(events=[event(**x)])),ok=False)
            self.assertNotIn('PrivateValue',msg)
        self.assertFalse((self.base/'learn').exists())

    def test_no_overwrite_and_manifest(self):
        a=session(task(events=[event()]))
        _,r,d=self.call(data=a)
        manifest=inp.rsi.read(d/'manifest.json')
        for f,digest in manifest['files'].items():
            self.assertEqual(hashlib.sha256((d/f).read_bytes()).hexdigest(),digest)
        p=d/'proposals.md'
        p.write_text('manual note')
        self.call(data=a,ok=False)
        self.assertEqual(p.read_text(),'manual note')


if __name__=='__main__':
    unittest.main()
