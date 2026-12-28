"""No network traffic; these miniature corpora are independent of personal datasets."""
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import kb_catalog
import kb_search as kb

HOST = "https://example.feishu.cn/wiki/"


def doc(token, heading, body="", space="123", parent=None, context=""):
    return dict(url=HOST+token, space_id=space, revision=7, parent=parent or token, context=context,
                xml=f"<title>Guide {token}</title><h1>{heading}</h1><p>{body}</p>")


def entry(token, title="Guide", space="123"):
    return dict(entity_type="WIKI", title_highlighted=title, summary_highlighted="fragment",
                result_meta=dict(url=HOST+token+"?visible_space_id="+space, doc_types="DOCX"))


def node(token="a", space="123"):
    return dict(node_token=token, space_id=space, title="Current guide", node_type="origin", obj_type="docx")


def body(text, rev=7):
    return dict(document=dict(content=text, revision_id=rev))


class CatalogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/"catalog.sqlite"
        self.src = {"type": "feishu", "spaces": [{"id": "123", "name": "A"}], "catalog": str(self.path)}

    def index(self, *records):
        kb_catalog.build(records, self.path)

    def test_atomic_rebuild_and_no_plain_document(self):
        self.index(doc("a", "Transport", "PrivateParagraphNotToPersist"))
        self.assertNotIn(b"PrivateParagraphNotToPersist", self.path.read_bytes())
        with self.assertRaises(sqlite3.Error):
            self.index(doc("x", "one"), doc("x", "two"))
        self.assertIn(HOST+"a", kb_catalog.lookup(self.path, {"123"}, "Transport"))
        self.index(doc("b", "Other"))
        self.assertFalse(kb_catalog.lookup(self.path, {"123"}, "Transport"))

    def test_xml_attributes_and_wrong_space_are_not_matches(self):
        self.index(doc("a", "Receipt", '<a href="https://private.org/ClientRenderShader">link</a>'),
                   doc("b", "Cache", "ClientRenderShader", space="234"))
        self.assertFalse(kb_catalog.lookup(self.path, {"123"}, "RenderShader"))
        self.assertIn(HOST+"b", kb_catalog.lookup(self.path, {"234"}, "RenderShader"))

    def test_refuse_unrelated_files_and_urls(self):
        self.path.write_text("other", encoding="utf-8")
        with self.assertRaises(sqlite3.Error):
            self.index(doc("a", "Title"))
        self.assertEqual(self.path.read_text(), "other")
        for url in ("file:///test", "https://x.feishu.cn@other.org/wiki/123", HOST+"../path", HOST+"x?x=1"):
            self.assertFalse(kb_catalog.valid_url(url))

    @patch("kb_search.call_lark")
    def test_second_page_numbered_heading_beats_substring(self, cli):
        self.index(doc("g", "2.3.4 Canal design"))
        cli.side_effect = [dict(results=[entry("a", "Canal design patterns"), entry("b")],
                                has_more=True, page_token="two"), dict(results=[entry("g")])]
        result=kb.feishu(self.src, "Canal design", 2, 0)
        self.assertEqual(result["hits"][0]["url"], HOST+"g")
        self.assertEqual(result["pages"], 2)
        self.assertEqual(cli.call_count, 2)

    @patch("kb_search.call_lark")
    def test_family_diversity_without_forcing_preference(self, cli):
        self.index(doc("a", "Heating", parent="one"), doc("b", "Heating", parent="one"),
                   doc("c", "Heating", parent="two", context="winter"))
        cli.return_value = dict(results=[entry("a"),entry("b"),entry("c")])
        ranked = kb.feishu(self.src, "Heating", 3, 0)
        self.assertEqual([h["url"] for h in ranked["hits"]], [HOST+"a",HOST+"c",HOST+"b"])
        hinted = kb.feishu(self.src, "Heating", 3, 0, "winter")
        self.assertEqual(hinted["hits"][0]["url"], HOST+"c")
        self.assertNotIn("winter",str(cli.call_args_list))

    @patch("kb_search.call_lark")
    def test_live_symbol_recovery_only(self, cli):
        self.index(doc("a", "Software", "newRenderShader()"))
        cli.side_effect = [dict(results=[]),node(),body("Current RenderShader evidence")]
        result = kb.feishu(self.src, "RenderShader", 3, 1)
        self.assertEqual(result["hits"][0]["via"], "verified_lookup")
        self.assertEqual(result["hits"][0]["excerpt"], "Current RenderShader evidence")
        self.assertEqual([c.args[1] for c in cli.call_args_list], ["drive","wiki","docs"])

    @patch("kb_search.call_lark")
    def test_nonliteral_or_new_revision_does_not_resurrect(self, cli):
        self.index(doc("a", "Whale"))
        for evidence in (body("missing"), body("Whale",rev=8)):
            cli.side_effect = [dict(results=[]),node(),evidence]
            result=kb.feishu(self.src, "Whale", 3, 1)
            self.assertEqual(result["hits"], [])
            self.assertEqual(result["status"], "partial")

    @patch("kb_search.call_lark")
    def test_no_recovery_for_moved_node(self, cli):
        self.index(doc("a", "Orbits"))
        cli.side_effect=[dict(results=[]),node(space="234")]
        result=kb.feishu(self.src, "Orbits", 3, 1)
        self.assertEqual(result["hits"], [])
        self.assertEqual(cli.call_count, 2)

    @patch("kb_search.call_lark")
    def test_preview_only_and_ambiguous_misses(self, cli):
        self.index(doc("a","Pond"), doc("b","Pond"))
        cli.return_value = dict(results=[])
        self.assertFalse(kb.feishu(self.src, "Pond", 2, 1)["hits"])
        self.index(doc("a", "Pond"))
        self.assertFalse(kb.feishu(self.src, "Pond", 2, 0)["hits"])
        self.assertEqual(cli.call_count, 2)

    @patch("kb_search.call_lark")
    def test_never_bypass_permission_or_unusable_index(self, cli):
        self.index(doc("a","Bird"))
        cli.side_effect = kb.SearchError("feishu_authorization")
        with self.assertRaises(kb.SearchError):
            kb.feishu(self.src, "Bird", 3, 1)
        self.assertEqual(cli.call_count,1)
        cli.side_effect = None
        cli.return_value = dict(results=[entry("native")])
        self.path.write_text("damaged")
        result=kb.feishu(self.src, "Bird", 3, 0)
        self.assertEqual(result["warnings"],["catalog_unavailable"])
        self.assertEqual(result["hits"][0]["url"], HOST+"native")

    @patch("kb_search.call_lark")
    def test_cap_at_three_pages_with_unseen_heading(self, cli):
        self.index(doc("a", "Primary"))
        cli.side_effect=[dict(results=[entry(str(n))],has_more=True,page_token=str(n)) for n in range(3)]
        result=kb.feishu(self.src,"Primary",1,0)
        self.assertEqual(cli.call_count,3)
        self.assertTrue(result["more"])

    @patch("kb_search.call_lark")
    def test_confirmed_lookup_never_fetched_twice(self, cli):
        self.index(doc("a", "Gears"))
        cli.side_effect = [dict(results=[]), node(), body("Gears")]
        result = kb.feishu(self.src, "Gears", 3, 3)
        self.assertEqual(result["hits"][0]["revision"], "7")
        self.assertEqual(cli.call_count, 3)

    @patch("kb_search.call_lark")
    def test_removed_keyword_invalidates_stale_hint(self, cli):
        self.index(doc("b","Pines"))
        cli.side_effect = [dict(results=[entry("a", "Pines today"), entry("b")]), body("Other",8)]
        result = kb.feishu(self.src,"Pines",2,1)
        self.assertEqual(result["hits"][0]["url"], HOST+"a")
        self.assertEqual(result["hits"][1]["excerpt"], "")
        self.assertNotIn("via", result["hits"][1])
        self.assertIn("catalog_revision_changed", result["warnings"])

    @patch("kb_search.call_lark")
    def test_neighbor_cells_do_not_make_an_identifier(self, cli):
        for markup in ("<tr><td>Open</td><td>Session</td></tr>", "<p>Open</p><p>Session</p>"):
            cli.return_value = body(markup)
            hit = {"url": HOST+"a", "match":"preview"}
            kb.verify_body(self.src, hit, "OpenSession")
            self.assertEqual(hit["match"], "preview")

    @patch("kb_search.call_lark")
    def test_stale_hint_cannot_outrank_native(self, cli):
        self.index(doc("b","Waves"))
        cli.side_effect=[dict(results=[entry("a","Forecast waves"),entry("b")]),body("waves",8)]
        result=kb.feishu(self.src, "Waves", 2, 1)
        self.assertEqual(result["hits"][0]["url"],HOST+"a")
        self.assertIn("catalog_revision_changed", result["warnings"])

if __name__=="__main__":
    unittest.main()
