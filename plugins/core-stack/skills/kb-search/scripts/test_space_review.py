from pathlib import Path
from contextlib import closing
import tempfile
import sqlite3
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import kb_catalog
import kb_review
import kb_scopes
import kb_space
import kb_search


class ReviewTests(unittest.TestCase):
    def test_verified_title_has_no_polarity(self):
        with tempfile.TemporaryDirectory()as d:
            p=Path(d)/'db'
            url='https://example.feishu.cn/wiki/book'
            src=dict(type='feishu',space_scope='12',spaces=[dict(id='12',name='Home')],
                     catalog=str(p),space_backup=dict(site=url[:-4]))
            topic='Use shade'
            xml='<title>Use shade</title><p>Garden notes</p>'
            kb_catalog.build([dict(url=url,space_id='12',revision='4',xml=xml)],p)
            node=dict(obj_token='g',obj_type='docx',title=topic)
            doc=dict(revision_id=4,document_id='g',content=xml)
            with patch('kb_cloud.node',return_value=node),patch('kb_cloud.get',return_value={'document':doc}):
                info=kb_scopes.inspect_topic(src,topic,4)
                self.assertEqual(info['hits'][0]['match'],'title')
                result=kb_review.observe(dict(query=topic,sources=dict(home=info)),dict(home=src))
                self.assertNotIn('polarity',result['refs'][0])
                node['title']='Other'
                self.assertEqual(kb_scopes.inspect_topic(src,topic,4)['hits'],[])
                node['title']=topic
                doc['revision_id']=6
                self.assertEqual(kb_scopes.inspect_topic(src,topic,4)['hits'],[])

    def test_scheduled_wait_and_error_receipt(self):
        import json
        with tempfile.TemporaryDirectory() as temp:
            src=dict(catalog=str(Path(temp)/'index.db'),space_backup=dict(space_id='12',
                     site='https://example.feishu.cn/wiki/'),spaces=[dict(id='12')])
            error=kb_search.SearchError('feishu_timeout')
            error.attempts=3
            error.operation='wiki/nodes'
            with patch('kb_space.sync',side_effect=error) as fake:
                with self.assertRaises(kb_search.SearchError):
                    kb_space.scheduled(src)
                self.assertGreaterEqual(fake.call_args.kwargs['writer_timeout'],60)
            data=json.loads(next(Path(temp).glob('space-watch-*.json')).read_bytes())
            self.assertEqual((data['operation'],data['code'],data['status']),('wiki/nodes','feishu_timeout','pending'))

    def test_transient_bounded_permissions_never_retried(self):
        with patch('kb_space.time.sleep'),patch('kb_search.call_lark') as cli:
            cli.side_effect=[kb_search.SearchError("feishu_network"),dict(nodes=[])]
            self.assertEqual(kb_space.call({},'wiki','list'),dict(nodes=[]))
            cli.reset_mock()
            cli.side_effect=kb_search.SearchError("feishu_authorization")
            with self.assertRaises(kb_search.SearchError):
                kb_space.call({},'wiki','list')
            self.assertEqual(cli.call_count,1)
            cli.reset_mock()
            cli.side_effect=kb_search.SearchError('feishu_timeout')
            with self.assertRaises(kb_search.SearchError) as e:
                kb_space.call({},'wiki','list')
            self.assertEqual((e.exception.attempts,e.exception.operation,cli.call_count),(3,'wiki/list',3))
