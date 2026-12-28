"""Offline behavior tests; all remote responses are synthetic."""
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
import tempfile
import unittest
from unittest.mock import patch

import kb_search as kb


def record(token="abc", space="123", title="A <h>Topic</h>", kind="DOCX"):
    return {"entity_type": "WIKI", "title_highlighted": title,
            "summary_highlighted": "<hb>match</hb> &amp; more",
            "result_meta": {"doc_types": kind,
                            "url": f"https://example.feishu.cn/wiki/{token}?visible_space_id={space}"}}


CLOUD = {"type": "feishu", "spaces": [{"id": "123", "name": "docs"}]}


class LocalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = {"type": "local", "root": str(self.root)}

    def write(self, path, text):
        dest = self.root / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8-sig")
        return dest

    def run_query(self, q, version=None):
        return kb.local(self.config, q, 3, version)

    def test_title_version_source_and_pdf_page(self):
        self.write("manual.md", '---\ntitle: "Example"\nversion: "v3"\nsource: "https://docs.example"\n---\n'
                   '## PDF 第 3 页\n原理 ........... 9\n## PDF 第 9 页\n这里是原理的详细内容和用途。\n')
        self.write("INDEX.md", "# 原理索引\n原理\n")
        first = self.run_query("原理")["hits"][0]
        self.assertEqual((first["title"], first["line"], first["pdf_page"]), ("Example", 9, 9))
        self.assertEqual(first["url"], "https://docs.example")
        self.assertEqual(self.run_query("原理", "v3")["matched"], 1)
        self.assertFalse(self.run_query("原理", "v4")["hits"])

    def test_hidden_exclusions_and_explicit_exception(self):
        for path in ("a.md", "d/.special.md", ".private.md", ".cache/x.md", "tools/x.md", "old/x.txt"):
            self.write(path, "sample")
        self.config.update(exclude=["old"], include_hidden_files=["d/.special.md"])
        self.assertEqual(self.run_query("sample")["matched"], 2)

    def test_invalid_encoding_reported_and_no_metadata_only_hits(self):
        self.write("m.md", "---\nsource: https://example/nameonly\n---\nTest\n")
        (self.root / "x.md").write_bytes(b"\xff")
        result = self.run_query("nameonly")
        self.assertEqual((result["status"], result["matched"], result["skipped"]), ("partial", 0, 1))

    def test_multiword_location_and_literal_match(self):
        self.write("m.txt", "a+b\nnext\nExample\n")
        self.write("s.markdown", "a+b")
        result = self.run_query("EXAMPLE a+b")
        self.assertEqual(result["matched"], 1)
        self.assertEqual(result["hits"][0]["match"], "document")

    @patch("kb_search.call_lark")
    def test_local_scope_never_calls_remote(self, cli):
        self.write("one.md", "x")
        sources = {"a": self.config, "b": CLOUD}
        self.assertEqual(set(kb.search(sources, "x", ["local"])["sources"]), {"a"})
        with self.assertRaises(kb.SearchError):
            kb.search(sources, "x", ["bad"])
        cli.assert_not_called()

    @patch("kb_search.call_lark", side_effect=kb.SearchError("feishu_timeout"))
    def test_partial_outage_preserves_local(self, cli):
        self.write("one.md", "x")
        src = {"a": self.config, "b": CLOUD, "c": {"type": "local", "root": "relative"}}
        out = kb.search(src, "x", ["all"])["sources"]
        self.assertEqual(out["a"]["matched"], 1)
        self.assertEqual(out["b"]["error"], "feishu_timeout")
        self.assertEqual(out["c"]["status"], "error")


