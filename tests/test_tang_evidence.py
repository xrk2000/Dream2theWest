"""P6.4 tamper checks on real, temporary copies of the first pilot."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"tools/skeletal-hero"))
from tang_check import check, require_trial, read, sha, ROOT, NAME
from game.skeletal_hero import SkeletalHeroRegistry


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.job = ROOT.parent/"spine-animation-stash/jobs/hero-tangseng"
        cls.base = cls.job/"trial04"
        if not (cls.base/"checked.json").exists():
            raise unittest.SkipTest("requires archived P6.4 jump1 pilot")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.src = self.tmp/"build"
        self.file = self.src/"hero_actions.json"
        self.checked = self.tmp/"checked"
        self.checked.mkdir()
        shutil.copytree(self.job/"build04",self.src,ignore=shutil.ignore_patterns(
            "render","tmp","logs","flashlib","*.swf"))
        for n in ("checked.json","rows.json"):
            shutil.copy(self.base/n,self.checked/n)

    def test_bad_key_or_duplicate(self):
        rows = self.checked/"rows.json"
        proof = self.checked/"checked.json"
        old = read(rows)
        for bad in (old[:-1],old+[old[0]],[dict(old[0],errors=["layers"])]+old[1:]):
            rows.write_text(json.dumps(bad))
            proof.write_text(json.dumps(dict(read(proof),rows=sha(rows))))
            with self.assertRaises(ValueError):
                require_trial(self.file,self.checked)

    def test_stale_export_and_instance(self):
        data = read(self.file)
        data["actions"][NAME]["frames_data"][0]["entries"][0]["path"]="999"
        self.file.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError,"stale pilot"):
            require_trial(self.file,self.checked)
        with self.assertRaises((KeyError,ValueError)):
            check(self.src,self.tmp/"tampered")

    def test_nonempty_forged_empty(self):
        data = read(self.file)
        art = data["actions"][NAME]["frames_data"][0]["entries"][0]["art"]
        data["attachments"][art].update(png=None,size=[0,0])
        self.file.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError,art):
            check(self.src,self.tmp/"tampered")

    def test_missing_manifest_isolated(self):
        root = self.tmp/"bundle"
        shutil.copytree(self.base/"bundle",root,ignore=shutil.ignore_patterns("tangseng"))
        registry = SkeletalHeroRegistry(root/"heroes.json")
        self.assertTrue(registry.errors)
        self.assertEqual(len(registry.entries),17)
        self.assertNotIn(NAME,registry.entries)

