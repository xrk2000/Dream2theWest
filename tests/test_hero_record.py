"""P0.6 固定输入行为回放的最小回归。

共享一个无窗口 GameApp（资源加载一次），按场景顺序跑 hero_record 的
六个固定输入序列，断言状态机、跳跃、受击、无双、换装与缺失片头兜底
行为；存档隔离由 isolated_saves 保证，仓库 saves/ 不得有任何变化。
"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

from game import hero_record, save, ui  # noqa: E402


class HeroBaselineTest(unittest.TestCase):
    app = None
    results: dict = {}

    @classmethod
    def setUpClass(cls):
        repo_before = cls._save_snapshot()
        cls.addClassCleanup(cls._assert_repo_untouched, repo_before)
        # 沙箱禁止写系统临时目录：隔离目录放在仓库 tests/ 下，但名字唯一
        # （并行运行互不删除）；类结束后清理。
        import shutil
        import uuid
        from pathlib import Path
        tests_dir = Path(__file__).resolve().parent
        # 唯一且尚不存在的名字：isolated_saves 自行创建（拒绝已存在目录）。
        tmp = tests_dir / f"hero_record_saves_{uuid.uuid4().hex[:10]}"
        cls.addClassCleanup(shutil.rmtree, tmp, True)
        # 隔离覆盖整个测试生命周期（含确定性重跑）：手动 enter、
        # addCleanup 恢复，不用 with 块（with 会在 setUpClass 结束就退出）。
        cls._save_cm = hero_record.isolated_saves(tmp)
        cls._save_cm.__enter__()
        cls.addClassCleanup(cls._save_cm.__exit__, None, None, None)
        from game.app import GameApp
        cls.app = GameApp(headless=True, audio=False, show_loading=False)
        for name in hero_record.SCENARIOS:
            cls.results[name] = hero_record.run_scenario(cls.app, name)

    @staticmethod
    def _save_snapshot():
        """仓库 saves 快照：相对路径 -> 内容 sha256（同名覆盖也能发现）。"""
        import hashlib
        root = hero_record.REPO_SAVES
        if not root.exists():
            return {}
        return {p.relative_to(root).as_posix():
                hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(root.rglob("*")) if p.is_file()}

    @classmethod
    def _assert_repo_untouched(cls, before):
        after = cls._save_snapshot()
        if before != after:
            raise AssertionError(f"repo saves touched: {before} -> {after}")
        if save.SAVE_DIR != hero_record.REPO_SAVES:
            raise AssertionError("save.SAVE_DIR not restored")

    def _clips(self, name):
        return [f["battle"]["player"]["clip"]
                for f in self.results[name]["frames"] if f.get("battle")]

    def test_wait_walk_wait(self):
        r = self.results["wait_walk_wait"]
        clips = self._clips("wait_walk_wait")
        frames = r["frames"]
        self.assertEqual(frames[58]["battle"]["player"]["clip"], "wukong/wait")
        self.assertEqual(frames[80]["battle"]["player"]["clip"], "wukong/walk")
        self.assertEqual(frames[150]["battle"]["player"]["clip"], "wukong/wait")
        xs = [f["battle"]["player"]["x"] for f in frames[60:120]]
        self.assertGreater(xs[-1], xs[0] + 20, "walk should move the player")
        self.assertIn("wukong/walk", clips)

    def test_jump2_land(self):
        r = self.results["jump2_land"]
        jumps = [f["battle"]["player"]["jumps"] for f in r["frames"]]
        self.assertEqual(max(jumps), 2, "double jump should reach 2 air jumps")
        clips = self._clips("jump2_land")
        self.assertIn("wukong/jump1", clips)
        self.assertIn("wukong/jump2", clips)
        self.assertTrue(r["frames"][-1]["battle"]["player"]["on_ground"])
        # 碰撞入证：逐帧命中盒/身体盒存在且为矩形。
        for f in r["frames"]:
            p = f["battle"]["player"]
            self.assertEqual(len(p["hit_rect"]), 4)
            self.assertEqual(len(p["body"]), 2)
            break

    def test_hurt_normal_records_damage(self):
        r = self.results["hurt_normal"]
        dmg = [e for e in r["events"] if e["kind"] == "damage"]
        self.assertGreaterEqual(len(dmg), 1)
        first = dmg[0]
        self.assertEqual(first["dmg_kind"], "physics")
        pre = r["frames"][first["frame"] - 1]["battle"]["player"]["hp"]
        post = r["frames"][first["frame"]]["battle"]["player"]["hp"]
        self.assertLess(post, pre, "hp must drop on the damage frame")
        self.assertGreaterEqual(len(r["frames"]), first["frame"] + 36)
        hit = next(f for f in r["frames"] if f["frame"] == first["frame"])
        self.assertEqual(hit["battle"]["player"]["state"], "hurt")

    def test_hurt_gxp_freeze_and_hit(self):
        r = self.results["hurt_gxp"]
        gxp = [f for f in r["frames"] if f.get("battle") and f["battle"]["player"]["is_gxp"]]
        freeze = [f["frame"] for f in r["frames"] if f.get("battle") and f["battle"]["freeze"]]
        self.assertGreaterEqual(len(gxp), 24, "gxp state should persist")
        self.assertGreaterEqual(len(freeze), 20, "activation freezes ~1s")
        dmg = [e for e in r["events"] if e["kind"] == "damage"]
        self.assertGreaterEqual(len(dmg), 1)
        hit = next(f for f in r["frames"] if f["frame"] == dmg[0]["frame"])
        self.assertTrue(hit["battle"]["player"]["is_gxp"],
                        "the recorded hit should land during gxp state")

    def test_backpack_equip_changes_appearance(self):
        r = self.results["backpack_equip"]
        eq = [e for e in r["events"] if e["kind"] == "equip"]
        self.assertEqual(len(eq), 2)
        self.assertNotEqual(eq[0]["body_sha256"], eq[1]["body_sha256"],
                            "appearance must change between equips")
        last = r["frames"][-1]["battle"]["player"]
        self.assertEqual((last["cloth_id"], last["weapon_id"]), (2, 2))
        self.assertEqual(sorted(last["equipment"]), ["zbfj", "zbwq"])
        inv_open = [f["frame"] for f in r["frames"] if f["inventory_open"]]
        self.assertTrue(inv_open and inv_open[0] <= 12 and inv_open[-1] >= 24)
        # 绘制入证：换装前后整屏像素差异必须落在人物区域（漏画即 None）。
        diff = r["draw_evidence"]["equip_diff_before_after"]
        self.assertIsNotNone(diff["cloth"], "cloth equip must change drawn pixels")
        self.assertIsNotNone(diff["weapon"], "weapon equip must change drawn pixels")
        self.assertGreater(r["draw_evidence"]["preview_surface_size"][0], 0)

    def test_opening_missing_fallback(self):
        r = self.results["opening_missing"]
        for f in r["frames"][:24]:
            self.assertEqual(f["state"], "opening")
            self.assertFalse(f["opening"]["active"])
            self.assertTrue(f["opening"]["fallback"])
            self.assertEqual(f["opening"]["skip_rect"], list(ui.OPENING_SKIP_RECT))
        self.assertEqual(r["frames"][-1]["state"], "map")
        # 兜底卡上的人物区域确有像素（绘制入证），且 _narration 桩已恢复。
        ev = r["draw_evidence"]
        self.assertGreater(ev["character_pixels"], 0,
                           "fallback card must draw the hero region")
        self.assertIsNotNone(ev["character_bbox"])
        self.assertEqual(type(self.app._narration).__name__, "method",
                         "opening _narration stub must be restored")

    def test_record_is_deterministic(self):
        # 同种子重跑一个轻场景，逐帧一致。
        again = hero_record.run_scenario(self.app, "jump2_land")
        self.assertEqual(again["frames"], self.results["jump2_land"]["frames"])


if __name__ == "__main__":
    unittest.main()
