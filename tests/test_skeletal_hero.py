"""P1B 英雄运行时回归：合成导出验采样/镜像/缓存/回退/覆盖，真实导出验结构。

合成导出不依赖母带与 ffdec：4×2 非对称附件 + 空帧 + 武器 8 子树条目，
像素级断言摆位与镜像；缓存/回退/pilot 冲突/覆盖/缺图报错按契约 §3.2/§5。
真实导出（P1A 产物）存在时追加结构断言（skipUnless）。
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

from game.skeletal_hero import (HeroEntryError, PilotConflict,
                                SkeletalHeroRegistry)

P1A_EXPORT = (Path(__file__).resolve().parents[2] / "spine-animation-stash" /
              "jobs" / "hero-runtime-p1-20261213-01" / "p1a" / "export" / "hero_actions.json")


def _png(surface, path):
    pygame.image.save(surface, str(path))
    return path.name


def _make_export(base: Path):
    (base / "attachments").mkdir(parents=True)
    red_blue = pygame.Surface((4, 2), pygame.SRCALPHA)
    red_blue.fill((255, 0, 0, 255), (0, 0, 2, 2))
    red_blue.fill((0, 0, 255, 255), (2, 0, 2, 2))
    name_a = _png(red_blue, base / "attachments/A.png")
    w8 = pygame.Surface((2, 2), pygame.SRCALPHA)
    w8.set_at((1, 1), (0, 255, 0, 255))
    name_w8 = _png(w8, base / "attachments/W8.png")
    cloth2 = pygame.Surface((2, 2), pygame.SRCALPHA)
    cloth2.fill((255, 255, 0, 255))
    name_c = _png(cloth2, base / "attachments/C.png")
    weapon1 = pygame.Surface((2, 1), pygame.SRCALPHA)
    weapon1.fill((255, 0, 255, 255))
    name_v = _png(weapon1, base / "attachments/V.png")
    export = {
        "schema": 1, "unit": "TEST",
        "pivots": "origin-measured-v1",
        "actions": {
            "hero/test": {
                "frames": 2, "loop": True, "canvas": [8, 4], "anchor": [0, 0],
                "shift": [0, 0], "sprite": 1,
                "frames_data": [
                    {"frame": 1, "internals": {}, "entries": [
                        {"path": "1", "symbol": 10, "role": "body",
                         "world": [1, 0, 0, 1, 0, 0], "vis": True, "art": "A"},
                        {"path": "2", "symbol": 20, "role": "cloth", "part": "cloth1",
                         "world": [1, 0, 0, 1, 2, 0], "vis": True},
                        {"path": "3", "symbol": 30, "role": "weapon",
                         "world": [1, 0, 0, 1, 4, 0], "vis": True},
                        {"path": "4/1", "symbol": 174, "role": "weapon8", "inner": 1,
                         "world": [1, 0, 0, 1, 6, 0], "vis": True, "art": "W8"},
                        {"path": "5", "symbol": 40, "role": "body",
                         "world": [1, 0, 0, 1, 0, 0], "vis": False, "art": "A"},
                    ]},
                    {"frame": 2, "internals": {}, "entries": [
                        {"path": "1", "symbol": 10, "role": "body",
                         "world": [1, 0, 0, 1, 0, 0], "vis": True, "art": "A"},
                    ]},
                ]},
        },
        "attachments": {
            "A": {"png": name_a, "size": [4, 2], "pivot": [0, 1]},
            "W8": {"png": name_w8, "size": [2, 2], "pivot": [1, 1]},
            "cloth/cloth1/1": {"png": None, "size": [0, 0], "pivot": [0, 0]},
            "cloth/cloth1/2": {"png": name_c, "size": [2, 2], "pivot": [0, 0]},
            "weapon/1": {"png": name_v, "size": [2, 1], "pivot": [0, 0]},
        },
        "overrides": [],
    }
    return export


class SkeletalHeroSyntheticTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        tmp = Path(tempfile.mkdtemp(prefix="hero_skeletal_"))
        cls.addClassCleanup(shutil.rmtree, tmp, True)
        cls.base = tmp
        cls.export = _make_export(tmp)
        (tmp / "hero_actions.json").write_text(json.dumps(cls.export), encoding="utf8")
        cls.reg = SkeletalHeroRegistry(tmp / "hero_actions.json")

    def test_sample_appearance_selection(self):
        entry = self.reg.get("hero/test")
        frame, layers = entry.sample(1, cloth=2, weapon=8)
        self.assertEqual([l.art_key for l in layers], ["A", "cloth/cloth1/2", "W8"])
        frame, layers = entry.sample(1, cloth=1, weapon=1)
        self.assertEqual([l.art_key for l in layers], ["A", "weapon/1"])
        self.assertEqual(entry.sample(3, 1, 1)[0], 1, "loop wraps to frame 1")

    def test_compose_placement_and_mirror(self):
        entry = self.reg.get("hero/test")
        surface, anchor = entry.compose(1, cloth=2, weapon=8, facing=1)
        self.assertEqual(anchor, (entry.ox0, entry.oy0))
        self.assertEqual(surface.get_size(), entry.size)
        # A 的枢轴 (0,1) 落在 master (0,0) -> 画布 (ox0, oy0)；左列红、右列蓝。
        self.assertEqual(surface.get_at((entry.ox0, entry.oy0 - 1))[:3], (255, 0, 0))
        self.assertEqual(surface.get_at((entry.ox0 + 2, entry.oy0 - 1))[:3], (0, 0, 255))
        flipped, fanchor = entry.compose(1, cloth=2, weapon=8, facing=-1)
        self.assertEqual(fanchor, (entry.size[0] - entry.ox0, entry.oy0))
        # 镜像后 master +x 映到画布 -x：红列（枢轴侧）在枢轴左邻。
        self.assertEqual(flipped.get_at((entry.size[0] - entry.ox0 - 1, entry.oy0 - 1))[:3], (255, 0, 0))
        self.assertEqual(flipped.get_at((entry.size[0] - entry.ox0 - 3, entry.oy0 - 1))[:3], (0, 0, 255))

    def test_cache_identity_and_equipment_breaks_key(self):
        entry = self.reg.get("hero/test")
        first, _ = entry.compose(1, 2, 8)
        second, _ = entry.compose(1, 2, 8)
        self.assertIs(first, second)
        other, _ = entry.compose(1, 2, 1)
        self.assertIsNot(first, other)
        snap, _ = entry.snapshot(1, 2, 8)
        self.assertIsNot(snap, first, "snapshot must be an immutable copy")

    def test_registry_fallback_and_pilot_conflict(self):
        self.assertEqual(self.reg.errors, [], "good export must publish cleanly")
        self.assertFalse(self.reg.will_draw("hero/missing"))
        self.assertFalse(self.reg.draw("hero/missing", 1, 1, 1, pygame.Surface((4, 4)), 0, 0))
        clash = SkeletalHeroRegistry(self.base / "hero_actions.json", pilot_clips=("hero/test",))
        with self.assertRaises(PilotConflict):
            clash.prepare("hero/test")

    def test_missing_attachment_reports_path(self):
        broken = json.loads(json.dumps(self.export))
        broken["actions"]["hero/test"]["frames_data"][0]["entries"][0]["art"] = "ZZ"
        (self.base / "broken.json").write_text(json.dumps(broken), encoding="utf8")
        reg = SkeletalHeroRegistry(self.base / "broken.json")
        self.assertTrue(reg.errors, "bad entry must be recorded, not published")
        self.assertEqual(reg.errors[0]["entry"], "hero/test")
        self.assertIn("hero/test f1 1", reg.errors[0]["error"])
        self.assertFalse(reg.will_draw("hero/test"))
        with self.assertRaises(HeroEntryError):
            reg.prepare("hero/test")

    def test_override_scope(self):
        over = json.loads(json.dumps(self.export))
        over["overrides"] = [dict(scope=dict(action="hero/test", part="cloth1", appearance=2),
                                  art=["W8"])]
        (self.base / "over.json").write_text(json.dumps(over), encoding="utf8")
        reg = SkeletalHeroRegistry(self.base / "over.json")
        entry = reg.get("hero/test")
        _frame, layers = entry.sample(1, cloth=2, weapon=1)
        self.assertEqual([l.art_key for l in layers], ["A", "W8", "weapon/1"])
        _frame, layers = entry.sample(1, cloth=1, weapon=1)
        self.assertEqual([l.art_key for l in layers], ["A", "weapon/1"],
                         "other appearance keeps shared attachment")


@unittest.skipUnless(P1A_EXPORT.is_file(), "P1A export not built")
class SkeletalHeroRealExportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        cls.reg = SkeletalHeroRegistry(P1A_EXPORT)

    def test_wait_layer_counts(self):
        entry = self.reg.get("wukong/wait")
        # 精确计数是与 P1A 工具哈希联动的回归钉：P1A 重建（母带重导、工具
        # 逻辑变化）后此处可能变化，属预期——按新导出更新断言，勿静默放宽。
        # 外观 4 相位：body 6 + 衣 4 + 武器 8（170 + 174/6 + 174/1；174/10 空帧跳过）
        _frame, layers = entry.sample(10, cloth=4, weapon=8)
        self.assertEqual(len(layers), 13)
        self.assertTrue(any(l.art_key.startswith("weapon8/170/") for l in layers))
        self.assertEqual(sum(1 for l in layers if l.role == "cloth"), 4)
        # f100：cloth1 母带级合法缺席 -> 衣 3；武器 8 仅 170 + 174/6（15/11 空帧）
        _frame, layers = entry.sample(100, cloth=4, weapon=8)
        self.assertEqual(len(layers), 9)
        self.assertEqual(sum(1 for l in layers if l.role == "cloth"), 3)
        # f67：cloth1 可见性 False（重生窗）-> 衣 3；外观 1 时各衣件皆空帧
        _frame, layers = entry.sample(67, cloth=2, weapon=8)
        self.assertEqual(sum(1 for l in layers if l.role == "cloth"), 3)
        _frame, layers = entry.sample(10, cloth=1, weapon=8)
        self.assertEqual(sum(1 for l in layers if l.role == "cloth"), 0)

    def test_compose_and_snapshot_real(self):
        entry = self.reg.get("wukong/wait")
        surface, anchor = entry.compose(10, 1, 8, facing=1)
        self.assertGreater(surface.get_width(), 0)
        snap, _ = entry.snapshot(10, 1, 8)
        self.assertIsNot(snap, surface)


if __name__ == "__main__":
    unittest.main()
