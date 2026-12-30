"""Checks the post-task contract without calling Feishu or writing to a user's database."""
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch
import knowledge as k


class ReviewTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.state=self.root/'feedback'
        self.a='direct-'+'1'*20
        self.b='auto-'+'2'*20
        self.cfg={'handbook':{'type':'local','root':str(self.root/'manuals')}}
        (self.root/'manuals').mkdir()
        self.event=dict(topic='TrainCode',sources=['handbook'],complete=True,candidates=0,refs=[],origin={})

    def stage(self,events):
        return k.kr.stage(self.state,self.a,events)

    def test_suggest_links_only_for_matching_space_without_requests(self):
        site='https://garden.feishu.cn/wiki/'
        node=dict(url=site+'Soil',label='Soil',role='topic',terms=['TrainCode'],topics=[],state='reference')
        profile=dict(schema='learn-map/1',space_id='42',nodes={'soil':node})
        config=dict(sources={'wiki':dict(space_backup=dict(space_id='42',alias='garden',enabled=True,site=site))})
        rows=[dict(topic='TrainCode',kind='gap',sources=[s]) for s in ['garden','plants','other']]
        with patch.object(k.kb,'call_lark',side_effect=AssertionError):
            k.subject_hints(rows,config,profile)
        self.assertEqual(rows[0]['relations']['status'],'review_only')
        self.assertFalse(any('relations' in row for row in rows[1:]))

    def write(self,name,text,version='1'):
        body='---\nmanual: Transit\nversion: '+version+'\n---\n'+text+'\n'
        (self.root/'manuals'/name).write_text(body,encoding='utf8')

    def test_success_with_conflict_and_gap_no_raw_text(self):
        self.write('a.md','RouteKey must be present. NOT_FOR_STORAGE')
        self.write('b.md','RouteKey is optional.')
        report=k.kb.search(self.cfg,'RouteKey',['local'])
        self.stage([k.kr.observe(report,self.cfg),self.event,self.event])
        result=k.finish(self.state,self.a,'passed')
        self.assertEqual(result['counts']['conflict'],1)
        self.assertEqual(result['counts']['gap'],1)
        self.assertEqual(result['new'],2)
        directory=Path(result['review'])
        obj=k.load(directory/'findings.json')
        k.evidence.validate(obj)
        pack=k.load(directory/'packet.json')
        matches=[c['matches']['RouteKey'] for c in pack['cases'].values() if 'RouteKey' in c['matches']]
        self.assertEqual(len(matches[0]),2)
        self.assertNotIn('NOT_FOR_STORAGE',json.dumps(pack))
        self.assertNotIn(b'NOT_FOR_STORAGE',(self.state/'knowledge.sqlite3').read_bytes())
        self.assertEqual(result,k.finish(self.state,self.a,'passed'))
        with self.assertRaises(ValueError):self.stage([self.event])

    def test_distinct_versions_are_not_conflicts(self):
        self.write('a.md','RouteKey must be present.')
        self.write('b.md','RouteKey is optional.','2')
        self.stage([k.kr.observe(k.kb.search(self.cfg,'RouteKey',['local']),self.cfg)])
        self.assertNotIn('review',k.finish(self.state,self.a,'passed'))

    def test_failed_partial_or_preview_not_a_gap(self):
        self.stage([dict(self.event,complete=False),dict(self.event,topic='Ticket',candidates=1)])
        result=k.finish(self.state,self.a,'blocked')
        self.assertNotIn('review',result)
        self.assertEqual((result['counts']['uncertain'],result['counts']['incomplete']),(1,1))

    def test_same_sample_does_not_create_another_proposal(self):
        ev=dict(self.event,origin=dict(sample='3'*64))
        self.stage([ev])
        a=k.finish(self.state,self.a,'passed')
        k.kr.stage(self.state,self.b,[ev])
        b=k.finish(self.state,self.b,'failed')
        self.assertEqual((a['new'],b['new']),(1,0))
        row,=k.queue(self.state)
        self.assertEqual((row['tasks'],row['distinct_inputs']),(2,1))

    def test_generic_findings_no_network_and_empty_inputs(self):
        raw=dict(skill='routing',schema='skill-findings/0.1',complete=True,
                 findings=[dict(id='one',check='not_found',subject='FareGroup',
                          scope={'version':'2'},evidence=[{'location':'private'}])])
        path=self.root/'results.json'
        path.write_text(json.dumps(raw),encoding='utf8')
        with patch('kb_search.call_lark') as cli:
            events=k.collect(path,self.cfg,{})
        cli.assert_not_called()
        self.assertEqual(events[0]['topic'],'FareGroup')
        self.assertNotIn('private',str(events))
        raw['complete']=False
        path.write_text(json.dumps(raw),encoding='utf8')
        with self.assertRaises(ValueError):k.collect(path,self.cfg,{})
        self.assertNotIn('review',k.finish(self.state,self.a,'passed'))

    def test_failed_hook_does_not_break_others(self):
        self.stage([self.event])
        rows=k.on_finish(self.state,['bad-id',self.a],'passed')
        self.assertTrue(rows['bad-id']['pending'])
        self.assertEqual(rows[self.a]['new'],1)

    def test_reject_credential_and_invalid_ids(self):
        for t in ('../other','bearer private','name@example.com','http://no','ghp_notasecret','10.20.30.40'):
            with self.assertRaises(ValueError):k.kr.label(t)
        with self.assertRaises(ValueError):k.kr.valid_task('../x')
        self.assertEqual(k.kr.label('TrainMode'),'TrainMode')

    def test_only_scoped_opposing_evidence(self):
        self.assertIsNone(k.kr.claim('禁止开启 fast_link_debug','fast_link'))
        self.assertIsNone(k.kr.claim('覆盖 fast_link_debug。必须开启 next_fast_link','fast_link'))
        self.assertIsNone(k.kr.claim('This route is optional.','TransitKey'))
        self.assertEqual(k.kr.claim('必须开启默认开关','默认开关'),'positive')
        self.assertEqual(k.kr.claim('不需要开启默认开关','默认开关'),'negative')
        mixed=dict(self.event,candidates=2,refs=[
            dict(location='a',source='x',polarity='positive'),
            dict(location='b',source='x',polarity='negative')])
        self.assertFalse(k.kr.classify([mixed])[0])

    def test_scoped_observations_and_input_groups(self):
        self.stage([self.event, dict(self.event,origin=dict(scope='a',sample='4'*64)),
                    dict(self.event,origin=dict(scope='a',sample='5'*64))])
        r=k.finish(self.state,self.a,'passed')
        self.assertEqual(r['proposals'],1)
        self.assertEqual(k.queue(self.state)[0]['distinct_inputs'],2)

    def test_version_scoped_search(self):
        self.write('route.md','TrainCode available','1')
        for version in ['1','2','3']:
            result=k.kb.search(self.cfg,'TrainCode',['local'],version=version)
            self.stage([k.kr.observe(result,self.cfg)])
        out=k.finish(self.state,self.a,'passed')
        self.assertEqual(out['counts']['found'],1)
        self.assertEqual(out['counts']['gap'],2)
        self.assertEqual(len(k.queue(self.state)),2)

if __name__=='__main__':unittest.main()
