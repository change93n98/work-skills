"""Offline contract tests using a synthetic Wiki and separate encrypted generations."""
from contextlib import closing
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import kb_alias
import kb_backup_index
import kb_catalog as cat
import kb_delta as delta
import kb_offline
import kb_scopes
import kb_search as kb
import kb_space as sp
import kb_space_restore
import kb_vault

HOST='https://example.feishu.cn/wiki/'


def entry(token,parent='',edit='100',kind='docx'):
    return dict(node=token,obj='obj'+token,space_id='99',parent=parent,kind=kind,
                title=token,url=HOST+token,edit=edit)


def text(topic,rev=1):
    return dict(xml='<title>Field guide</title><h1>'+topic+'</h1><p>Notes on '+topic+'</p>',
                revision=str(rev),warnings=[])


def workbook(year,content='abc'):
    raw=io.BytesIO()
    with zipfile.ZipFile(raw,'w') as z:
        z.writestr(zipfile.ZipInfo('xl/workbook.xml',(year,1,1,12,0,0)), content)
    return raw.getvalue()


class SpaceTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.path=self.root/'live.sqlite'
        cat.build([],self.path,allow_empty=True)
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute('CREATE TABLE cloud_scope(url TEXT PRIMARY KEY,root TEXT,root_url TEXT,parent TEXT)')
        k=self.root/'key'
        kb_vault.generate_key(k)
        self.v=kb_vault.Vault(self.root/'vault',k,True)
        self.s=dict(catalog=str(self.path),type='feishu',spaces=[dict(name='Garden',id='99'),dict(name='Other',id='55')],
                    roots={'plants':HOST+'a'},failover=dict(enabled=True),
                    space_backup=dict(enabled=True,site=HOST,space_id='99',path=str(self.v.root),keyfile=str(k),alias='garden'))
        self.tree={'a':entry('a'),'b':entry('b','a'),'c':entry('c')}
        self.docs={'a':text('Index'),'b':text('Pear'),'c':text('Rose')}
        env=patch.dict(os.environ,{})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("KB_REVIEW_OFFLINE",None)
        for name,impl in [('discover',lambda s:dict(self.tree)),('node_at',lambda s,t:self.tree[t]),
                          ('load_doc',lambda s,p:self.docs[p['node']])]:
            m=patch.object(sp,name,side_effect=impl)
            m.start()
            self.addCleanup(m.stop)

    def first(self):
        self.assertEqual(sp.sync(self.s,full=True)['seq'],1)

    def edit(self,token,word='New',revision=2):
        self.docs[token]=text(word,revision)
        self.tree[token]=dict(self.tree[token],edit=str(100+revision))
        row=dict(self.tree[token],**self.docs[token])
        delta.apply_live(self.s,row)

    def test_new_root_snapshotted_and_empty_delta(self):
        self.first()
        raw=self.v.head()
        self.assertEqual(sp.sync(self.s,full=True)['changed'],0)
        self.assertEqual(self.v.head(),raw)
        self.tree['d']=entry('d')
        self.docs['d']=text('Grace')
        r=sp.sync(self.s,full=True)
        self.assertEqual((r['changed'],r['read'],r['new_objects']),(1,1,2))
        self.assertEqual(sp.verify(self.v,self.v.choose())['pages'],4)
        self.assertIn(HOST+'d',cat.lookup(self.path,['99'],'Grace'))

    def test_archive_and_outage_do_not_mix_scopes(self):
        self.first()
        sources=kb_scopes.sources(dict(sources={'wiki':self.s}))
        with patch('kb_search.call_lark',side_effect=kb.SearchError('feishu_network')) as cli:
            a=kb.search(sources,'Rose',['garden'])['sources']['garden']
            self.assertEqual((a['mode'],a['snapshot_seq'],a['roots']),('backup',1,['Garden']))
            self.assertTrue(kb_scopes.inspect_topic(sources['garden'],'Rose',3)['hits'])
            self.assertFalse(kb.search(sources,'Rose',['plants'])['sources']['plants']['hits'])
            self.assertEqual(cli.call_count,1)

    def test_stale_update_or_partial_read_does_not_advance(self):
        self.first()
        self.edit('b')
        self.docs['b']=text('Old',1)
        self.assertEqual(sp.update(self.s)['status'],'pending')
        self.assertEqual(self.v.head()['seq'],1)
        self.assertEqual(sp.needs_refresh(self.s)[1],1)
        self.docs['b']=text('New',2)
        self.assertEqual(sp.update(self.s)['seq'],2)
        self.assertEqual(sp.needs_refresh(self.s)[1],0)

    def test_alias_version_and_restored_search(self):
        self.first()
        kb_alias.bind(self.s,kb_alias.key('Past caption'),HOST+'b','1',HOST+'a','b')
        sp.sync(self.s,full=True)
        self.assertTrue(kb_backup_index.search(self.s,'Past caption',2)['hits'])
        d=self.root/'local'
        stats=kb_space_restore.restore(self.v,d)
        self.assertEqual(stats['index']['pages'],3)
        self.assertTrue(kb_offline.offline(dict(root=str(d)),'Past caption',2)['hits'])
        with self.assertRaises(ValueError):kb_space_restore.restore(self.v,d)

    def test_atomic_refusal_of_bad_ancestry(self):
        self.first()
        self.tree['a']=entry('a','b')
        with self.assertRaises(ValueError):sp.sync(self.s,full=True)
        self.assertEqual(self.v.head()['seq'],1)

    def test_missing_is_not_a_tombstone(self):
        self.first()
        del self.tree['c']
        with self.assertRaises(ValueError):sp.sync(self.s,full=True)
        self.assertEqual(self.v.head()['seq'],1)
        delta.apply([dict(url=HOST+'c',space_id='99',revision=2,deleted=True)],self.path,['99'],source=self.s)
        self.assertEqual(sp.sync(self.s)['removed'],1)
        self.assertEqual(len(sp.inventory(self.v,self.v.choose(1))),3)
        self.assertEqual(len(sp.inventory(self.v,self.v.choose())),2)

    def test_rollback_preserves_newer_updates(self):
        self.first()
        self.edit('c')
        sp.sync(self.s)
        sp.select(self.v,'1')
        self.edit('c','Later',3)
        self.assertEqual(sp.sync(self.s)['seq'],3)
        self.assertTrue(kb_backup_index.search(self.s,'Rose',2)['hits'])
        sp.select(self.v,'latest')
        self.assertTrue(kb_backup_index.search(self.s,'Later',2)['hits'])

    def test_corruption_detected_without_touching_output(self):
        self.first()
        p=sp.inventory(self.v,self.v.choose())['c']
        path=self.v.root/self.v.name(p['xml_sha'])
        path.write_bytes(b'X'*path.stat().st_size)
        dst=self.root/'new'
        with self.assertRaises(kb_backup_index.InvalidTag):kb_space_restore.restore(self.v,dst)
        self.assertFalse(dst.exists())

    def test_sheet_archive_and_board_order(self):
        a=workbook(2001)
        self.assertEqual(sp.workbook_identity(a),sp.workbook_identity(workbook(2002)))
        self.assertNotEqual(sp.workbook_identity(a),sp.workbook_identity(workbook(2001,'edited')))
        rows=[dict(id='a',z_index=1),dict(id='b',z_index=2)]
        key=lambda items:sp.board_identity(json.dumps(dict(nodes=items)))
        self.assertEqual(key(rows),key(rows[::-1]))
        self.assertNotEqual(key(rows),key([rows[0],dict(rows[1],z_index=3)]))

    def test_attachment_failure_resume_and_inline_svg(self):
        self.docs['b']['xml']+='<whiteboard token="board"/><sheet token="worksheet"/>'
        payload={'whiteboard':json.dumps(dict(nodes=[dict(type='image',id='i',image=dict(token='img')),
              dict(type='image',id='v',image=dict(token='<svg/>'))])).encode(),
              'preview':b'\xff\xd8\xffpreview','img':b'embedded','sheet':workbook(2001)}
        def download(src,kind,token):
            return payload[kind]
        with patch('kb_space.binary',side_effect=download):
            self.first()
            self.assertEqual(sp.sync(self.s,audit=True)['changed'],0)
            payload['sheet']=workbook(2012,'new')
            self.assertEqual(sp.sync(self.s,audit=True)['changed'],1)
        state=sp.verify(self.v,self.v.choose())
        self.assertEqual(state['resources'],dict(whiteboard=1,preview=1,img=1,sheet=1))

    def test_standalone_file_and_unknown_kind(self):
        self.tree['f']=entry('f','a',kind='file')
        with patch('kb_space.binary',side_effect=IOError('incomplete')):
            with self.assertRaises(IOError):sp.sync(self.s)
        self.assertEqual(self.v.head()['seq'],0)
        with patch('kb_space.binary',return_value=b'upload'):
            self.first()
        with self.assertRaises(ValueError):sp.references(self.tree['a'],'<bitable/>')

    def test_writes_during_sync_remain_queued(self):
        self.first()
        self.edit('b')
        original=sp.publish
        def arrive(*args):
            r=original(*args)
            self.edit('b','Newest',3)
            return r
        with patch('kb_space.publish',side_effect=arrive):
            self.assertEqual(sp.sync(self.s)['pending'],1)
        self.assertEqual(sp.sync(self.s)['pending'],0)

    def test_unlisted_new_page_stays_queued(self):
        self.first()
        self.tree['d']=entry('d')
        self.edit('d')
        row=self.tree.pop('d')
        with self.assertRaises(ValueError):sp.sync(self.s,full=True)
        self.assertEqual(sp.needs_refresh(self.s)[1],1)
        self.tree['d']=row
        self.assertEqual(sp.sync(self.s)['changed'],1)

    def test_no_subtree_configuration_required_for_file(self):
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute('DROP TABLE cloud_scope')
        self.first()
        self.tree['newfile']=entry('newfile',kind='file')
        delta.apply_live(self.s,dict(self.tree['newfile'],revision=0))
        with patch('kb_space.binary',return_value=b'notes'):
            self.assertEqual(sp.sync(self.s)['changed'],1)

    def test_warning_cannot_poison_a_retry(self):
        self.docs['b']['warnings']=['unavailable']
        with self.assertRaises(ValueError):sp.sync(self.s)
        self.docs['b']['warnings']=[]
        self.first()

    def test_scope_and_readonly_override(self):
        self.first()
        foreign=dict(self.s,space_backup=dict(self.s['space_backup'],space_id='55'))
        with self.assertRaises(ValueError):sp.store(foreign)
        with patch.dict(os.environ,KB_REVIEW_OFFLINE='1'),patch('kb_search.call_lark') as api:
            self.assertEqual(sp.update(self.s)['status'],'deferred')
            api.assert_not_called()


if __name__=='__main__':
    unittest.main()
