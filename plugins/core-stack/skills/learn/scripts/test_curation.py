import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from contextlib import closing
from unittest import TestCase
import learn
import learn_curation as cur
import learn_archive as archive
import learn_feedback as feedback
import learn_links as links
from test_learn import task, event
from test_links import Wiki,mapping
from test_archive import FakeWiki, RULES


def policy():
    return dict(schema='learn-policy/1',space_id='12',
        concepts=dict(water=['irrigation','water','浇水'],root=['roots','root','根系'],light=['sun','阳光']),
        routes=dict(soil=dict(title='Root irrigation',all=['root','water'],bucket='fix',combine=True)),
        steps=dict(probe=dict(title='Check plant',aliases=['listen','inspect'])))


def facts(subject='Water and roots', step='listen', **extra):
    return event('method',topic=subject,scope='soil',observation='growing season',step=step,**extra)


def make(*names):
    return dict(schema='learn-catalog/1',space_id='12',seq=4,
                pages=[dict(url='https://example.feishu.cn/wiki/C'+str(i),title=n,version='',
                            revision='2',bucket='fix') for i,n in enumerate(names)])


def run(items,cases=None,known=None,config=None):
    rows=[]
    for i,entry in enumerate(items):
        data=task(str(i),skill=entry.pop('producer','grower'),events=[entry])
        data.update(source='session',observations=[],prior_items={})
        rows.append(data)
    result=learn.derive(rows,'session','both')
    learn.learn_checks.mark_sources(result,rows)
    cur.consolidate(result,config or policy(),cases if cases is not None else make(),known or {})
    learn.learn_checks.attach(result,rows)
    return result


