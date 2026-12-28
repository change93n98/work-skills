"""Offline behavior tests for a two-version history. No network or personal documents."""
from pathlib import Path
from contextlib import closing
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import kb_catalog as cat
import kb_delta as delta
import kb_snapshot as sn

ROOT="https://example.feishu.cn/wiki/library"
URL="https://example.feishu.cn/wiki/entry"


def item(rev,word="Morning",image=False):
    return dict(url=URL,root="guides",space_id="42",node="entry",obj="doc",parent="library",
                kind="docx",title="Times",revision=str(rev),
                xml="<title>Times</title><h1>"+word+"</h1>"+('<img src="img1" name="photo.png"/>' if image else ''))


class Memory:
    def __init__(self):
        self.files={}
        self.control=dict(tip=None,pin=None,seq=0,revision=1)
        self.src=dict(spaces=[dict(id='42',name='Example')],roots={'guides':ROOT},snapshots={'url':ROOT+'store','space_id':'42','enabled':True})
        self.abort=False

    def head(self):return self.control.copy()

    def put(self,b):
        k=sn.checksum(b)
        self.files[k]=b
        return k

    def get(self,h):return self.files[h]

    def select(self,old,seq,tip,pin):
        if self.abort or old!=self.control:raise ValueError("conflict")
        self.control=dict(tip=tip,pin=pin,seq=seq,revision=old['revision']+1)
        return self.head()


