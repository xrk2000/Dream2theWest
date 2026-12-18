# -*- coding: utf-8 -*-
"""P6.2 缓存计量与探针旗标回归：keep 语义、计数器、容量覆盖、守卫不驻留。

默认行为必须与 P6.1 逐字节一致（旗标关闭）；keep=False 仅守卫探针用。
"""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

from game import save
from game.app import GameApp
from game.assets import Assets
from game.skeletal_hero import SkeletalHeroRegistry
from test_skeletal_hero import _make_export


class ComposeKeepAndCountersTest(unittest.TestCase):
    """compose(keep=False) 不驻留不逐出；计数器记录命中/未命中/重建。"""

    @classmethod
    def setUpClass(cls):
        pygame.init()
        cls.addClassCleanup(pygame.quit)
        tmp = Path(tempfile.mkdtemp(prefix="p62_keep_"))
        cls.addClassCleanup(shutil.rmtree, tmp, True)
        (tmp / "hero_actions.json").write_text(
            json.dumps(_make_export(tmp)), encoding="utf8")
        cls.reg = SkeletalHeroRegistry(tmp / "hero_actions.json")

    def test_keep_false_does_not_retain(self):
        entry = self.reg.get("hero/test")
        entry.cache.clear()
        before = len(entry.cache)
        surf, anchor = entry.compose(1, 2, 8, keep=False)
        self.assertIsNotNone(surf)
        self.assertEqual(len(entry.cache), before)
        surf2, anchor2 = entry.compose(1, 2, 8, keep=False)
        self.assertEqual(len(entry.cache), before)  # 第二次仍是重建
        self.assertEqual(anchor, anchor2)
        entry.compose(1, 2, 8)  # 默认 keep=True 驻留
        self.assertEqual(len(entry.cache), before + 1)

    def test_counters_hit_miss_rebuild(self):
        entry = self.reg.get("hero/test")
        entry.cache.clear()
        entry.stats = {"hits": 0, "misses": 0, "evictions": 0,
                       "rebuild_ms": 0.0}
        entry.compose(1, 2, 8)
        miss1 = entry.stats["misses"]
        rebuild = entry.stats["rebuild_ms"]
        entry.compose(1, 2, 8)  # 命中
        self.assertEqual(entry.stats["hits"], 1)
        self.assertEqual(entry.stats["misses"], miss1)
        self.assertGreaterEqual(rebuild, 0.0)

    def test_cache_cap_override_evicts(self):
        entry = self.reg.get("hero/test")
        entry.cache.clear()
        entry.stats = {"hits": 0, "misses": 0, "evictions": 0,
                       "rebuild_ms": 0.0}
        entry.cache_cap = 2  # 探针旗标路径：条目级容量覆盖
        entry.compose(1, 2, 8)
        entry.compose(2, 2, 8)
        entry.compose(1, 2, 1)
        self.assertEqual(len(entry.cache), 2)
        self.assertGreaterEqual(entry.stats["evictions"], 1)


