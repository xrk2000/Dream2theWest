import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from game.hero_release import validate, sha

TOOLS = Path(__file__).resolve().parents[1]/"tools/skeletal-hero"
with patch.object(sys, "path", [str(TOOLS), *sys.path]):
    import approval as _approval
    import audit as _audit
approval, audit = _approval, _audit
# 摘除顶层名，避免向全局命名空间泄漏 tools 模块（对象经上方别名保持可用）。
del sys.modules["approval"]
del sys.modules["audit"]


class HeroGateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root/"skeletal/hero/hero_actions.json"
        self.art = self.file.parent/"attachments/test.png"
        self.art.parent.mkdir(parents=True)
        self.art.write_bytes(b"fixture")
        self.name = "wukong/hurt"
        self.actions = [self.name]
        self.manifest = self.root/"assets/manifest.json"
        self.manifest.parent.mkdir()
        self.manifest.write_text(json.dumps({"clips":{self.name:dict(
            frames=[],logical_frames=1,renderer="skeletal")}}))
        self.data = dict(actions={self.name:dict(frames=1,frames_data=[{}])},
                         attachments={"test":dict(png="test.png",sha256=sha(self.art))})
        self.write_export()

    def write_export(self):
        self.file.write_text(json.dumps(self.data))
        (self.root/"skeletal/release.json").write_text(json.dumps(dict(
            actions=self.actions,variant="slim",hero_export_sha256=sha(self.file))))

    def test_missing_table_and_single_action(self):
        self.assertEqual(validate(self.root,self.actions),self.file)
        self.file.unlink()
        with self.assertRaises(OSError):
            validate(self.root,self.actions)
        self.data["actions"].clear()
        self.write_export()  # valid SHA, still missing required clip
        with self.assertRaises(ValueError):
            validate(self.root,self.actions)

    def test_missing_page_and_changed_page(self):
        self.art.write_bytes(b"wrong")
        with self.assertRaises(ValueError):
            validate(self.root,self.actions)
        self.art.unlink()
        with self.assertRaises(OSError):
            validate(self.root,self.actions)

    def test_missing_duplicate_and_negative(self):
        rows = [dict(key=k,errors=[],over32=0) for k in approval.expected(self.actions)]
        approval.validate_rows(rows,self.actions)
        for bad in (rows[1:], rows[1:]+[rows[-1]], rows[:-1]+[dict(rows[-1],errors=["layers"])]):
            with self.assertRaises(ValueError):
                approval.validate_rows(bad,self.actions)

    def test_expired_or_rejected(self):
        report = self.root/"audit.json"
        for accepted in ([],self.actions):
            report.write_text(json.dumps(dict(schema=1,accepted=accepted,inputs={"export":"old"},
                                              reference=str(self.root))))
            with patch.object(approval,"fingerprints",return_value={"export":"new"}):
                with self.assertRaises(ValueError):
                    approval.require(report,self.actions)
        with self.assertRaises(ValueError):
            approval.require(None,self.actions)

    def test_wrong_cloth_order_and_transparent_surface(self):
        frame = audit.blank()
        frame.fill("red")
        order = ["body/1","cloth/cloth2/3"]
        for got in (order[::-1], ["body/1","cloth/cloth2/2"]):
            self.assertIn("layers",audit.compare([],frame,frame,order,got)["errors"])
        self.assertIn("empty",audit.compare([],frame,audit.blank(),order,order)["errors"])
