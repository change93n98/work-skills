"""Cross-domain retrieval checks. Synthetic XML, no accounts or network."""
from contextlib import closing
import sqlite3
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import kb_catalog as cat
import kb_delta
import kb_offline
import kb_scopes
import kb_search as kb
import kb_sections as sections
from test_catalog import doc, entry, body, HOST
from test_vault import Simulated
import kb_vault
import kb_snapshot
import kb_backup_index


def chapter(path, sentence="Watering weekly", tag="h1"):
    return f"<{tag}>Watering</{tag}><p>{path}</p><p>{sentence}</p>"


def guide(k, parts, title="Flowers"):
    return dict(doc(k,"Watering"),xml=f"<title>{title}</title>"+parts)


class ChapterTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.catalog=self.root/"catalog.db"
        self.src=dict(type="feishu",spaces=[{"id":"123","name":"Reference"}],catalog=str(self.catalog))

    def test_late_diverse_candidate_and_no_invented_pages(self):
        docs=[guide(x,chapter("Ocean › Lily")) for x in "abcd"]
        docs.append(guide("e",chapter("Hills › Fern")+chapter("Plains › Mint")))
        cat.build(docs,self.catalog)
        pages=[dict(results=[entry(x) for x in "abcd"],has_more=True,page_token="p2"),
               dict(results=[entry("e")])]
        with patch("kb_search.call_lark",side_effect=pages):
            r=kb.feishu(self.src,"Watering",3,0)
            self.assertEqual(r["pages"],2)
            self.assertEqual(r["hits"][0]["url"],HOST+"e")
            self.assertEqual(r["disambiguation"]["distinct_parents"],3)
        with patch("kb_search.call_lark",return_value=dict(results=[entry(x) for x in "abcd"])):
            self.assertNotIn(HOST+"e",[h["url"] for h in kb.feishu(self.src,"Watering",3,0)["hits"]])

    def test_edition_beats_heading_level_and_exact_namesake(self):
        for title in ("Flowers","Watering"):
            cat.build([guide(x,chapter("West › Citrus",tag=("h3" if x=="e" else "h1")),title)
                       for x in "abcde"],self.catalog)
            kb_scopes.add_metadata(self.src,self.catalog,
                [dict(urls=[HOST+x],manual="Garden",version="v2" if x=="e" else "v1") for x in "abcde"])
            pages=[dict(results=[entry(x,title) for x in "abcd"],has_more=True,page_token="p2"),
                   dict(results=[entry("e",title)])]
            with patch("kb_search.call_lark",side_effect=pages) as network:
                r=kb.feishu(self.src,"Watering",3,0,"v2")
                self.assertNotIn("v2",repr(network.call_args_list))
                self.assertEqual(r["hits"][0]["url"],HOST+"e")

    def test_preference_belongs_to_one_matching_chapter(self):
        cat.build([guide("a",chapter("Coastal › Iris")+chapter("Alpine › Lily")),
                   guide("b",chapter("Alpine › Iris"))],self.catalog)
        with patch("kb_search.call_lark",return_value=dict(results=[entry("a"),entry("b")])) as network:
            result=kb.feishu(self.src,"Watering",3,0,"Alpine Iris")
            self.assertEqual(result["hits"][0]["url"],HOST+"b")
            self.assertNotIn("Alpine",repr(network.call_args_list))
        for raw in (b"Coastal",b"Iris",b"Watering weekly"):
            self.assertNotIn(raw,self.catalog.read_bytes())

    def test_same_page_paths_are_not_interchangeable(self):
        md="# Watering\n\nCoastal › Tulip\n\nWatering twice weekly\n\n# Watering\n\nAlpine › Iris\n\nWatering once monthly"
        for prefer in ("","Alpine Iris"):
            hit=dict(url=HOST+"a")
            with patch("kb_search.call_lark",return_value=body(md)):
                kb.verify_body(self.src,hit,"Watering",prefer)
            self.assertEqual(hit["section_count"],2)
            self.assertNotIn("twice",hit["excerpt"])
            if prefer:
                self.assertEqual(hit["section_path"],"Alpine › Iris")
                self.assertIn("monthly",hit["excerpt"])
            else:
                self.assertTrue(hit["section_ambiguous"])
                self.assertNotIn("section_path",hit)

    def test_rename_retire_and_version_drift(self):
        cat.build([guide("a",chapter("Cold › Paperwhite"))],self.catalog)
        kb_scopes.add_metadata(self.src,self.catalog,[dict(urls=[HOST+"a"],manual="Snow",version="v2")])
        s=dict(self.src,root_alias="winter",roots={"winter": HOST+"plants"})
        with closing(sqlite3.connect(self.catalog)) as db,db:
            db.execute("CREATE TABLE cloud_scope(url TEXT PRIMARY KEY,root TEXT,root_url TEXT,parent TEXT)")
            db.execute("INSERT INTO cloud_scope VALUES(?,?,?,?)",(HOST+"a","winter",HOST+"plants","plants"))
        delta=dict(guide("a",chapter("Warm › Rose")),revision=8,parent="plants")
        kb_delta.apply([delta],self.catalog,["123"],source=s)
        old=cat.lookup(self.catalog,["123"],"Watering","Paperwhite")
        new=cat.lookup(self.catalog,["123"],"Watering","Rose")
        self.assertEqual((old[HOST+"a"][6],new[HOST+"a"][6]),(0,1))
        with patch("kb_search.call_lark",return_value=dict(results=[entry("a")])):
            r=kb.feishu(s,"Watering",3,1,version="v2")
            self.assertEqual((r["hits"],r["status"]),([],"partial"))
            self.assertIn("stale_version_binding",r["warnings"])
        kb_delta.apply([dict(delta,revision=9,deleted=True)],self.catalog,["123"],source=s)
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM heading_stats").fetchone()[0],0)

    def test_both_offline_paths_and_bound_backfill(self):
        remote=Simulated()
        xml=chapter("Coastal › Tulip","Watering twice weekly")+chapter("Alpine › Iris","Watering once monthly")
        item=dict(guide("blooms",xml),root="botany",space_id="99",parent="plants",node="blooms",
                  obj="obj",kind="docx",title="Flowers",revision="1")
        kb_snapshot.commit(remote,[item],None,first=True)
        key=self.root/"test.key"
        kb_vault.generate_key(key)
        store=kb_vault.Vault(self.root/"vault",key,True)
        kb_vault.mirror(store,remote)
        s=dict(self.src,**remote.src,vault=dict(path=str(store.root),keyfile=str(key),enabled=True))
        s["spaces"]=[dict(id="99",name="Plants")]
        cat.build([item],self.catalog)
        with closing(sqlite3.connect(self.catalog)) as db,db:
            db.execute("DROP TABLE heading_stats")
        self.assertEqual(len(cat.lookup(self.catalog,["99"],"Watering")[item["url"]]),5)
        self.assertEqual(sections.backfill(s)["matched"],1)
        self.assertEqual(len(cat.lookup(self.catalog,["99"],"Watering")[item["url"]]),7)
        kb_delta.apply([dict(item,revision=2,xml=chapter("Forest › Ash"))],self.catalog,["99"])
        self.assertEqual(sections.backfill(s)["skipped"],1)
        self.assertEqual(cat.lookup(self.catalog,["99"],"Watering","Ash")[item["url"]][6],1)
        dest=self.root/"restored"
        with patch("kb_search.call_lark",side_effect=AssertionError("offline")):
            kb_vault.restore(store,dest)
            for search,src in ((kb_backup_index.search,s),(kb_offline.offline,dict(root=str(dest)))):
                r=search(src,"Watering",3,prefer="Alpine Iris")
                self.assertIn("monthly",r["hits"][0]["excerpt"])
                self.assertEqual(r["hits"][0]["section_path"],"Alpine › Iris")
                self.assertFalse(search(src,"Unseen example",3)["hits"])


if __name__=="__main__":
    unittest.main()
