"""P6.4 tamper checks on real, temporary copies of the first pilot."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"tools/skeletal-hero"))
from tang_check import check, require_trial, read, sha, ROOT
from game.skeletal_hero import SkeletalHeroRegistry

NAME = "tangseng/jump1"


class ReferencePosition(unittest.TestCase):
    def test_hit4_fractional_feet(self):
        from tang_check import reference_position
        # hit4 registration y=136.95 must round to 137 even with a cropped image.
        self.assertEqual(reference_position((-12.45,53.05),(32,80)),(100,57))
        self.assertEqual(reference_position((-8,46),(32,80)),(96,64))


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.job = ROOT.parent/"spine-animation-stash/jobs/hero-ts-hood-01/fixture"
        cls.base = cls.job/"trial"
        if not (cls.base/"checked.json").exists():
            raise unittest.SkipTest("requires P7.B1 jump1 control fixture")

        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.current = Path(tmp.name) / "control"
        check(cls.job / "build", cls.current, ["jump1"])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.src = self.tmp/"build"
        self.file = self.src/"hero_actions.json"
        self.checked = self.tmp/"checked"
        self.checked.mkdir()
        shutil.copytree(self.job/"build",self.src,ignore=shutil.ignore_patterns(
            "render","tmp","logs","flashlib","*.swf"))
        for n in ("checked.json","rows-jump1.json"):
            shutil.copy(self.current/n,self.checked/n)
        # Make sure the control passes before attributing rejection to tampering.
        require_trial(self.file,self.checked)

    def test_bad_key_or_duplicate(self):
        rows = self.checked/"rows-jump1.json"
        proof = self.checked/"checked.json"
        old = read(rows)
        for bad in (old[:-1],old+[old[0]],[dict(old[0],errors=["layers"])]+old[1:]):
            rows.write_text(json.dumps(bad))
            proof.write_text(json.dumps(dict(read(proof),rows={"jump1":sha(rows)})))
            with self.assertRaises(ValueError):
                require_trial(self.file,self.checked)

    def test_stale_export_and_instance(self):
        data = read(self.file)
        data["actions"][NAME]["frames_data"][0]["entries"][0]["path"]="999"
        self.file.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError,"stale pilot"):
            require_trial(self.file,self.checked)
        with self.assertRaises((KeyError,ValueError)):
            check(self.src,self.tmp/"tampered",["jump1"])

    def test_nonempty_forged_empty(self):
        data = read(self.file)
        art = data["actions"][NAME]["frames_data"][0]["entries"][0]["art"]
        data["attachments"][art].update(png=None,size=[0,0])
        self.file.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError,art):
            check(self.src,self.tmp/"tampered",["jump1"])

    def test_missing_manifest_isolated(self):
        root = self.tmp/"bundle"
        shutil.copytree(self.base/"bundle",root,ignore=shutil.ignore_patterns("tangseng"))
        registry = SkeletalHeroRegistry(root/"heroes.json")
        self.assertTrue(registry.errors)
        self.assertEqual(len(registry.entries),17)
        self.assertNotIn(NAME,registry.entries)
