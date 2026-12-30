"""No provider, production ledger, or real task data in this suite."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import learn_effects as fx
import learn_impact as impact
import task_result


class EffectTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state=Path(tmp.name)
        self.raw=self.state/'sample'
        self.proof=self.state/'output'
        self.judge=self.state/'truth'
        self.sheet=self.state/'evidence'
        for f in (self.raw,self.proof,self.judge):
            f.write_text('private-'+f.name)
        self.rule=dict(sour='yes',sweet='no')
        self.ids=[]
        self.url='https://example.feishu.cn/wiki/Garden1'
        (self.state/'knowledge').mkdir()
        (self.state/'learn').mkdir()
        with self.db('learn/archive') as db,db:
            db.execute('CREATE TABLE journal(item,status,state,url,revision,updated)')
            db.execute("INSERT INTO journal VALUES('note','verified','indexed',?,'5',123)",(self.url,))
        with self.db('knowledge/knowledge') as db,db:
            db.execute('CREATE TABLE observations(task,data)')

    def db(self,which):
        return closing(sqlite3.connect(self.state/(which+'.sqlite3')))

    def receipt(self,*,build='a',revision='d',skill='gardener',mode='replay',status='passed',
                check='batch',start=None,lookup=None):
        t='auto-'+str(len(self.ids)+1).zfill(20)
        self.ids.append(t)
        day=start or len(self.ids)
        stamp=f'2026-01-{day:02d}T00:00:0'
        r=dict(task=t,skill=skill,revision=revision*64,build=build*64 if build else None,
               check=check,started=stamp+'0+00:00')
        result=task_result.make(r,status,sample=self.raw,artifact=self.proof,mode=mode)
        e=dict(status=status,at=stamp+'1+00:00',result=result,elapsed_ms=1000,retries=None,corrections=0)
        with self.db('ledger') as db,db:
            db.execute('CREATE TABLE IF NOT EXISTS tasks(task,receipt,completion)')
            db.execute('INSERT INTO tasks VALUES(?,?,?)',(t,json.dumps(r),json.dumps(e)))
        if lookup:
            ref=dict(location=self.url,revision='4' if lookup=='stale' else '5')
            if lookup=='backup':
                ref['snapshot']='old'
            with self.db('knowledge/knowledge') as db,db:
                db.execute('INSERT INTO observations VALUES(?,?)',(t,json.dumps(dict(refs=[ref]))))
        return t

    def data(self,t,ms=100,**changes):
        info=fx.metadata(self.state,t)
        row=dict(schema='skill-effect/1',task=t,skill=info['skill'],mode=info['mode'],
                 sample_sha256=info['sample'],artifact_sha256=info['proof'],target='workflow',role='auto',
                 controls_sha256='6'*64,judge_sha256=impact.file_digest(self.judge),protocol='sort-1',
                 times_ns=[ms*1000000]*5,expected=self.rule,observed=self.rule,guards=dict(format=True))
        row.update(changes)
        return row

    def take(self,t,ms=100,used=(),**data):
        self.sheet.write_text(json.dumps(self.data(t,ms,**data)))
        return fx.attach(self.state,t,sample=self.raw,artifact=self.proof,effect=self.sheet,used=used)

    def feedback(self,action='adopted'):
        with self.db('learn/feedback') as db,db:
            db.execute("CREATE TABLE releases(skill,item,version,pin,old_rev,new_rev)")
            db.execute("INSERT INTO releases VALUES(?,?,?,?,?,?)",('gardener','selection','v2','1'*64,'d'*64,'e'*64))
            db.execute("CREATE TABLE decisions(skill,item,task,pin,action,at)")
            db.execute("INSERT INTO decisions VALUES(?,?,?,?,?,?)",('gardener','selection','prior','1'*64,action,456))

    def test_ordinary_elapsed_is_not_a_saving(self):
        t=self.receipt(lookup='yes')
        impact.capture(self.state,t)
        r=fx.overview(self.state)
        self.assertEqual(r['summaries'],[])
        self.assertEqual(r['followups'],[])
        a,=r['activity']
        self.assertEqual((a['matched'],a['applied'],a['measured'],a['checked']),(1,0,1,0))
        self.assertEqual(a['retries'],dict(known=0,total=None))
        self.assertEqual(a['corrections'],dict(known=1,total=0))
        self.assertEqual(impact.active_count(impact.current_edges(self.state),'gardener','d'*64,999),0)
        self.assertIn('不作估计',''.join(fx.render(r)))

    def test_passive_pair_without_any_effect_file(self):
        baseline=self.receipt(mode='live')
        task=self.receipt(mode='live',build='b',revision='f')
        self.receipt(mode='fixture',build='c')
        self.proof.write_text('different')
        self.receipt(mode='live',build='d')
        report=fx.overview(self.state)
        match,=report['observed_pairs']
        self.assertEqual((match['baseline'],match['task'],match['target']),(baseline,task,'skill_revision'))
        self.assertIsNone(match['retries']['delta'])
        self.assertEqual(match['corrections']['delta'],0)
        self.assertFalse(report['summaries'])
        self.assertFalse(fx.overview(self.state,tasks=[task])['observed_pairs'])

    def test_auto_match_ignores_unrelated_histories(self):
        a=self.receipt()
        self.take(a,role='before',observed=dict(sour='no',sweet='no'))
        for args,data in [({'skill':'picker'},{}),({'check':'quality'},{}),({},dict(protocol='sort-2')),
                          ({},dict(controls_sha256='7'*64)),({},dict(judge_sha256='a'*64)),
                          ({},dict(guards=dict(different=True))),({},dict(times_ns=[100]*3)),
                          ({},dict(expected=dict(sour='no',sweet='no')))]:
            job=self.receipt(build='b',**args)
            self.assertIsNone(self.take(job,role='after',**data)['reference'])
        b=self.receipt(build='b')
        result=self.take(b,71)
        self.assertEqual(result['reference'],a)
        self.assertEqual(result['comparison']['fixed'],1)
        self.assertTrue(result['comparison']['faster'])
        self.assertEqual(self.take(b,71),result)
        with self.assertRaises(ValueError):self.take(b,72)
        report=fx.overview(self.state,tasks=[b])
        self.assertEqual(len(report['comparisons']),1)
        self.assertEqual(report['activity'][0]['tasks'],1)
        self.assertEqual(report['summaries'][0]['change_pct'],29)
        self.assertEqual(report['summaries'][0]['next'],'observe_live')
        self.assertEqual(report['waiting'],[])
        disk=(self.state/'learn/impact.sqlite3').read_bytes()
        for word in [b'private-sample',b'private-output',b'"sour"',b'"sweet"',b'"format"',self.url.encode()]:
            self.assertFalse(word in disk,word)

    def test_producer_mode_and_file_cannot_be_swapped(self):
        t=self.receipt()
        for changes in (dict(task='another'),dict(skill='chef'),dict(mode='live'),
                        dict(sample_sha256='1'*64),dict(artifact_sha256='0'*64),dict(extra='log'),
                        dict(guards={}),dict(guards={'format':1}),dict(observed={'sour':'no'}),
                        dict(times_ns=[1,2,True]),dict(times_ns=[1,2,-1]),dict(times_ns=[4,5]),
                        dict(judge_sha256=impact.file_digest(self.proof))):
            with self.assertRaises(ValueError):self.take(t,**changes)
        self.take(t)
        with self.assertRaises(ValueError):self.take(self.receipt(mode='live',build='b'))
        self.proof.write_text('other-proof')
        with self.assertRaises(ValueError):self.take(t)
        with self.assertRaises(ValueError):self.take(self.receipt(check='package'))

    def test_verified_use_effect_and_atomic_failure(self):
        self.take(self.receipt(),target='knowledge')
        for k in ('backup','stale',None):
            with self.assertRaises(ValueError):
                self.take(self.receipt(lookup=k),target='knowledge',used=['note'])
        t=self.receipt(lookup='live')
        with self.assertRaises(ValueError):self.take(t,used=['note','absent'])
        self.assertFalse(fx.overview(self.state)['followups'])
        r=self.take(t,83,target='knowledge',used=['note'])
        self.assertEqual(r['change'],'note')
        self.assertEqual(r['comparison']['delta_ms'],17)
        self.assertEqual(r,self.take(t,83,target='knowledge',used=['note']))
        row,=fx.overview(self.state)['followups']
        self.assertEqual((row['tasks'],row['target'],row['version']),(1,'knowledge','5'))
        brief=impact.brief(self.state,'gardener')
        self.assertFalse(brief['knowledge'])
        self.assertEqual(brief['references'][0]['next'],'verify_applicability')
        self.assertEqual(fx.overview(self.state,only='skill')['comparisons'],[])
        self.assertEqual(fx.overview(self.state,only='knowledge')['summaries'][0]['knowledge_revision'],'5')
        with self.db('learn/archive') as db,db:
            db.execute("UPDATE journal SET status='retired'")
        self.assertFalse(impact.brief(self.state,'gardener')['knowledge'])
        with self.assertRaises(ValueError):self.take(self.receipt(lookup='live'),used=['note'])

    def test_partial_lookup_and_legacy_relabelling_are_rejected(self):
        task=self.receipt(lookup='live')
        with self.db('knowledge/knowledge') as db,db:
            db.execute('UPDATE observations SET data=? WHERE task=?',
                       (json.dumps(dict(refs=[dict(location=self.url,revision='5')],complete=False)),task))
        self.assertEqual(impact.capture(self.state,task)['eligible_items'],[])
        with self.assertRaises(ValueError):self.take(task,used=['note'])
        prior=impact.receipt(self.state,task)
        self.assertEqual(prior['mode'],'replay')
        with self.assertRaises(ValueError):impact.check_kind(prior,'observed')
        with self.assertRaises(ValueError):impact.check_kind({'mode':'fixture'},'replay')

    def test_provenance_frozen_and_unsupported_attribution(self):
        a=self.receipt(lookup='live')
        self.take(a,role='before')
        with self.assertRaises(ValueError):
            fx.attach(self.state,a,sample=self.raw,artifact=self.proof,used=['note'])
        other=self.take(self.receipt(lookup='live',build='b'),used=['note'])
        self.assertIsNone(other['reference'])
        self.assertIsNone(self.take(self.receipt(),role='after')['reference'])
        self.assertIsNone(self.take(self.receipt(build=None))['reference'])
        self.assertIsNone(self.take(self.receipt(start=1,build='c'))['reference'])

    def test_active_change_needs_earlier_approval(self):
        self.take(self.receipt(),target='skill')
        self.assertIsNone(self.take(self.receipt(revision='e'),target='skill')['reference'])
        self.feedback()
        t=self.receipt(revision='e')
        r=self.take(t,130,target='skill')
        self.assertEqual(r['change'],'1'*64)
        self.assertEqual(r['comparison']['verdict'],'slower')
        self.assertEqual(impact.active_count(impact.current_edges(self.state),'gardener','e'*64,999),1)
        self.assertEqual(impact.brief(self.state,'gardener')['checks'][0]['next'],'review')
        self.assertTrue(fx.overview(self.state)['followups'])
        with self.db('learn/feedback') as db,db:
            db.execute("INSERT INTO decisions VALUES(?,?,?,?,?,?)",('gardener','selection','prior','1'*64,'rolled_back',900))
        self.assertIsNone(self.take(self.receipt(revision='e'),target='skill')['reference'])
        self.assertFalse(impact.brief(self.state,'gardener')['checks'])

    def test_tradeoff_and_handoff(self):
        self.take(self.receipt(),observed=dict(sour='no',sweet='no'))
        t=self.receipt(build='b')
        c=self.take(t,30,observed=dict(sour='yes',sweet='yes'))['comparison']
        self.assertEqual((c['fixed'],c['introduced'],c['verdict'],c['faster']),(1,1,'new_errors',False))
        report=fx.overview(self.state,tasks=[t])
        self.assertEqual(report['summaries'][0]['next'],'review')
        self.assertEqual(report['summaries'][0]['error_delta'],0)
        result=dict(counts={},skills=[],deferred=[],held=[],only='both',effects=report)
        impact.recheck(result)
        pending,=result['skills']
        self.assertEqual((pending['kind'],pending['tasks']),('recheck',[t]))
        self.assertIn('共享工作流',pending['target'])
        self.assertEqual(impact.brief(self.state,'gardener',build='b'*64)['checks'][0]['next'],'review')
        self.assertFalse(impact.brief(self.state,'gardener',build='c'*64)['checks'])
        self.assertFalse(fx.overview(self.state,only='knowledge')['summaries'])
        self.assertIn('新增错误',''.join(fx.render(fx.overview(self.state,only='skill'))))

    def test_duplicate_ballots_guard_and_noise(self):
        self.take(self.receipt(),role='before')
        for ms in (97,99):self.take(self.receipt(build='b'),ms,role='after')
        r,=fx.overview(self.state)['summaries']
        self.assertEqual((r['included'],r['verdicts'],r['checks']),(1,{'within_margin':1},2))
        self.take(self.receipt(build='b'),125,role='after')
        self.take(self.receipt(build='c'),10,guards={'format':False})
        self.take(self.receipt(status='blocked',build='d'),30)
        report=fx.overview(self.state)
        self.assertEqual([r['excluded'] for r in report['summaries']],
                         [dict(mixed=1),dict(guard_failed=1),dict(incomplete=1)])
        self.assertTrue(all(r['change_ms'] is None for r in report['summaries']))

    def test_callback_and_instability(self):
        job=self.receipt()
        args=dict(task=job,skill='gardener',mode='replay',sample=self.raw,artifact=self.proof,
                protocol='sort-1',controls=dict(temperature=5),judge=self.judge,expected=self.rule,
                guards=dict(passed=True),target='workflow',repeats=3)
        with patch.object(fx.time,'perf_counter_ns',side_effect=[1,5,10,15,40,420]):
            d=fx.measure(lambda:self.rule,**args)
        self.assertEqual(d['times_ns'],[4,5,380])
        stats=fx.document(d,fx.metadata(self.state,job))
        self.assertEqual((stats['median_ns'],stats['mad_ns']),(5,1))
        answers=iter([self.rule,dict(sour='no',sweet='yes')])
        with self.assertRaises(ValueError):fx.measure(lambda:next(answers),**args)
        def mutate():
            self.proof.write_text('changed')
            return self.rule
        with self.assertRaises(ValueError):fx.measure(mutate,**args)

    def test_fixture_is_never_a_real_change(self):
        self.take(self.receipt(mode='fixture'))
        self.take(self.receipt(mode='fixture',build='c'),400)
        r=fx.overview(self.state)
        self.assertFalse(fx.regressions(r))
        self.assertFalse(impact.brief(self.state,'gardener')['checks'])
        self.assertEqual(r['activity'][0]['mode'],'fixture')


if __name__=='__main__':
    unittest.main()
