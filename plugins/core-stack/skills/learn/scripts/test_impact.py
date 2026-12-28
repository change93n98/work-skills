"""Synthetic cross-task evidence. All state lives in a fresh temporary directory."""
import sys,sqlite3,json
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import closing
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import learn_impact as impact
import learn


class ImpactTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state=Path(tmp.name)
        self.task="auto-"+"1"*20
        self.skill="gardener"
        self.url='https://example.feishu.cn/wiki/Herbs'
        root=self.state/'learn'
        root.mkdir()
        with closing(sqlite3.connect(root/'archive.sqlite3'))as db,db:
            db.execute('CREATE TABLE journal(item,status,state,url,revision,updated)')
            db.execute("INSERT INTO journal VALUES('leaf','verified','indexed',?,'3',100)",(self.url,))
        with closing(sqlite3.connect(root/'feedback.sqlite3'))as db,db:
            db.execute("CREATE TABLE releases(skill,item,version,pin,old_rev,new_rev)")
            db.execute("INSERT INTO releases VALUES(?,?,?,?,?,?)",(self.skill,'fix','v2','a'*64,'b'*64,'c'*64))
            db.execute("CREATE TABLE decisions(skill,item,task,pin,action,at)")
            db.execute("INSERT INTO decisions VALUES(?,?,?,?,?,?)",(self.skill,'fix','source','a'*64,'adopted',100))
        (self.state/'knowledge').mkdir()
        self.sample=self.state/'input.txt'
        self.sample.write_text('seed')
        self.output=self.state/'proof.txt'
        self.output.write_text('CHECK-PRIVATE-EVIDENCE')
        self.register(self.task)

    def register(self,task,rev='3',status='passed',offline=False,started='2026-03-01T00:00:00+00:00',code='c'*64):
        with closing(sqlite3.connect(self.state/'ledger.sqlite3')) as db,db:
            db.execute('CREATE TABLE IF NOT EXISTS tasks(task,receipt,completion)')
            r=dict(task=task,skill=self.skill,revision=code,started=started)
            db.execute('INSERT INTO tasks VALUES(?,?,?)',(task,json.dumps(r),json.dumps(dict(status=status)) if status else None))
        with closing(sqlite3.connect(self.state/'knowledge/knowledge.sqlite3'))as db,db:
            db.execute('CREATE TABLE IF NOT EXISTS observations(task,data)')
            ref=dict(location=self.url,revision=rev)
            if offline:ref['snapshot']='old'
            db.execute('INSERT INTO observations VALUES(?,?)',(task,json.dumps(dict(refs=[ref],topic='OMIT-TOPIC'))))

    def use(self,task=None,**changes):
        data=dict(schema='learn-use/0.1',task=task or self.task,item='leaf',revision='3',kind='observed',
                  verdict='helpful',applied='Followed the reference',validation='two checks passed',
                  sample_sha256=impact.file_digest(self.sample),artifact_sha256=impact.file_digest(self.output))
        data.update(changes)
        return impact.register_use(self.state,data,self.output,self.sample)

    def test_hit_not_credited_as_use(self):
        for _ in range(2):impact.capture(self.state,self.task)
        row,=impact.report(self.state)['knowledge']
        self.assertEqual((row['matched_tasks'],row['applied_tasks'],row['outcomes']),(1,0,[]))
        self.assertFalse(impact.brief(self.state,self.skill)['knowledge'])

    def test_same_sample_many_tasks_and_dedup(self):
        self.assertFalse(self.use()['reused'])
        self.assertTrue(self.use()['reused'])
        self.register('again')
        self.use('again')
        r,=impact.report(self.state)['knowledge']
        self.assertEqual((r['applied_tasks'],r['outcomes'][0]['distinct_inputs']),(2,1))
        self.register('more')
        self.sample.write_text('different batch')
        self.use('more')
        self.assertEqual(impact.brief(self.state,self.skill)['knowledge'][0]['next'],'repeatable')
        raw=(self.state/'learn/impact.sqlite3').read_bytes()
        for s in [b'OMIT-TOPIC',b'CHECK-PRIVATE-EVIDENCE',b'Followed the reference',self.url.encode()]:
            self.assertNotIn(s,raw)

    def test_rejects_wrong_or_unattributed_use(self):
        for kwargs in [dict(item='other'),dict(artifact_sha256='0'*64),dict(revision='7'),
                       dict(validation='not tested'),dict(extra='log'),dict(applied='token=demo')]:
            with self.assertRaises(ValueError):self.use(**kwargs)
        for task,conditions in [('old',dict(rev='2')),('offline',dict(offline=True)),('failed',dict(status='failed')),
                                ('origin',dict(started='1970-01-01T00:00:00+00:00')),('open',dict(status=None))]:
            self.register(task,**conditions)
            with self.assertRaises(ValueError):self.use(task)

    def test_do_not_transfer_to_another_page_with_same_revision(self):
        self.use()
        self.assertEqual(impact.brief(self.state,self.skill)['knowledge'][0]['next'],'need_another_sample')
        with closing(sqlite3.connect(self.state/'learn/archive.sqlite3'))as db,db:
            db.execute("INSERT INTO journal VALUES('leaf','resolved','indexed',?,'3',101)",(self.url+'Other',))
        self.assertFalse(impact.brief(self.state,self.skill)['knowledge'])
        with self.assertRaises(ValueError):self.use()
        self.assertFalse(impact.report(self.state)['knowledge'][0]['current'])

    def test_no_recommendation_after_retirement(self):
        self.use(kind='replay')
        self.assertEqual(impact.brief(self.state,self.skill)['knowledge'][0]['next'],'recheck_on_new_task')
        with closing(sqlite3.connect(self.state/'learn/archive.sqlite3'))as db,db:
            db.execute("UPDATE journal SET status='retired'")
        self.assertEqual(impact.brief(self.state,self.skill)['knowledge'],[])
        self.assertFalse(impact.report(self.state)['knowledge'][0]['current'])

    def pair(self,task=None,x=8,y=5,margin=0,guard=True,kind='observed'):
        sha=impact.file_digest(self.sample)
        data=dict(schema='learn-impact/0.1',task=task or self.task,skill=self.skill,pin='a'*64,kind=kind,
                  guards=dict(quality=guard),metrics=[dict(item='fix',metric='cost',unit='ms',direction='lower',margin=margin,before=x,after=y)])
        for key,value,revision in [('baseline',x,'b'*64),('candidate',y,'c'*64)]:
            p=self.state/key
            controls={'scope':'private-test-only'}
            observed=dict(schema='learn-measurement/0.1',skill=self.skill,revision=revision,sample_sha256=sha,
                          conditions=controls,guards=dict(quality=guard),metrics=dict(cost=dict(value=value,unit='ms')))
            p.write_text(json.dumps(observed))
            data[key]=dict(sample_sha256=sha,revision=revision,conditions=controls,artifact_sha256=impact.file_digest(p))
        return data

    def submit(self,data):
        return impact.compare(self.state,data,self.sample,self.state/'baseline',self.state/'candidate')

    def test_adoption_alone_not_an_effect(self):
        self.assertEqual(len(impact.report(self.state)['adoptions']),1)
        impact.capture(self.state,self.task)
        summary=impact.report(self.state)
        self.assertEqual(summary['changes'],[])
        self.assertEqual(summary['adoptions'][0]['following_tasks'],1)
        self.assertEqual(summary['adoptions'][0]['measured_tasks'],0)

    def test_guard_failure_threshold_inconclusive(self):
        for index,(args,expect) in enumerate([(dict(guard=False),'guard_failed'),(dict(margin=3),'unchanged'),
            (dict(x=None),'inconclusive'),(dict(y=20),'worse'),({},'better')]):
            t='run'+str(index)
            self.sample.write_text(t)
            self.register(t)
            self.assertEqual(self.submit(self.pair(t,**args))['verdicts'],{expect:1})
        self.assertIn('review',[r['next'] for r in impact.report(self.state)['changes']])

    def test_paired_data_must_be_consistent(self):
        for key,value in [('conditions',{'scope':'different'}),('sample_sha256','7'*64),('revision','a'*64)]:
            d=self.pair()
            d['candidate'][key]=value
            with self.assertRaises(ValueError):self.submit(d)
        d=self.pair()
        d['metrics'][0]['after']=1
        with self.assertRaises(ValueError):self.submit(d)
        d=self.pair()
        d['guards']['quality']=False
        with self.assertRaises(ValueError):self.submit(d)
        self.register('different',code='d'*64)
        with self.assertRaises(ValueError):self.submit(self.pair('different'))
        self.register('source')
        with self.assertRaises(ValueError):self.submit(self.pair('source'))

    def test_replay_is_not_production_and_negative_results_win(self):
        d=self.pair(kind='replay')
        self.assertEqual(self.submit(d)['new'],1)
        self.assertEqual(self.submit(d)['new'],0)
        with self.assertRaises(ValueError):self.submit(self.pair(y=3,kind='replay'))
        self.register('later')
        self.submit(self.pair('later',y=15,kind='replay'))
        self.register('other')
        with self.assertRaises(ValueError):self.submit(self.pair('other',kind='observed'))
        self.sample.write_text('a separate actual job')
        self.submit(self.pair('other',kind='observed'))
        result=impact.report(self.state)['changes']
        self.assertEqual(len(result),2)
        replay=next(r for r in result if r['kind']=='replay')
        self.assertEqual((replay['counts'],replay['next']),({'mixed':1},'review'))
        self.assertFalse(impact.brief(self.state,self.skill,'d'*64)['checks'])
        self.assertEqual(impact.report(self.state,tasks=['later'])['tasks'],1)

    def test_lock_source_across_tasks_and_reject_double_attribution(self):
        self.use(kind='replay')
        self.register('next')
        with self.assertRaises(ValueError):self.use('next',kind='observed')
        data=self.pair(kind='replay')
        data['metrics'].append(dict(data['metrics'][0],item='second'))
        with self.assertRaisesRegex(ValueError,'shared metric'):self.submit(data)
        self.assertFalse(impact.report(self.state)['changes'])

    def test_mixed_coverage(self):
        with closing(sqlite3.connect(self.state/'knowledge/knowledge.sqlite3'))as db,db:
            obs=dict(backups={'second':{'snapshot_seq':4}},refs=[dict(location=self.url,source='first',revision='3')])
            db.execute('UPDATE observations SET data=?',(json.dumps(obs),))
        self.assertEqual(impact.capture(self.state,self.task)['eligible'],1)

    def test_conflicting_receipts_fail_closed(self):
        with closing(sqlite3.connect(self.state/'knowledge/knowledge.sqlite3')) as db,db:
            db.execute('CREATE TABLE reviews(task,status)')
            db.execute("INSERT INTO reviews VALUES(?,'failed')",(self.task,))
        with self.assertRaises(ValueError):self.use()
        with self.assertRaises(ValueError):self.submit(self.pair())

    def test_conflicting_source_blocks_credit(self):
        refs=[dict(location=self.url+suffix,polarity=side,revision='3',manual='h',version='a',source='k')
              for suffix,side in (('','positive'),('a','negative'))]
        event=dict(complete=True,candidates=2,refs=refs,topic='x',sources=['k'],origin={})
        with closing(sqlite3.connect(self.state/'knowledge/knowledge.sqlite3'))as db,db:
            db.execute('INSERT INTO observations VALUES(?,?)',(self.task,json.dumps(event)))
        with self.assertRaises(ValueError):self.use()

    def test_seal_cannot_omit_an_existing_measurement(self):
        self.submit(self.pair())
        a,b=self.state/'file1',self.state/'file2'
        a.write_text('alpha')
        b.write_text('beta')
        batch=dict(schema='learn-batch/0.1',task=self.task,samples=list(map(impact.file_digest,[a,b])))
        with self.assertRaises(ValueError):impact.bind_batch(self.state,batch,[a,b])

    def test_open_task_not_counted(self):
        self.register('open',status=None)
        self.assertEqual(impact.capture(self.state,'open')['eligible'],0)
        self.assertEqual(impact.report(self.state)['knowledge'],[])

    def test_original_sample_binding_and_batch(self):
        old=self.state/'earlier'
        old.write_text('earlier')
        with closing(sqlite3.connect(self.state/'knowledge/knowledge.sqlite3'))as db,db:
            obs=dict(origin=dict(skill=self.skill,sample=impact.file_digest(old)),refs=[])
            db.execute('INSERT INTO observations VALUES(?,?)',(self.task,json.dumps(obs)))
        with self.assertRaises(ValueError):self.use()
        with self.assertRaises(ValueError):self.submit(self.pair())
        files=[old,self.sample]
        batch=dict(schema='learn-batch/0.1',task=self.task,samples=list(map(impact.file_digest,files)))
        with self.assertRaises(ValueError):impact.bind_batch(self.state,batch,files[:1])
        self.assertFalse(impact.bind_batch(self.state,batch,files)['reused'])
        self.assertTrue(impact.bind_batch(self.state,batch,files[::-1])['reused'])
        self.assertFalse(self.use()['reused'])
        self.assertEqual(self.submit(self.pair())['new'],1)
        self.sample.write_text('changed')
        with self.assertRaises(ValueError):self.use()

    def test_late_use_feedback_is_append_only(self):
        self.use(verdict='applied',validation='')
        self.assertFalse(impact.brief(self.state,self.skill)['knowledge'])
        self.output.write_text('a later validation')
        self.assertFalse(self.use()['reused'])
        self.assertTrue(self.use()['reused'])
        with self.assertRaises(ValueError):self.use(verdict='neutral')
        with closing(impact.connect(self.state)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM use_history').fetchone()[0],2)
        s=impact.report(self.state)['knowledge'][0]
        self.assertEqual(s['applied_tasks'],1)
        self.assertEqual(s['outcomes'][0]['counts'],dict(helpful=1))

    def test_negative_evidence_opens_review_once(self):
        self.submit(self.pair(guard=False))
        self.use(verdict='harmful')
        result=dict(impact=impact.report(self.state),counts={},skills=[],deferred=[],held=[],only='both')
        impact.recheck(result)
        self.assertEqual(len(result['skills']),1)
        self.assertEqual(result['skills'][0]['kind'],'recheck')
        self.assertEqual(result['skills'][0]['tasks'],[self.task])
        self.assertEqual(len(result['held']),1)
        self.assertEqual(impact.brief(self.state,self.skill)['knowledge'][0]['next'],'review')

    def test_rollback_stops_credit(self):
        self.submit(self.pair())
        with closing(sqlite3.connect(self.state/'learn/feedback.sqlite3'))as db,db:
            db.execute("INSERT INTO decisions VALUES(?,?,?,?,?,?)",(self.skill,'fix','source','a'*64,'rolled_back',200))
        with self.assertRaises(ValueError):self.submit(self.pair())
        summary=impact.report(self.state)
        self.assertEqual(summary['changes'][0]['next'],'not_active')
        self.assertGreaterEqual(summary['adoptions'][0]['following_tasks'],summary['adoptions'][0]['measured_tasks'])


if __name__=='__main__':unittest.main()
