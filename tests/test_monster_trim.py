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


    def test_other_consumer_protected(self):
        self.inv["actions"]["monster/1/wait"]["preview_only"] = ["a.png"]
        trim, kept, _ = compute_monster_trim(self.inv, {"monster/1/wait"})
        self.assertEqual(trim, {"a.png"})
        self.assertEqual(kept["b.png"], "h2")


class DeathFade(unittest.TestCase):
    def test_monster_death_alpha_and_removal(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from game.enemies import Monster

        rig = Mock()
        rig.will_draw.return_value = True
        assets = SimpleNamespace(skeletal_monster=rig, clips={
            "monster/6/dead": SimpleNamespace(colipse_bottom=0, frame_count=25)})
        actor = Monster(6, 300, 400, assets)
        actor.die()
        self.assertEqual(actor.action, "dead")
        for _ in range(100):
            if actor.removed:
                break
            actor.draw(None, 0)
            actor._tick(None)
        self.assertTrue(actor.removed)
        alpha = [call.args[-1] for call in rig.draw.call_args_list]
        self.assertGreater(len(alpha), 3)
        self.assertEqual(alpha[0], 255)
        self.assertTrue(all(0 <= b < a for a, b in zip(alpha, alpha[1:])))
        self.assertLess(alpha[-1], 20)
        actor.draw(None, 0)
        self.assertEqual(rig.draw.call_count, len(alpha))


class MonsterReleaseGate(unittest.TestCase):
    def _package(self, root, trim, retained, index, clips=None, files=None):
        skel = root / "skeletal"
        skel.mkdir(parents=True)
        (skel / "runtime").mkdir()  # 运行库在包口径内（缺目录即拒绝）
        (root / "assets").mkdir(parents=True)
        release = dict(monster_index=index, monster_trim=dict(trim=trim,
                       retained=retained, withdrawn=[], logical={}, png_frames={}))
        (skel / "release.json").write_text(json.dumps(release))
        (skel / "monster.json").write_text(json.dumps(
            {"rigs": [dict(clip=k) for k in index]}))
        manifest = {"clips": clips or {}}
        (root / "assets" / "manifest.json").write_text(json.dumps(manifest))
        for rel, data in (files or {}).items():
            p = root / "assets" / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)

    def test_damaged_trim_contract(self):
        from unittest.mock import patch
        key = "monster/6/hit2"
        png = "monster/6/hit1"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._package(root, [], {}, [key], files={"x.png": b"x", "y.png": b"y"})
            meta = root / "skeletal/release.json"
            manifest = root / "assets/manifest.json"
            from game.hero_release import sha
            valid = json.loads(meta.read_bytes())
            valid["monster_trim"].update(logical={key: 83}, png_frames={png: ["x.png", "y.png"]},
                retained={n: sha(root / "assets" / n) for n in ("x.png", "y.png")})
            clips = {key: dict(frames=[], logical_frames=83, renderer="skeletal"),
                     png: dict(frames=["x.png", "y.png"])}
            with patch("game.skeletal_monster.SkeletalMonsterRegistry") as reg:
                reg.return_value.errors = []
                reg.return_value.rigs = {key: object()}
                for defect in ("valid", "record", "action", "empty", "logical", "order",
                               "zero", "lost_png", "both"):
                    with self.subTest(defect=defect):
                        data = json.loads(json.dumps(valid))
                        rows = json.loads(json.dumps(clips))
                        if defect in ("record", "both"):
                            del data["monster_trim"]
                        if defect == "both":
                            del data["monster_index"]
                        if defect == "action":
                            del rows[key]
                        if defect == "empty":
                            rows[png]["frames"] = []
                        if defect == "logical":
                            del data["monster_trim"]["logical"]
                        if defect == "order":
                            rows[png]["frames"].reverse()
                        if defect == "zero":
                            rows[key]["logical_frames"] = data["monster_trim"]["logical"][key] = 0
                        if defect == "lost_png":
                            del rows[png]
                        meta.write_text(json.dumps(data))
                        manifest.write_text(json.dumps(dict(clips=rows)))
                        if defect == "valid":
                            self.assertIsNotNone(validate_monster(root))
                        else:
                            with self.assertRaises(ValueError):
                                validate_monster(root)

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
            clips = {"monster/9/hurt": dict(frames=["m.png"])}
            self._package(root, trim=["a.png"], retained={}, index=[],
                          clips=clips)
            with self.assertRaisesRegex(ValueError, "missing frames"):
                validate_monster(root)
            (root / "assets" / "m.png").write_bytes(b"png")
            meta = root / "skeletal/release.json"
            data = json.loads(meta.read_bytes())
            from game.hero_release import sha
            data["monster_trim"].update(png_frames={"monster/9/hurt": ["m.png"]},
                                        retained={"m.png": sha(root / "assets/m.png")})
            meta.write_text(json.dumps(data))
            self.assertIsNotNone(validate_monster(root))


if __name__ == "__main__":
    unittest.main()