class Curation(TestCase):
    def test_cold_import_without_prior_query_or_cli(self):
        probe=("import sys;sys.path.insert(0,sys.argv[1]);import learn_curation as c;"
               "assert c.catalog.normalize('  Case   Form  ')=='case form'")
        subprocess.run([sys.executable,'-B','-I','-c',probe,str(Path(__file__).resolve().parent)],
                       check=True,timeout=20)

    def test_two_channels_keep_every_evidence_and_merge_with_aliases(self):
        a,b=facts(),facts('Root drip irrigation','inspect')
        data=run([a,b])
        self.assertEqual(data['counts']['knowledge_actions'],1)
        self.assertEqual(data['counts']['merged_skills'],1)
        join=data['curation']['actions'][0]
        self.assertEqual(len(join['members']),2)
        self.assertEqual(join['id'],run([b,a])['curation']['actions'][0]['id'])
        self.assertEqual(len(data['skills'][0]['members']),2)
        with self.assertRaises(ValueError):
            archive.plan(data,join['id'],RULES,'verified','record')
        with self.assertRaises(ValueError):
            archive.plan(data,join['members'][0],RULES,'verified','record')
        req=archive.plan(data,join['id'],RULES,'verified','reviewed',
                         '<title>Both samples</title><p>Observed.</p><p>Preserve limits.</p>')
        self.assertEqual((req['route'],req['parent']),('fix',RULES['parents']['fix']))
        self.assertEqual(len(req['claims']),2)

    def test_repeated_review_reuses_and_detects_revision_drift(self):
        data=run([facts()])
        item=data['knowledge'][0]
        req=archive.plan(data,item['id'],RULES,'verified','ok')
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            api=FakeWiki()
            pin=cur.rsi.fingerprint(req)
            for _ in range(2):
                archive.archive(req,pin,RULES,api,root/'learn/archive.sqlite3')
            self.assertEqual(api.writes,1)
            seen=cur.receipts(root,'12')
            self.assertEqual(len(seen),1)
            index=make('New title')
            index['pages'][0].update(url=next(iter(seen.values()))[0],revision='3')
            result=run([facts()],index,seen)
            self.assertEqual(result['counts']['reuse'],1)
            with self.assertRaises(ValueError):
                archive.plan(result,item['id'],RULES,'verified','another')
            index['pages'][0]['revision']='5'
            self.assertEqual(run([facts()],index,seen)['counts']['review'],1)
            self.assertEqual(cur.receipts(root,'13'),{})

    def test_known_topic_different_observations_require_append_review(self):
        data=run([facts()],make('根系的浇水频率'))
        act=data['curation']['actions'][0]
        self.assertEqual((act['action'],act['bucket']),('supplement','fix'))
        with self.assertRaises(ValueError):
            archive.plan(data,act['id'],RULES,'verified','wrong use')

    def test_ambiguous_page_or_rule_and_no_lexical_overreach(self):
        self.assertEqual(run([facts()],make('根系浇水','Roots need water'))['counts']['review'],1)
        self.assertEqual(run([facts()],make('Roots only'))['counts']['create'],1)
        self.assertEqual(run([facts('waterworks roots')])['curation']['actions'][0]['bucket'],'method')
        cfg=policy()
        cfg['routes']['shade']=dict(cfg['routes']['soil'],all=['light','water'])
        self.assertEqual(run([facts('Sun, roots, water')],config=cfg)['counts']['review'],1)
        cfg=policy()
        cfg['concepts']['root'].append('plant')
        cfg['concepts']['water'].append('plant health')
        self.assertEqual(run([facts('plant health')],config=cfg)['curation']['actions'][0]['bucket'],'method')

    def test_version_and_producer_boundaries(self):
        a,b=facts(version='1.0'),facts('water roots 2',version='2.0')
        data=run([a,b])
        self.assertEqual(len(data['skills']),2)
        self.assertEqual(data['counts']['create'],2)
        self.assertEqual(run([a],make('water roots'))['counts']['review'],1)
        other=facts('Water for roots',producer='florist')
        self.assertEqual(len(run([facts(),other])['skills']),2)

    def test_classify_generic_title_with_independent_body_signals(self):
        e=facts('Seasonal notes')
        e.update(observation='dry roots',action='water once')
        self.assertEqual(run([e])['curation']['actions'][0]['bucket'],'fix')
        e.update(observation='dry soil')
        self.assertEqual(run([e])['curation']['actions'][0]['bucket'],'method')

    def test_missing_inventory_and_mixed_tenants(self):
        idx=make('x','y')
        idx['pages'][0].update(url='https://other.feishu.cn/wiki/Test')
        with self.assertRaises(ValueError):run([facts()],idx)
        d=run([facts()])
        cur.consolidate(d,policy(),None,{})
        self.assertEqual(d['counts']['review'],1)
        with self.assertRaises(ValueError):
            cur.validate(dict(policy(),unexpected=True))

    def test_supplement_binds_exact_url_and_revision_and_rolls_back(self):
        api=Wiki()
        graph=mapping()
        cases=make('water roots')
        cases['pages'][0].update(url=graph['nodes']['roots']['url'],revision='1')
        data=run([facts()],cases)
        data['curation']['space_id']='9'
        req=dict(schema='learn-links/1',rows=[dict(page='roots',heading='Case',note='New observation',links=['soil'])])
        doc=links.plan(api,graph,req,data)
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            run_link=lambda d,undo=False:links.apply(api,graph,doc,cur.rsi.fingerprint(doc),state,
                                                    rollback=undo,bundle=d)
            with self.assertRaises(ValueError):run_link(None)
            with self.assertRaises(ValueError):run_link(dict(data,other=True))
            self.assertEqual(run_link(data)['changed'],1)
            self.assertEqual(run_link(data)['changed'],0)
            self.assertEqual(len(cur.receipts(state,'9')),1)
            import learn_impact
            self.assertEqual(len(learn_impact.archives(state)),1)
            self.assertEqual(run_link(data,True)['changed'],1)
            self.assertFalse(cur.receipts(state,'9'))
            self.assertFalse(learn_impact.archives(state))

    def test_merged_feedback_tracks_each_constituent(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            merged=run([facts(),facts('root irrigation','inspect')])['skills'][0]
            path=state/'learn/feedback.sqlite3'
            path.parent.mkdir()
            with closing(sqlite3.connect(path)) as db,db:
                db.execute('create table decisions(skill,item,task,version,pin,action)')
                db.execute('create table merged_items(skill,member,task,combined,pin)')
                for child in merged['members']:
                    for t in child['tasks']:
                        db.execute('insert into decisions values(?,?,?,?,?,?)',
                                   ('grower',merged['id'],t,'1.0','abc','adopted'))
                        db.execute('insert into merged_items values(?,?,?,?,?)',
                                   ('grower',child['id'],t,merged['id'],'abc'))
            data=run([facts()])
            feedback.annotate(data,state)
            self.assertEqual(data['counts']['adopted'],1)
