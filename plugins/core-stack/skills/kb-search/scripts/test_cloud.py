"""Offline fixtures for cloud-only search and restoration. No tenant-specific data."""
from pathlib import Path
from contextlib import closing
from tempfile import TemporaryDirectory
import io, sqlite3, unittest, zipfile
from unittest.mock import patch

import kb_search as k
import kb_catalog as catalog
import kb_cloud as cloud
import kb_restore as restore
import kb_scopes as scope
import kb_delta

PREFIX='https://example.feishu.cn/wiki/'


class ScopeTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.index=self.base/'hints.db'
        self.src=dict(type='feishu',spaces=[dict(id='22',name='team')],catalog=str(self.index),
                      roots={'bus':PREFIX+'fleet'},recovery={'url':PREFIX+'index'})
        self.config={'sources':{'wiki':self.src},'default_sources':['wiki']}
        self.ss=scope.sources(self.config)
        self.bus=self.ss['bus']
        self.item=dict(url=PREFIX+'timetable',xml='<title>Title</title><h1>BusStop</h1>',
                       revision=3,space_id='22',parent='fleet')
        catalog.build([self.item],self.index)
        with closing(sqlite3.connect(self.index)) as db,db:
            db.execute('create table cloud_scope(url TEXT PRIMARY KEY,root TEXT,root_url TEXT,parent TEXT)')
            db.execute("insert into cloud_scope values (?,?,?,?)",(self.item['url'],'bus',PREFIX+'fleet','fleet'))
        scope.add_metadata(self.src,self.index,[dict(urls=[self.item['url']],manual='Timetable',version='v2')])

    def test_scope_and_versions(self):
        self.assertEqual(scope.memberships(self.bus),{self.item['url']})
        self.assertFalse(scope.memberships(self.bus,'v1'))
        self.assertEqual(scope.memberships(self.bus,'V2'),{self.item['url']})
        self.assertFalse(scope.memberships(dict(self.bus,roots={'bus':PREFIX+'moved'})))

    def test_delta_new_move_delete(self):
        item=dict(self.item,url=PREFIX+'new',parent='timetable')
        kb_delta.apply([item],self.index,['22'])
        self.assertIn(item['url'],scope.memberships(self.bus))
        kb_delta.apply([dict(item,revision=4,parent='out')],self.index,['22'])
        self.assertNotIn(item['url'],scope.memberships(self.bus))
        kb_delta.apply([dict(self.item,deleted=True,revision=4)],self.index,['22'])
        self.assertFalse(scope.memberships(self.bus))

    @patch('kb_search.call_lark')
    def test_all_no_duplicate_requests_or_unwanted_local(self,cli):
        cli.return_value={'results':[]}
        with patch('kb_search.local',side_effect=AssertionError):
            r=k.search(self.ss,'noresult',['all'])
        self.assertEqual(list(r['sources']),['wiki'])
        self.assertEqual(cli.call_count,1)
        with self.assertRaises(k.SearchError):k.search(self.ss,'x',['local'])

    @patch('kb_search.call_lark')
    def test_scoped_search_blocks_wrong_root(self,cli):
        cli.return_value={'results':[dict(entity_type='WIKI',result_meta=dict(doc_types='DOCX',
                                         url=PREFIX+'other?visible_space_id=22'))]}
        self.assertEqual(k.feishu(self.bus,'Zebra',3,0)['hits'],[])

    @patch('kb_search.call_lark')
    def test_private_review_does_not_send_topic(self,cli):
        cli.side_effect=[dict(space_id='22',obj_type='docx',obj_token='obj',node_token='timetable',
                              node_type='origin',title='Hours',parent_node_token='fleet'),
                         dict(document=dict(document_id='obj',revision_id=3,
                              content='<p id="here">BusStop is required</p>'))]
        with patch.dict('os.environ',{'KB_REVIEW_OFFLINE':''}):
            result=scope.inspect_topic(self.bus,'BusStop',4)
        self.assertEqual(result['hits'][0]['version'],'v2')
        self.assertNotIn('BusStop',str(cli.call_args_list))
        self.assertNotIn('+search',str(cli.call_args_list))

    @patch('kb_search.call_lark')
    def test_offline_and_no_index(self,cli):
        with patch.dict('os.environ',{'KB_REVIEW_OFFLINE':'1'}):
            self.assertEqual(scope.inspect_topic(self.bus,'BusStop',3)['status'],'partial')
        with self.assertRaises(k.SearchError):k.feishu(dict(self.bus,catalog='not-an-index'),'BusStop',3,0)
        cli.assert_not_called()

    @patch('kb_cloud.discover')
    @patch('kb_cloud.load')
    def test_partial_rebuild_never_replaces_valid_catalog(self,fetch,discover):
        start=self.index.read_bytes()
        discover.return_value=[dict(kind='docx'),dict(kind='docx')]
        fetch.side_effect=ValueError("incomplete")
        with self.assertRaises(ValueError):cloud.rebuild(self.src,self.index,1)
        self.assertEqual(self.index.read_bytes(),start)

    @patch('kb_search.call_lark')
    def test_moved_page_not_visible_in_old_alias(self,cli):
        item=dict(entity_type='WIKI',result_meta=dict(doc_types='DOCX',url=self.item['url']+'?visible_space_id=22'))
        cli.return_value={'results':[item]}
        with patch('kb_scopes.live_scope',side_effect=ValueError('moved')):
            r=k.feishu(self.bus,'BusStop',3,1)
            self.assertEqual(r['hits'],[])
            self.assertIn('unconfirmed_root',r['warnings'])
            cli.return_value={'results':[]}
            self.assertFalse(k.feishu(self.bus,'BusStop',3,1)['hits'])

    @patch('kb_search.call_lark')
    def test_version_filter_needs_current_revision(self,cli):
        item=dict(entity_type='WIKI',result_meta=dict(doc_types='DOCX',url=self.item['url']+'?visible_space_id=22'))
        cli.side_effect=[{'results':[item]},dict(document=dict(revision_id=4,content='BusStop'))]
        with patch('kb_scopes.live_scope',return_value={}):
            r=k.feishu(self.bus,'BusStop',2,1,version='v2')
            self.assertEqual(r['hits'],[])
            self.assertIn('unconfirmed_version',r['warnings'])

    @patch('kb_cloud.node',return_value={'node_token':'fleet','space_id':'22','obj_type':'docx'})
    @patch('kb_cloud.get',return_value={})
    def test_missing_tree_response(self,cli,n):
        start=self.index.read_bytes()
        with self.assertRaises(ValueError):cloud.rebuild(self.src,self.index,1)
        self.assertEqual(start,self.index.read_bytes())

    def test_reject_alias_conflict(self):
        with self.assertRaises(ValueError):scope.sources({'sources':dict(bus={'type':'local'},wiki=self.src)})