class GuardNoKeepAppTest(unittest.TestCase):
    """P6.2 采纳后：守卫默认合成验证但不驻留；--guard-keep 恢复 P6.1 行为。"""

    def test_guard_nokeep_leaves_cache_empty(self):
        pygame.init()
        self.addCleanup(pygame.quit)
        directory = Path(tempfile.mkdtemp(prefix="p62_guard_"))
        self.addCleanup(shutil.rmtree, directory, True)
        (directory / "hero_actions.json").write_text(
            json.dumps(_make_export(directory)), encoding="utf8")
        self.enterContext(patch.object(save, "SAVE_DIR", directory))
        self.enterContext(patch.object(save, "SETTINGS_PATH",
                                       directory / "settings.json"))
        self.enterContext(patch.object(Assets, "HERO_ACTIONS", ["hero/test"]))
        app = GameApp(headless=True, audio=False,
                      skeletal_hero_path=directory / "hero_actions.json",
                      guard_nokeep=True)
        rig = app.assets.skeletal_hero
        self.assertIsNotNone(rig)
        self.assertEqual(app.hero_errors, [])
        self.assertEqual(app.hero_withdrawn, [])
        entry = rig.get("hero/test")
        self.assertEqual(len(entry.cache), 0)          # 验证后不驻留
        self.assertEqual(entry.stats["misses"], 48)    # 48 组合全部合成验证
        self.assertTrue(app.guard_nokeep)
        stats = GameApp._hero_cache_stats(rig)
        for key in ("cache_hits", "cache_misses", "cache_evictions",
                    "cache_rebuild_ms"):
            self.assertIn(key, stats)
        self.assertEqual(stats["cache_misses"], 48)

    def test_guard_default_keeps_cache(self):
        pygame.init()
        self.addCleanup(pygame.quit)
        directory = Path(tempfile.mkdtemp(prefix="p62_guardd_"))
        self.addCleanup(shutil.rmtree, directory, True)
        (directory / "hero_actions.json").write_text(
            json.dumps(_make_export(directory)), encoding="utf8")
        self.enterContext(patch.object(save, "SAVE_DIR", directory))
        self.enterContext(patch.object(save, "SETTINGS_PATH",
                                       directory / "settings.json"))
        self.enterContext(patch.object(Assets, "HERO_ACTIONS", ["hero/test"]))
        app = GameApp(headless=True, audio=False,
                      skeletal_hero_path=directory / "hero_actions.json")
        entry = app.assets.skeletal_hero.get("hero/test")
        self.assertTrue(app.guard_nokeep)
        self.assertEqual(len(entry.cache), 0)          # 采纳后默认：不驻留
        self.assertEqual(entry.stats["misses"], 48)

    def test_guard_keep_opt_in_retains(self):
        pygame.init()
        self.addCleanup(pygame.quit)
        directory = Path(tempfile.mkdtemp(prefix="p62_keepopt_"))
        self.addCleanup(shutil.rmtree, directory, True)
        (directory / "hero_actions.json").write_text(
            json.dumps(_make_export(directory)), encoding="utf8")
        self.enterContext(patch.object(save, "SAVE_DIR", directory))
        self.enterContext(patch.object(save, "SETTINGS_PATH",
                                       directory / "settings.json"))
        self.enterContext(patch.object(Assets, "HERO_ACTIONS", ["hero/test"]))
        app = GameApp(headless=True, audio=False,
                      skeletal_hero_path=directory / "hero_actions.json",
                      guard_nokeep=False)
        entry = app.assets.skeletal_hero.get("hero/test")
        self.assertFalse(app.guard_nokeep)
        self.assertEqual(len(entry.cache), 48)         # P6.1 行为恢复

    def test_cache_cap_flag_applies_to_entries(self):
        pygame.init()
        self.addCleanup(pygame.quit)
        directory = Path(tempfile.mkdtemp(prefix="p62_cap_"))
        self.addCleanup(shutil.rmtree, directory, True)
        (directory / "hero_actions.json").write_text(
            json.dumps(_make_export(directory)), encoding="utf8")
        self.enterContext(patch.object(save, "SAVE_DIR", directory))
        self.enterContext(patch.object(save, "SETTINGS_PATH",
                                       directory / "settings.json"))
        self.enterContext(patch.object(Assets, "HERO_ACTIONS", ["hero/test"]))
        app = GameApp(headless=True, audio=False,
                      skeletal_hero_path=directory / "hero_actions.json",
                      hero_cache_cap=8)
        entry = app.assets.skeletal_hero.get("hero/test")
        self.assertEqual(entry.cache_cap, 8)
        # 旗标对后续合成生效：默认守卫不驻留（基线 0），新合成触发逐出。
        baseline = len(entry.cache)
        for f in range(2, 12):
            entry.compose(f, 1, 1)
        self.assertEqual(entry.cache_cap, 8)
        self.assertEqual(len(entry.cache), 8)
        self.assertGreaterEqual(entry.stats["evictions"],
                                10 - 8)


if __name__ == "__main__":
    unittest.main()
