"""Synthetic private knowledge space and disposable archives, no credentials or network."""
import copy
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from learn_archive import archive, plan, checked_bundle, check_text, history, xml_info, Wiki
import learn_aliases
from learn_input import kb_review,rsi
from derive import collapse
from contextlib import closing

HOST='https://example.feishu.cn/wiki/'
RULES=dict(source='notes',space_id='12',parents={k:HOST+k for k in
           ('fix','optimization','method','conflict','pending','verified','retired')})


def sample(kind='method'):
    return dict(id='x',kind=kind,title='Pruning',basis='Tracked tree growth',
                action='Compare cuttings',test='Inspect two plots',limit='Spring only')


class FakeWiki:
    def __init__(self):
        self.pages={}
        self.writes=0
        self.indexed=0
        self.allowed=True

    def guard(self,d):
        if not self.allowed:
            raise ValueError('denied')

    def find(self,d):
        return self.pages.get(d['title'],(None,None))[0]

    def preflight(self,d):
        pass

    def create(self,d):
        self.writes+=1
        self.pages[d['title']]=(HOST+str(self.writes),d['body'])
        return str(self.writes)

    def verify(self,d,url,expected=None):
        link,body=self.pages[d['title']]
        assert link==url
        check_text(d['body'],dict(content=body))
        return '3'

    def index(self,url,revision):
        self.indexed+=1
        return dict(updated=1)


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/'archive.sqlite3'
        self.api=FakeWiki()
        self.data=dict(knowledge=[sample()])
        self.request=plan(self.data,'x',RULES,'verified','Two plots compared')

    def send(self,req=None,pin=None):
        req=req or self.request
        return archive(req,pin or rsi.fingerprint(req),RULES,self.api,self.path)

    def test_pinned_idempotent_and_drift(self):
        r=self.send()
        self.assertTrue(r['created'])
        self.assertFalse(self.send()['created'])
        self.assertEqual(self.api.writes,1)
        self.api.pages['Pruning']=(r['url'],'<title>Pruning</title><p>Changed</p>')
        with self.assertRaises(ValueError):self.send()
        self.assertEqual(self.api.writes,1)

    def test_only_explicit_route_and_pin(self):
        with self.assertRaises(ValueError):self.send(pin='wrong')
        with self.assertRaises(ValueError):self.send(dict(self.request,parent=HOST+'wrong'))
        self.api.allowed=False
        with self.assertRaises(ValueError):self.send()
        self.assertEqual(self.api.writes,0)

    def test_hold_open_conflicts(self):
        for kind,status in [('conflict','conflict'),('gap','pending')]:
            data={'knowledge':[sample(kind)]}
            with self.assertRaises(ValueError):plan(data,'x',RULES,'verified','No review')
            self.assertEqual(plan(data,'x',RULES,status,'Evidence open')['route'],status)

    def test_no_create_after_ambiguous_outage(self):
        with patch.object(self.api,'create',side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):self.send()
        with self.assertRaises(ValueError):self.send()
        self.assertEqual(self.api.writes,0)

    def test_resume_after_readback_or_index_failure(self):
        with patch.object(self.api,'index',side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):self.send()
        self.assertFalse(self.send()['created'])
        self.assertEqual((self.api.writes,self.api.indexed),(1,1))

    def test_dry_run_failure_leaves_no_reserved_write(self):
        with patch.object(self.api,'preflight',side_effect=ValueError):
            with self.assertRaises(ValueError):self.send()
        self.assertTrue(self.send()['created'])

    def test_existing_name_cannot_be_overwritten(self):
        self.api.pages['Pruning']=(HOST+'another','<title>Pruning</title><p>Not ours</p>')
        with self.assertRaises(ValueError):self.send()
        self.assertEqual(self.api.writes,0)
        with closing(history(self.path)) as db:
            self.assertEqual(db.execute('select count(*) from journal').fetchone()[0],0)

    def test_empty_and_untrusted_content(self):
        for text in ['<p></p><p></p>','<img path="bad"/><p>Text</p>',
                     '<p>Text</p><p>password=example</p>','<p>Text</p><p><a href="file:///etc">bad</a></p>']:
            with self.assertRaises(ValueError):xml_info('<title>Title</title>'+text)

    def test_resolution_and_retirement_must_chain(self):
        data=dict(knowledge=[sample('conflict')])
        original=plan(data,'x',RULES,'conflict','Two sources')
        first=self.send(original)['url']
        def transition(status,previous):
            body=f'<title>{status}</title><p>Observed {status}</p><p><a href="{previous}">Evidence</a></p>'
            return plan(data,'x',RULES,status,'Rechecked conditions',body,previous)
        second=self.send(transition('resolved',first))['url']
        with self.assertRaises(ValueError):self.send(transition('retired',first))
        self.assertTrue(self.send(transition('retired',second))['created'])

    def test_alias_is_local_to_the_same_source_and_version(self):
        def observation(manual):
            refs=[dict(source='garden',manual=manual,location=HOST+side,polarity=side,version='2')
                  for side in ('positive','negative')]
            return dict(topic='seasons',sources=['garden'],complete=True,coverage=['search'],
                        refs=refs,candidates=2,origin={})
        a,b=observation('earlier'),observation('current')
        table={'garden':{'earlier':'current'}}
        before=copy.deepcopy(a)
        old=kb_review.classify([a])[0][0]['id']
        new=kb_review.classify([b])[0][0]['id']
        self.assertEqual(learn_aliases.canonical([a],table,kb_review),{old:new})
        self.assertEqual(a,before)
        self.assertFalse(learn_aliases.canonical([a],{'fruit':table['garden']},kb_review))
        b['refs'][0]['version']='3'
        self.assertFalse(kb_review.classify([b])[0])

    def test_same_issue_multiple_producers(self):
        x=dict(id='issue',skill='x',tasks=['a'],disposition='linked',basis='same',priority=1,evidence=['left'])
        y=dict(x,skill='y',tasks=['b'],evidence=['right'])
        combined,=collapse([x,y])
        self.assertEqual(combined['producers'],['x','y'])
        self.assertEqual(combined['tasks'],['a','b'])
        self.assertEqual(combined['evidence'],['left','right'])


if __name__=='__main__':
    unittest.main()