class Snapshots(unittest.TestCase):
    def setUp(self):
        self.db=Memory()
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.db.work=self.root
        self.db.src['catalog']=str(self.root/'catalog.sqlite')
        cat.build([item(1)],self.db.src['catalog'])
        with closing(sqlite3.connect(self.db.src['catalog'])) as cx,cx:
            cx.execute("CREATE TABLE cloud_scope(url TEXT PRIMARY KEY,root TEXT,root_url TEXT,parent TEXT)")
            cx.execute("INSERT INTO cloud_scope VALUES (?,?,?,?)",(URL,'guides',ROOT,'library'))

    def start(self,image=False):
        return sn.commit(self.db,[item(1,image=image)],lambda t,k:b'picture',first=True)

    def change(self,record):
        return delta.apply([record],self.db.src['catalog'],['42'],source=self.db.src)

    def test_select_old_and_back_never_mutates_head_data(self):
        a=self.start(True)
        b=sn.commit(self.db,[item(2,"Night",True)],lambda t,k:b'picture')
        self.assertEqual((b['parent'],b['objects']),(a['tip'],0))
        sn.choose(self.db,'1')
        with patch.object(sn,'Remote',return_value=self.db):
            r=sn.restore(self.db.src,self.root/'old')
            self.assertEqual(r['version'],a['tip'])
            old=self.root/'old/wiki-current/pages/entry'
            self.assertIn("Morning",(old/'document.xml').read_text())
            self.assertEqual((self.root/'old/wiki-current/assets'/sn.checksum(b'picture')).read_bytes(),b'picture')
            sn.choose(self.db,'latest')
            r=sn.restore(self.db.src,self.root/'new')
            self.assertEqual(r['version'],b['tip'])
            self.assertIn('Night',(self.root/'new/wiki-current/pages/entry/document.xml').read_text())
            with self.assertRaises(ValueError):sn.restore(self.db.src,self.root/'old')

    def test_failure_leaves_previous_recovery_point(self):
        self.start()
        prior=self.db.head()
        self.db.abort=True
        with self.assertRaises(ValueError):sn.commit(self.db,[item(2)],None)
        self.assertEqual(self.db.head(),prior)
        self.assertEqual(len(sn.history(self.db)),1)

    def test_pin_survives_further_publication(self):
        a=self.start()
        sn.commit(self.db,[item(2)],None)
        sn.choose(self.db,a['tip'])
        c=sn.commit(self.db,[item(3)],None)
        self.assertEqual(sn.log(self.db)['selected'],a['tip'])
        self.assertEqual(sn.log(self.db)['tip'],c['tip'])

    def test_outbox_rollback_same_revision_and_retry(self):
        self.start()
        with self.assertRaises(cat.ET.ParseError):self.change(item(2)|dict(xml='<broken>'))
        self.assertFalse(sn.pending(self.db.src))
        self.assertIn(URL,cat.lookup(self.db.src['catalog'],['42'],'Morning'))
        next_doc=item(2,'Evening')
        self.change(next_doc);self.change(next_doc)
        self.assertEqual(len(sn.pending(self.db.src)),1)
        self.assertFalse(cat.lookup(self.db.src['catalog'],['42'],'Morning'))
        self.assertIn(URL,cat.lookup(self.db.src['catalog'],['42'],'Evening'))
        with patch.object(sn,'Remote',return_value=self.db),patch.object(sn,'fetch_changed',return_value=next_doc):
            self.db.abort=True
            self.assertEqual(sn.flush(self.db.src)['pending'],1)
            self.db.abort=False
            self.assertEqual(sn.flush(self.db.src)['pending'],0)
            self.assertEqual(sn.flush(self.db.src)['changed'],0)
            self.assertEqual(len(sn.history(self.db)),2)

    def test_unmanaged_pages_do_not_enter_queue(self):
        self.change(dict(item(2),parent='foreign'))
        self.assertFalse(sn.pending(self.db.src))

    def test_only_explicit_retirement(self):
        self.start()
        self.change(dict(item(2),deleted=True))
        self.assertEqual(sn.pending(self.db.src)[0]['deleted'],1)
        with patch.object(sn,'Remote',return_value=self.db):
            self.assertEqual(sn.flush(self.db.src)['retired'],1)
        self.assertEqual(sn.fold(sn.history(self.db))[0],{})
        self.assertEqual(len(sn.fold(sn.history(self.db),sn.history(self.db)[0][0])[0]),1)

    def test_corruption_stops_restore_before_promotion(self):
        self.start(True)
        a=sn.history(self.db)[0][1]
        k=next(iter(a['objects'].values()))['parts'][0]
        self.db.files[k]=b'corrupt'
        with patch.object(sn,'Remote',return_value=self.db):
            with self.assertRaises(ValueError):sn.restore(self.db.src,self.root/'bad')
        self.assertFalse((self.root/'bad').exists())

    def test_reject_incorrect_scope(self):
        self.start()
        self.db.src['roots']['guides']=ROOT+'2'
        with self.assertRaises(ValueError):sn.history(self.db)

    def test_last_sibling_removed_then_new_child(self):
        self.change(dict(item(2),deleted=True))
        row=dict(item(3),url=ROOT+'New',node='libraryNew')
        self.change(row)
        self.assertEqual(len(sn.pending(self.db.src)),2)

    def test_child_arriving_before_parent(self):
        parent=dict(item(1),url=ROOT+'P',node='libraryP')
        child=dict(item(1),url=ROOT+'C',node='libraryC',parent='libraryP')
        self.change(child)
        self.assertEqual(sn.pending(self.db.src),[])
        self.change(parent)
        self.assertEqual({p['url'] for p in sn.pending(self.db.src)},{parent['url'],child['url']})

    def test_same_token_new_content_and_obsolete_blob(self):
        self.start(True)
        h=sn.history(self.db)[0][1]
        previous=next(iter(h['objects'].values()))['parts'][0]
        sn.commit(self.db,[item(2,'New',True)],lambda *args:b'new content')
        self.db.files.pop(previous)
        self.assertEqual(sn.choose(self.db,'latest')['pages'],1)
        with patch.object(sn,'Remote',return_value=self.db):
            sn.restore(self.db.src,self.root/'out')
            self.assertEqual((self.root/'out/wiki-current/assets'/sn.checksum(b'new content')).read_bytes(),b'new content')

    def test_unsupported_chain_will_not_publish(self):
        self.start()
        prior=self.db.head()
        with patch.object(sn,'history',return_value=[None]*2048):
            with self.assertRaises(ValueError):sn.commit(self.db,[item(2)],None)
        self.assertEqual(self.db.head(),prior)

    def test_direct_file_and_reconciliation(self):
        self.start()
        page=dict(item(1),kind='file',node='librarymap',url=ROOT+'map',revision=0)
        del page['xml']
        delta.apply_live(self.db.src,page)
        self.assertEqual([x['url'] for x in sn.pending(self.db.src)],[page['url']])
        with patch.object(sn,'Remote',return_value=self.db),patch.object(sn,'fetch_changed',return_value=page),patch.object(sn,'read_binary',return_value=b'filedata'):
            self.assertEqual(sn.flush(self.db.src)['changed'],1)
        listing=[item(2,'Different time')]
        with patch.object(sn,'Remote',return_value=self.db),patch.object(sn.cloud,'discover',return_value=listing),patch.object(sn.cloud,'load',return_value=listing[0]),patch.object(sn,'fetch_changed',return_value=listing[0]):
            result=sn.reconcile(self.db.src)
            self.assertEqual(result['pending'],0)
            self.assertEqual(result['missing'],[page['url']])
            self.assertEqual(result['batches'][0]['changed'],1)
            self.assertEqual(len(sn.fold(sn.history(self.db))[0]),2)

    def test_duplicate_and_stale(self):
        self.start()
        self.assertEqual(sn.commit(self.db,[item(1)],None)['changed'],0)
        with self.assertRaises(ValueError):sn.commit(self.db,[item(1,'Another')],None)
        with self.assertRaises(ValueError):sn.commit(self.db,[item(0)],None)


if __name__=='__main__':unittest.main()
