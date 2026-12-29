"""Exercise activation in a temporary home. No user profiles or running clients are touched."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import workskills as ws


class RuntimeTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name).resolve()
        self.home=self.base/"home"
        self.home.mkdir()
        self.root=self.base/"repo"
        self.tree={"scripts/workskills.py":"# package","scripts/rsi_auto.py":"# adapter",
                   "scripts/rsi.py":"# cli","VERSION":"0.3.0",
                   "plugins/kit/plugin.json":json.dumps({"name":"kit"}),
                   "plugins/kit/skills/example/SKILL.md":"fixture"}
        for name, data in self.tree.items():
            path=self.root/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(data)
        self.doc=ws.describe(self.root,self.tree)
        self.codex=self.home/".codex/skills/example"
        self.agy=self.home/".gemini/config/plugins/kit"
        self.old=self.home/".gemini/config/plugins/migrated-settings/skills/example"
        self.rules=self.home/".codex/AGENTS.md"

    def deploy(self, apply=True, adopt=False):
        return ws.install(self.root,self.doc,self.home,["codex","agy"],True,[self.root],adopt,apply)

    def test_preview_replay_check_restore_and_user_files(self):
        self.assertTrue(self.deploy(False)['dry_run'])
        self.assertEqual(list(self.home.iterdir()),[])
        self.old.mkdir(parents=True)
        (self.old/"SKILL.md").write_text("existing")
        self.rules.parent.mkdir(parents=True,exist_ok=True)
        self.rules.write_text("personal text")
        self.codex.parent.mkdir(parents=True)
        ws.link(self.codex,self.root/"plugins/kit/skills/example")
        with self.assertRaises(ValueError):
            self.deploy()
        saved=self.deploy(adopt=True)
        self.assertTrue(self.rules.read_text(encoding="utf8").startswith("personal text"))
        self.assertEqual(saved["verified"]["links"],{"codex":1,"agy":1})
        self.assertEqual(self.deploy()["actions"],0)
        self.assertTrue((self.agy/"skills/example/SKILL.md").samefile(self.codex/"SKILL.md"))
        self.assertFalse(ws.rollback(self.home,saved["backup"],False)["restored"])
        ws.rollback(self.home,saved["backup"],True)
        self.assertTrue((self.codex/"SKILL.md").samefile(self.root/"plugins/kit/skills/example/SKILL.md"))
        self.assertEqual(self.rules.read_text(),"personal text")
        self.assertEqual((self.old/"SKILL.md").read_text(),"existing")
        self.assertFalse(ws.exists(self.agy))

    def test_interrupt_reverts_targets(self):
        with mock.patch.object(ws,"check",side_effect=ValueError("stop")):
            with self.assertRaises(ValueError):
                self.deploy()
        self.assertFalse(ws.exists(self.codex))
        self.assertFalse(ws.exists(self.agy))
        self.assertFalse(ws.exists(self.rules))
        self.assertFalse(ws.exists(self.home/".codex/rsi-auto"))

    def test_no_foreign_clobber(self):
        self.codex.mkdir(parents=True)
        with self.assertRaises(ValueError):
            self.deploy(adopt=True)

    def test_local_helper_survives_upgrade_and_drift_blocks_rollback(self):
        old=self.home/".codex/rsi-auto/scripts"
        old.mkdir(parents=True)
        for name in ("rsi_auto.py","knowledge.py","catalog_retry.py"):
            (old/name).write_text("# personal")
        saved=self.deploy(adopt=True)
        self.assertEqual((old/"catalog_retry.py").read_text(),"# personal")
        self.rules.write_text("new changes")
        with self.assertRaises(ValueError):
            ws.rollback(self.home,saved["backup"],True)
        self.assertEqual(self.rules.read_text(),"new changes")
        (old/"rsi_auto.py").write_text("unexpected")
        with self.assertRaises(ValueError):
            ws.check(self.home, ["codex"],True)

    def test_reject_bad_manifest_and_paths(self):
        release=self.base/"build"
        ws.materialize(self.root,release,self.doc)
        (release/"scripts"/"extra.py").write_text("# unexpected")
        with self.assertRaises(ValueError):
            ws.verify(release)
        for path in ("../foreign", "/outside", "scripts/../../bad", "C:/data"):
            with self.assertRaises(ValueError):
                ws.address(self.root,path)

    def test_git_index_controls_crlf_and_untracked_files(self):
        def git(*args):
            ws.subprocess.run(["git","-C",str(self.root),*args],check=True,capture_output=True)
        git("init","-q")
        (self.root/".gitattributes").write_bytes(b"* text=auto eol=lf\n")
        yaml=self.root/"plugins/kit/skills/example/ui.yaml"
        yaml.write_bytes(b"name: sample\r\n")
        git("add","--all")
        (self.root/"scripts/untracked.py").write_bytes(b"temporary")
        doc=ws.package(self.root)
        self.assertNotIn("scripts/untracked.py",doc["files"])
        dest=self.base/"staged"
        ws.materialize(self.root,dest,doc)
        self.assertEqual((dest/yaml.relative_to(self.root)).read_bytes(),b"name: sample\n")
        yaml.write_bytes(b"name: modified\n")
        with self.assertRaises(ValueError):
            ws.package(self.root)

    def test_upgrade_preserves_previous_binary(self):
        self.deploy()
        (self.root/"VERSION").write_text("0.3.1")
        self.doc=ws.describe(self.root,self.tree)
        newer=self.deploy()
        self.assertEqual(newer['verified']['version'],'0.3.1')
        ws.rollback(self.home,newer['backup'],True)
        self.assertEqual(ws.check(self.home,["codex","agy"],True)["version"],"0.3.0")

    def test_same_build_requires_reverse_order(self):
        first=ws.install(self.root,self.doc,self.home,["codex"],True,[],False,True)
        second=self.deploy()
        with self.assertRaises(ValueError):
            ws.rollback(self.home,first["backup"],True)
        self.assertEqual(ws.check(self.home,["codex","agy"],True)["links"]["agy"],1)
        ws.rollback(self.home,second["backup"],True)
        ws.rollback(self.home,first["backup"],True)
        self.assertFalse(ws.exists(self.agy))
        self.assertFalse(ws.exists(self.codex))

    def test_resume_interrupted_rollback(self):
        self.rules.parent.mkdir(parents=True)
        self.rules.write_text("original")
        done=self.deploy()
        folder=ws.archive_dir(self.home)/done["backup"]
        original=Path.rename
        def stop(path,dst):
            if dst==self.rules:
                raise OSError("forced interruption")
            return original(path,dst)
        with mock.patch.object(Path,"rename",stop), self.assertRaises(OSError):
            ws.rollback(self.home,done["backup"],True)
        self.assertTrue((folder/"replaced/.codex/AGENTS.md").is_file())
        with self.assertRaises(ValueError):
            self.deploy()
        ws.rollback(self.home,done["backup"],True)
        self.assertEqual(self.rules.read_text(),"original")


if __name__=="__main__":
    unittest.main()