class WikiTests(unittest.TestCase):
    @patch("kb_search.subprocess.run")
    def test_wsl_does_not_open_console(self, run):
        run.return_value = CompletedProcess([], 0, b'{"ok":true,"data":{"items":[]}}', b"")
        source = dict(CLOUD, wsl="TestDistro", cli="/usr/bin/lark-cli")
        with patch.object(kb.subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True):
            result = kb.call_lark(source, "wiki", "nodes", "list", timeout=65)
            self.assertEqual(result, {"items": []})
            self.assertEqual(run.call_args.args[0][:4], ["wsl.exe", "-d", "TestDistro", "--exec"])
            self.assertEqual(run.call_args.kwargs["creationflags"], 0x08000000)
            self.assertEqual(run.call_args.kwargs["timeout"], 65)
            self.assertTrue(run.call_args.kwargs["capture_output"])
            kb.call_lark(CLOUD, "wiki", "nodes", "list")
            self.assertEqual(run.call_args.kwargs.get("creationflags", 0), 0)

    @patch("kb_search.call_lark")
    def test_wiki_scope_dedup_and_pagination(self, cli):
        cli.side_effect = [{"results": [record(), record(), record("wrong", "999")],
                            "has_more": True, "page_token": "next"},
                           {"results": [record("other")], "has_more": False}]
        out = kb.feishu(CLOUD, "Topic", 3, 0)
        self.assertEqual((out["status"], len(out["hits"]), out["excluded"]), ("partial", 2, 1))
        self.assertEqual(out["hits"][0]["title"], "A Topic")
        self.assertEqual(out["hits"][0]["excerpt"], "match & more")
        self.assertIn("--space-ids", cli.call_args.args)
        self.assertEqual(cli.call_args.args[-2:], ("--page-token", "next"))

    @patch("kb_search.call_lark")
    def test_confirm_keyword_distinguishes_title_and_body(self, cli):
        fragment = '<fragment keyword="Topic"><title id="foo">Topic</title>\n{}\n</fragment>'
        cli.side_effect = [{"results": [record(), record("b"), record("c", kind="SHEET")]},
                           {"document": {"content": fragment.format("unrelated")}},
                           {"document": {"content": fragment.format("Details on topic"), "revision_id": 5}}]
        hits = kb.feishu(CLOUD, "Topic", 3, 3)["hits"]
        self.assertEqual([h["match"] for h in hits], ["title", "body", "preview"])
        self.assertEqual(hits[0]["excerpt"], "Topic")
        self.assertEqual(hits[1]["revision"], "5")
        self.assertEqual(hits[1]["excerpt"], "Details on topic")
        self.assertEqual(cli.call_count, 3)

    @patch("kb_search.call_lark")
    def test_table_slice_drops_internal_metadata(self, cli):
        content = '<fragment keyword="Topic"><excerpt top-block-id="not-a-cell">\n| A | Topic |\n</excerpt></fragment>'
        cli.return_value = {"document": {"content": content, "revision_id": 8}}
        h = {"url": "test", "match": "preview"}
        kb.verify_body(CLOUD, h, "Topic")
        self.assertEqual((h["excerpt"], h["match"], h["revision"]), ("| A | Topic |", "body", "8"))

    @patch("kb_search.call_lark")
    def test_query_echo_and_attributes_are_not_evidence(self, cli):
        cli.return_value = {"document": {"content": '<fragment keyword="Topic"><title id="Topic">Book</title>'
                                        '<excerpt top-block-id="Topic">Other</excerpt></fragment>'}}
        h = {"url": "test", "match": "preview"}
        kb.verify_body(CLOUD, h, "Topic")
        self.assertEqual(h["match"], "preview")
        self.assertEqual(h["verification"], "no_literal_match_in_fragment")

    @patch("kb_search.call_lark")
    def test_no_scope_or_long_query_never_sent(self, cli):
        for cfg, q in (({}, "hello"), (CLOUD, "测"*31)):
            with self.assertRaises(kb.SearchError):
                kb.feishu(cfg, q, 3, 1)
        cli.assert_not_called()

    @patch("kb_search.call_lark")
    def test_incomplete_page_and_fetch_failures(self, cli):
        cli.side_effect = [{"results": [record()], "has_more": True}, kb.SearchError("feishu_timeout")]
        result = kb.feishu(CLOUD, "hello", 2, 1)
        self.assertEqual(result["warnings"], ["incomplete_page", "feishu_timeout"])
        self.assertEqual(result["hits"][0]["match"], "preview")

    @patch("kb_search.subprocess.run")
    def test_no_shell_user_mode_error_redaction(self, run):
        run.return_value = CompletedProcess([], 1, b"", b'{"error":{"type":"authorization","message":"private"}}')
        with self.assertRaisesRegex(kb.SearchError, "^feishu_authorization$"):
            kb.feishu(CLOUD, "space & test", 2, 0)
        args = run.call_args.args[0]
        self.assertEqual(args[args.index("--as")+1], "user")
        self.assertIn("space & test", args)
        self.assertFalse(run.call_args.kwargs.get("shell"))
        run.side_effect = TimeoutExpired("private", 1)
        with self.assertRaisesRegex(kb.SearchError, "^feishu_timeout$"):
            kb.feishu(CLOUD, "Topic", 2, 0)

    @patch("kb_search.subprocess.run")
    def test_reject_unexpected_identity(self, run):
        run.return_value = CompletedProcess([], 0, b'{"ok":true,"identity":"bot","data":{}}', b"")
        with self.assertRaisesRegex(kb.SearchError, "invalid_feishu_response"):
            kb.feishu(CLOUD, "Topic", 2, 0)


if __name__ == "__main__":
    unittest.main()
