"""Synthetic botany collection. No live services, credentials or user state."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import kb_catalog as catalog
import kb_delta as delta
import kb_failover as route
import kb_review as review
import kb_scopes as scopes
import kb_search as kb
import kb_snapshot as snapshot
import kb_vault as store
import kb_backup_index as standby
from test_vault import Simulated, HOST, URL


class FailoverTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("KB_REVIEW_OFFLINE", None)
        self.root = Path(tmp.name)
        self.key = self.root/"key"
        store.generate_key(self.key)
        self.vault = store.Vault(self.root/"vault", self.key, True)
        self.remote = Simulated()
        self.remote.src["roots"]["alpine"] = HOST+"cliff"
        self.remote.add(1, "PlumBlossom")
        store.mirror(self.vault, self.remote)
        self.path = self.root/"hint.db"
        catalog.build([], self.path, allow_empty=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE cloud_scope(url TEXT PRIMARY KEY,root TEXT,root_url TEXT,parent TEXT)")
            db.execute("INSERT INTO cloud_scope VALUES(?,?,?,?)", (URL,"botany",HOST+"plants","plants"))
        self.src = dict(self.remote.src, type="feishu", catalog=str(self.path),
                        vault=dict(path=str(self.vault.root),keyfile=str(self.key),enabled=True),
                        spaces=[dict(id="99",name="Herbarium")],failover=dict(enabled=True))
        self.sources = scopes.sources({"sources":{"notes":self.src}})
        self.alias = self.sources["botany"]

    def search(self, q="PlumBlossom", name="notes", **options):
        return kb.search(self.sources,q,[name],**options)["sources"][name]

    def test_outage_is_persistent_shared_and_scoped(self):
        with patch("kb_search.call_lark",side_effect=kb.SearchError("feishu_network")) as cli:
            a = self.search()
            self.assertEqual((a["mode"],a["snapshot_seq"],a["hits"][0]["url"]), ("backup",1,URL))
            standby._last = None
            self.assertTrue(scopes.inspect_topic(self.alias,"PlumBlossom",3)["hits"])
            self.assertFalse(self.search(name="alpine")["hits"])
            self.assertFalse(self.search(name="botany",version="absent")["hits"])
            self.assertEqual(cli.call_count,1)
            self.assertEqual(route.route(self.src)["sync_status"],"deferred")
            self.assertNotIn(b"PlumBlossom", self.path.with_suffix(".standby.bin").read_bytes())
            self.assertNotIn(b"PlumBlossom", route.location(self.src)[0].read_bytes())

    def test_rsi_first_and_no_private_term_sent(self):
        with patch("kb_search.call_lark",side_effect=kb.SearchError("feishu_network")) as cli:
            r = scopes.inspect_topic(self.alias, "PlumBlossom", 2)
            self.assertEqual(r["mode"],"backup")
            self.assertNotIn("PlumBlossom",repr(cli.call_args))
            self.assertTrue(self.search()["hits"])
            cli.assert_called_once()
        event = review.observe(dict(query="PlumBlossom", sources={"botany":r}),self.sources)
        self.assertFalse(event["complete"])
        self.assertEqual(event["refs"][0]["snapshot"],self.vault.head()["tip"])
        self.assertEqual(review.classify([event])[1]["incomplete"],1)
        event["refs"] = []
        event["candidates"] = 0
        self.assertFalse(review.classify([event])[0])

    def test_misses_on_different_versions_remain_distinct(self):
        task="direct-"+"c"*20
        with patch.dict(os.environ, KB_REVIEW_OFFLINE="1"):
            for n in (1,2):
                if n==2:
                    self.remote.add(2,"NewName")
                    store.mirror(self.vault,self.remote)
                info=self.search("AbsentPlant")
                event=review.observe(dict(query="AbsentPlant",sources={"notes":info}),self.sources)
                self.assertEqual(event["backups"]["notes"]["snapshot_seq"],n)
                self.assertFalse(event["refs"])
                self.assertEqual(review.stage(self.root,task,[event]),1)
                self.assertEqual(review.stage(self.root,task,[event]),0)

    def test_no_hint_catalog_needed_during_outage(self):
        self.path.unlink()
        with patch("kb_search.call_lark",side_effect=kb.SearchError("feishu_timeout")):
            self.assertTrue(self.search(name="botany")["hits"])
            self.assertTrue(scopes.inspect_topic(self.alias,"PlumBlossom",2)["hits"])
            self.assertFalse(self.path.exists())

    def test_cloud_miss_is_not_an_outage(self):
        with patch("kb_search.call_lark",return_value={"results":[]}),patch("kb_backup_index.index") as cache:
            answer = self.search()
            self.assertEqual((answer["mode"],answer["hits"]),("cloud",[]))
            cache.assert_not_called()

    def test_authorization_error_not_retried_from_cache(self):
        for msg in ("feishu_validation","invalid_feishu_response","feishu_api_error","feishu_authorization",
                    "feishu_network"):
            with patch("kb_search.call_lark",side_effect=kb.SearchError(msg)):
                self.assertEqual(self.search()["error"],msg)

    def test_cli_transport_classification(self):
        import subprocess
        for detail,expected in ((dict(type="network",subtype="transport"),"feishu_network"),
                                (dict(type="api",http_status=503),"feishu_server"),
                                (dict(type="network",http_status=403),"feishu_authorization"),
                                (dict(type="api",message="network timeout"),"feishu_api_error")):
            reply = subprocess.CompletedProcess([],4,stderr=json.dumps({"error":detail}))
            with patch("subprocess.run",return_value=reply),self.assertRaisesRegex(kb.SearchError,expected):
                kb.call_lark(self.src,"drive","+search")

    def test_ambiguous_read_retries_once_without_replaying_a_write(self):
        err=kb.SearchError("feishu_api_error")
        with patch("kb_search.time.sleep"),patch("kb_search._call_once",side_effect=[err,{"results":[]}]) as api:
            self.assertEqual(self.search()["mode"],"cloud")
            self.assertEqual(api.call_count,2)
        with patch("kb_search.time.sleep"),patch("kb_search._call_once",side_effect=err) as api:
            self.assertEqual(self.search()["error"],"feishu_api_error")
            self.assertEqual(api.call_count,2)
            with self.assertRaises(kb.SearchError):kb.call_lark(self.src,"docs","+update")
            self.assertEqual(api.call_count,3)
        with patch("kb_search._call_once",side_effect=kb.SearchError("feishu_auth")) as api:
            self.assertEqual(self.search()["error"],"feishu_auth")
            api.assert_called_once()

    def test_body_transport_failure_does_not_mix_snapshots(self):
        item=dict(entity_type="WIKI",result_meta=dict(doc_types="DOCX",url=URL+"?visible_space_id=99"))
        with patch("kb_search.call_lark",side_effect=[dict(results=[item]),kb.SearchError("feishu_network")]):
            r = self.search()
            self.assertEqual((r["mode"],r["hits"][0]["via"]),("backup","offline_snapshot"))

    def test_missing_key_and_wrong_scope_fail_closed(self):
        with patch.dict(os.environ,KB_REVIEW_OFFLINE="1"),patch("kb_search.call_lark") as cli:
            self.assertTrue(self.search()["hits"])
            with patch.dict(self.src["roots"],botany=HOST+"elsewhere"):
                self.assertEqual(self.search()["error"],"backup_unavailable")
            with patch.dict(self.src["vault"],keyfile=str(self.root/"missing")):
                self.assertEqual(self.search()["error"],"backup_unavailable")
            cli.assert_not_called()
            self.assertEqual(route.state(self.src)[0],"cloud")

    def test_rebuild_corruption_and_pinned_version(self):
        with patch.dict(os.environ, KB_REVIEW_OFFLINE="1"):
            self.assertEqual(self.search()["cache"]["indexed"],1)
            self.path.with_suffix(".standby.bin").write_bytes(b"x"*64)
            standby._last = None
            self.assertEqual(self.search()["cache"]["indexed"],1)
            self.remote.add(2,"SweetPlum")
            store.mirror(self.vault,self.remote)
            self.assertFalse(self.search()["hits"])
            self.assertEqual(self.search("SweetPlum")["hits"][0]["revision"],"2")
            store.select(self.vault,"1")
            self.assertTrue(self.search()["hits"])
            self.assertEqual(self.vault.head()["seq"],2)

    def test_incremental_sync_authenticates_unchanged_store(self):
        name = next(iter(self.vault.choose()["objects"]))
        path = self.vault.root/self.vault.name(name)
        b = path.read_bytes()
        path.write_bytes(b[:-1]+bytes([b[-1]^1]))
        with self.assertRaises(standby.InvalidTag):
            store.mirror(self.vault,self.remote,incremental=True)

    def test_recovery_and_deferred_sync(self):
        with patch("kb_search.call_lark",side_effect=kb.SearchError("feishu_timeout")):
            self.assertEqual(self.search()["mode"],"backup")
        with patch("kb_failover.time.time",return_value=10**11),patch("kb_search.call_lark",return_value={"results":[]}), \
             patch("kb_vault.update",return_value=dict(status="pending",retry=True)) as pull, \
             patch("kb_snapshot.flush") as publish:
            r = self.search()
            self.assertEqual((r["transition"],r["sync"]["sync_status"]),("backup_to_cloud","pending"))
            self.assertTrue(pull.call_args.kwargs["force"])
            publish.assert_not_called()
            self.assertEqual(route.state(self.src)[0],"pending")
            pull.return_value=dict(status="current",new_objects=0)
            publish.return_value=dict(pending=0)
            result = route.route(self.src)
            self.assertEqual(result["sync_status"],"current")
            self.assertEqual(route.state(self.src)[0],"cloud")

    def test_pending_index_misses_are_incomplete_until_retry(self):
        with patch("kb_search.call_lark",side_effect=kb.SearchError("feishu_network")):
            self.search()
        with patch("kb_failover.time.time",return_value=10**11), \
             patch("kb_search.call_lark",return_value=dict(results=[])), \
             patch("kb_delta.recent",return_value=dict(failed=1,pending=1)), \
             patch("kb_vault.update",return_value=dict(status="current")):
            for _ in range(2):
                info=scopes.inspect_topic(self.alias,"NewSpecies",3)
                self.assertEqual(info["status"],"partial")
                self.assertIn("sync_pending",info["warnings"])
                event=review.observe(dict(query="NewSpecies",sources={"botany":info}),self.sources)
                self.assertFalse(review.classify([event])[0])

    def test_interface_return_ends_backoff(self):
        with patch("kb_failover.isolated",return_value=True),patch("kb_search.call_lark",side_effect=kb.SearchError("feishu_network")):
            self.assertEqual(self.search()["mode"],"backup")
        with patch("kb_failover.isolated",return_value=False),patch("kb_search.call_lark",return_value=dict(results=[])), \
             patch("kb_vault.update",return_value=dict(status="current")):
            self.assertEqual(self.search()["transition"],"backup_to_cloud")

    def test_aliases_share_route_but_sources_do_not(self):
        a = route.location(self.src)
        self.assertEqual(a,route.location(self.alias))
        other = dict(self.src,spaces=[dict(id="44",name="Other")])
        self.assertNotEqual(a,route.location(other))

    def test_disabled_source_unchanged(self):
        self.src["failover"]["enabled"] = False
        with patch("kb_search.call_lark",side_effect=kb.SearchError("feishu_network")):
            self.assertEqual(self.search()["error"],"feishu_network")
            self.assertFalse(route.location(self.src)[0].exists())

    def test_pagination_resumes_after_bounded_sweep(self):
        def page(n):
            item=dict(entity_type="WIKI",result_meta=dict(doc_types="DOCX",update_time=200-n,
                      url=HOST+"p"+str(n)+"?visible_space_id=99"))
            return dict(results=[item],has_more=n<4,page_token=str(n))
        with patch("kb_search.call_lark",side_effect=[page(1),page(2),page(3),page(4)]) as cli:
            first=delta.recent(self.src,limit=0,catch_up=True)
            self.assertTrue(first["window_limited"])
            last=delta.recent(self.src,limit=0,catch_up=True)
            self.assertFalse(last["window_limited"])
            self.assertEqual(last["pending"],4)
            self.assertEqual(cli.call_args.args[-2:],("--page-token","3"))


if __name__ == "__main__":
    unittest.main()
