"""Offline-only tests. No credentials, real accounts or external services."""
import contextlib, json, sqlite3, tempfile, unittest, zipfile, io
from pathlib import Path
from unittest.mock import patch
import kb_vault as v
import kb_search as kb
import kb_snapshot as sn
from cryptography.exceptions import InvalidTag

HOST='https://example.feishu.cn/wiki/'
URL=HOST+'change'


class Simulated:
    def __init__(self):
        self.src=dict(roots={'botany':HOST+'plants'},snapshots={'url':HOST+'admin','space_id':'99','enabled':True})
        self.state=dict(seq=0,tip=None,pin=None)
        self.saved={}
        self.work=Path('.')

    def head(self):return self.state.copy()
    def get(self,h):return self.saved[h]
    def put(self,b):
        h=v.checksum(b);self.saved[h]=b;return h
    def select(self,old,seq,tip,pin):
        if self.state!=old:raise ValueError("head changed")
        self.state=dict(seq=seq,tip=tip,pin=pin)
        return self.state.copy()

    def add(self,n,q,attachment=None):
        content='<title>Observations</title><h1>'+q+'</h1><p>PlantHistory</p>'
        if attachment:content+='<img src="example"/>'
        record=dict(url=URL,root='botany',space_id='99',node='change',obj='spring',
                    parent='plants',kind='docx',title='Observations',revision=str(n),xml=content)
        return sn.commit(self,[record],lambda token,kind:attachment,first=n==1)


class VaultTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.key=self.root/'private.key'
        v.generate_key(self.key)
        self.repo=v.Vault(self.root/'store',self.key,True)
        self.remote=Simulated()
        self.remote.add(1,'PlumBlossom',b'original-data')
        self.remote.add(2,'SweetPlum',b'original-data')

    def test_incremental_pin_and_dedup(self):
        v.mirror(self.repo,self.remote,1)
        v.select(self.repo,'1')
        self.assertEqual(v.mirror(self.repo,self.remote)['new_objects'],1)
        self.assertEqual(self.repo.choose()['seq'],1)
        self.assertEqual(self.repo.head()['seq'],2)
        self.assertEqual(v.mirror(self.repo,self.remote)['new_objects'],0)
        self.assertEqual(v.select(self.repo,'latest')['seq'],2)

    def test_offline_restore_and_index(self):
        v.mirror(self.repo,self.remote)
        dest=self.root/'restore'
        with patch('kb_search.call_lark',side_effect=AssertionError('not allowed')),patch('socket.socket',side_effect=AssertionError('offline')):
            a=v.restore(self.repo,dest)
            self.assertEqual(a['index']['pages'],1)
            self.assertEqual((dest/'wiki-current/assets'/v.checksum(b'original-data')).read_bytes(),b'original-data')
            src={'copy':dict(type='snapshot',root=str(dest))}
            self.assertEqual(kb.search(src,'SweetPlum',['all'])['sources']['copy']['matched'],1)
            self.assertFalse(kb.search(src,'PlumBlossom',['all'])['sources']['copy']['hits'])
            with self.assertRaises(ValueError):v.restore(self.repo,dest)
            self.assertEqual(v.restore(self.repo,self.root/'old','1')['seq'],1)

    def test_cannot_read_with_wrong_key(self):
        bad=self.root/'other.key';v.generate_key(bad)
        with self.assertRaises(InvalidTag):v.Vault(self.repo.root,bad)
        with self.assertRaises(FileExistsError):v.generate_key(self.key)
        with self.assertRaises(ValueError):v.Vault(self.repo.root,self.repo.root/'private.key')

    def test_truncated_object_and_no_partial_output(self):
        v.mirror(self.repo,self.remote)
        self.repo.root.joinpath(self.repo.name(self.repo.head()['tip'])).write_bytes(b'bad')
        with self.assertRaises(ValueError):v.restore(self.repo,self.root/'bad')
        self.assertFalse((self.root/'bad').exists())
        self.assertEqual(v.select(self.repo,'1')['seq'],1)

    def test_tamper_is_rejected(self):
        v.mirror(self.repo,self.remote)
        tip=self.repo.head()['tip'];p=self.repo.root/self.repo.name(tip)
        encrypted=p.read_bytes()
        self.assertNotIn(b'SweetPlum',encrypted)
        p.write_bytes(encrypted[:-1]+bytes([encrypted[-1]^1]))
        with self.assertRaises(InvalidTag):v.restore(self.repo,self.root/'bad')
        self.assertFalse((self.root/'bad').exists())

    def test_failed_transfer_keeps_old_and_retries(self):
        v.mirror(self.repo,self.remote,1)
        old=self.repo.head()
        with patch.object(self.repo,'publish',side_effect=OSError('out of space')):
            with self.assertRaises(OSError):v.mirror(self.repo,self.remote)
        self.assertEqual(self.repo.head(),old)
        self.assertEqual(v.mirror(self.repo,self.remote)['imported'][0]['seq'],2)

    def test_decline_divergence(self):
        v.mirror(self.repo,self.remote)
        self.remote.state['tip']='1'*64
        with self.assertRaises(ValueError):v.mirror(self.repo,self.remote)

    def test_empty_retired_and_unstructured_documents(self):
        lone=dict(url=HOST+'plain',root='botany',space_id='99',node='plain',obj='obj',
                  parent='plants',kind='docx',title='untitled',revision='1',xml='<p>fresh water</p>')
        sn.commit(self.remote,[lone],None)
        sn.commit(self.remote,[],None,[(URL,3),(lone['url'],2)])
        v.mirror(self.repo,self.remote)
        self.assertEqual(v.restore(self.repo,self.root/'empty')['index']['pages'],0)
        self.assertEqual(v.restore(self.repo,self.root/'three','3')['index']['pages'],2)

    def test_old_restore_survives_broken_newer_manifest(self):
        v.mirror(self.repo,self.remote)
        p=self.repo.root/self.repo.manifest_key(2)
        p.write_bytes(b'not an intact version')
        self.assertEqual(v.restore(self.repo,self.root/'older','1')['seq'],1)
        with self.assertRaises(ValueError):v.restore(self.repo,self.root/'bad')
        (self.repo.root/'current').write_bytes(b'truncated')
        rescue=v.Vault(self.repo.root,self.key,rescue=True)
        with self.assertRaises(ValueError):rescue.choose('latest')
        self.assertEqual(v.restore(rescue,self.root/'rescued','1')['seq'],1)

    def test_bad_original_metadata_prevents_acceptance(self):
        s=io.BytesIO()
        with zipfile.ZipFile(s,'w') as z:z.writestr('A.md',b"Garden")
        raw=s.getvalue();h=v.checksum(raw)
        spec=dict(items={'sample/A.md':[v.checksum(b'Garden'),7,'document']},
                  packages=[dict(prefix='sample/',sha=h,size=len(raw))])
        with patch.object(self.repo,'get',return_value=raw):
            with self.assertRaises(ValueError):v.check_base(self.repo,spec)
            spec['items']['sample/A.md'][1]=6
            v.check_base(self.repo,spec)

    def test_auto_when_source_moves_and_repeat(self):
        index=self.root/'catalog.db'
        v.catalog.build([dict(url=URL,space_id='99',parent='plants',
                    revision=1,xml='<title>Cultivation</title>')],index)
        initial=v.mirror(self.repo,self.remote,1)
        src=dict(self.remote.src,catalog=str(index),
                 vault=dict(path=str(self.repo.root),keyfile=str(self.key),enabled=True))
        with patch.dict('os.environ',{'KB_REVIEW_OFFLINE':''}):
            with patch.object(sn,'Remote',side_effect=OSError('network')):
                self.assertEqual(v.update(src,self.remote.head())['status'],'pending')
            with patch.object(sn,'Remote',return_value=self.remote):
                res=v.update(src)
                self.assertEqual(res['new_objects'],1)
                self.assertEqual(res['seq'],2)
                self.assertEqual(v.update(src)['new_objects'],0)

    def test_marked_up_words_and_hidden_titles(self):
        sample=dict(url=HOST+'styled',root='botany',space_id='99',node='styled',obj='s',
                    parent='plants',kind='docx',title='Local archive',revision='1',
                    xml='<p>fore<b>cast</b></p><table><tr><td>Red</td><td>Rose</td></tr></table>')
        sn.commit(self.remote,[sample],None)
        v.mirror(self.repo,self.remote)
        out=self.root/'out';v.restore(self.repo,out)
        cfg={'read':dict(type='snapshot',root=str(out))}
        def search(q):
            return kb.search(cfg,q,['all'])['sources']['read']
        self.assertTrue(search('Local archive')['hits'])
        self.assertTrue(search('forecast')['hits'])
        self.assertFalse(search('RedRose')['hits'])
        (out/'wiki-current/offline.sqlite').rename(out/'first-index.sqlite')
        self.assertEqual(search('forecast')['status'],'error')

    def test_explicit_rescue_with_corrupt_pointer(self):
        v.mirror(self.repo,self.remote)
        (self.repo.root/'current').write_bytes(b'damaged')
        target=self.root/'safe'
        vault=v.Vault(self.repo.root,self.key,rescue=True)
        self.assertEqual(v.restore(vault,target,'1')['seq'],1)

    def test_display_a_page_with_no_line_number(self):
        v.mirror(self.repo,self.remote)
        out=self.root/'recovered'
        v.restore(self.repo,out)
        report=kb.search({'kb':dict(type='snapshot',root=str(out))},'SweetPlum',['all'])
        with contextlib.redirect_stdout(io.StringIO()) as display:kb.render(report)
        self.assertIn('SweetPlum',display.getvalue())
        self.assertIn('reading.md',display.getvalue())

    def test_abort_if_key_is_lost(self):
        v.mirror(self.repo,self.remote)
        with self.assertRaises(FileNotFoundError):v.Vault(self.repo.root,self.root/'no.key')

    def test_no_writers_in_parallel(self):
        with self.repo.writer():
            with self.assertRaises(RuntimeError):v.mirror(self.repo,self.remote)

    def test_offline_update_skips_network(self):
        with patch.dict('os.environ',{'KB_REVIEW_OFFLINE':'1'}),patch('kb_search.call_lark',side_effect=AssertionError):
            self.assertEqual(v.update(dict(vault=dict(enabled=True)))['status'],'offline')


if __name__=='__main__':unittest.main()