class ArchiveTests(unittest.TestCase):
    def test_unsafe_paths(self):
        with TemporaryDirectory() as d:
            for n in ('/base/a','d/../leak','d/C:/x','d/x:y','d/CON.txt','d/x\\z','d/../a','d/end.'):
                with self.assertRaises(ValueError):restore.member(Path(d),n)

    def test_validated_extract_and_duplicate_rejection(self):
        b=io.BytesIO()
        with zipfile.ZipFile(b,'w') as z:z.writestr('a.md',b'snapshot')
        with TemporaryDirectory() as d:
            root=Path(d);spec={'guide/a.md':[restore.digest(b'snapshot'),8,'document']}
            with self.assertRaises(ValueError):restore.extract(b,{'prefix':'guide/'},{},root,set())
            seen=set()
            restore.extract(b,{'prefix':'guide/'},spec,root,seen)
            self.assertEqual((root/'guide/a.md').read_bytes(),b'snapshot')
            with self.assertRaises(ValueError):restore.extract(b,{'prefix':'guide/'},spec,root,seen)

    def test_corrupt_input(self):
        b=io.BytesIO()
        with zipfile.ZipFile(b,'w') as z:z.writestr('manual/x.txt',b'wrong')
        with TemporaryDirectory() as d:
            root=Path(d)
            with self.assertRaises(ValueError):
                restore.extract(b,{}, {'manual/x.txt':['x',5,'text']},root,set())
            self.assertFalse((root/'manual/x.txt').exists())

    def test_existing_output_rejected_before_network(self):
        with TemporaryDirectory() as d:
            with self.assertRaises(ValueError):restore.restore({},Path(d))


if __name__=='__main__':unittest.main()
