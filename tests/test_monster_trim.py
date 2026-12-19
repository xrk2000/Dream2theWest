"""P8.4 门测试：怪物裁图口径与精简包缺件拒绝。"""
import json
import tempfile
import unittest
from pathlib import Path

from game.hero_release import validate_monster
from tools.monster_bundle import compute_monster_trim


class MonsterTrim(unittest.TestCase):
    def setUp(self):
        self.inv = {"actions": {
            "monster/1/wait": dict(png={"a.png": "h1", "b.png": "h2"}),
            "monster/1/hit1": dict(png={"c.png": "h3"}),
            "monster/2/dead": dict(png={"d.png": "h4", "e.png": "h5"}),
        }}

    def test_trim_only_enabled_exclusive(self):
        trim, retained, report = compute_monster_trim(
            self.inv, {"monster/1/wait", "monster/1/hit1"})
        self.assertEqual(trim, {"a.png", "b.png", "c.png"})
        self.assertEqual(retained, {"d.png": "h4", "e.png": "h5"})
        self.assertEqual(report["withdrawn"], [])

    def test_withdraw_restores_png(self):
        trim, retained, report = compute_monster_trim(
            self.inv, {"monster/1/wait", "monster/1/hit1"},
            withdrawn=("monster/1/wait",))
        self.assertEqual(trim, {"c.png"})
        self.assertIn("a.png", retained)
        self.assertEqual(report["withdrawn"], ["monster/1/wait"])

    def test_shared_frame_blocks(self):
        inv = {"actions": {
            "monster/1/wait": dict(png={"a.png": "h1", "b.png": "h2"}),
            "monster/2/dead": dict(png={"b.png": "h2", "d.png": "h4"}),
        }}
        with self.assertRaisesRegex(ValueError, "shared frames"):
            # monster/2/dead 未启用，其 b.png 与启用动作共享 → 阻断
            compute_monster_trim(inv, {"monster/1/wait"})


class MonsterReleaseGate(unittest.TestCase):
    def _package(self, root, trim, retained, index, clips=None, files=None):
        skel = root / "skeletal"
        skel.mkdir(parents=True)
        (skel / "runtime").mkdir()  # 运行库在包口径内（缺目录即拒绝）
        (root / "assets").mkdir(parents=True)
        release = dict(monster_index=index, monster_trim=dict(trim=trim,
                       retained=retained, withdrawn=[]))
        (skel / "release.json").write_text(json.dumps(release))
        (skel / "monster.json").write_text(json.dumps(
            {"rigs": [dict(clip=k) for k in index]}))
        manifest = {"clips": clips or {}}
        (root / "assets" / "manifest.json").write_text(json.dumps(manifest))
        for rel, data in (files or {}).items():
            p = root / "assets" / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)

    def test_legacy_package_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "skeletal").mkdir()
            (root / "skeletal" / "release.json").write_text(json.dumps({}))
            self.assertEqual(validate_monster(root), None)

    def test_trimmed_file_must_be_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._package(root, trim=["a.png"], retained={}, index=["m/1"])
            (root / "assets" / "a.png").write_bytes(b"x")
            with self.assertRaisesRegex(ValueError, "still packaged"):
                validate_monster(root)

    def test_retained_hash_enforced(self):
        import hashlib
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good = hashlib.sha256(b"good").hexdigest()
            # 空索引：终验的 registry 构造需要真实 payload（fault_matrix
            # 用真包覆盖），本用例聚焦 retained 哈希口径。
            self._package(root, trim=["a.png"], retained={"b.png": good},
                          index=[], files={"b.png": b"bad"})
            with self.assertRaisesRegex(ValueError, "changed"):
                validate_monster(root)
            (root / "assets" / "b.png").write_bytes(b"good")
            self.assertEqual(validate_monster(root), root / "skeletal" / "monster.json")

    def test_png_clip_missing_frames(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = {"monster/9/hurt": dict(frames=["m.png"]),
                     "monster/1/wait": dict(frames=[], renderer="skeletal")}
            self._package(root, trim=["a.png"], retained={}, index=[],
                          clips=clips)
            with self.assertRaisesRegex(ValueError, "missing frames"):
                validate_monster(root)
            (root / "assets" / "m.png").write_bytes(b"png")
            self.assertIsNotNone(validate_monster(root))


if __name__ == "__main__":
    unittest.main()
