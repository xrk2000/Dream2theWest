# -*- coding: utf-8 -*-
"""P2 英雄骨骼集成回归：脚注册代数、提名清单、flash、三入口英雄分支。

导出指纹见 jobs/hero-runtime-p2-20261213-01/summary/report.md；场景级门
（9,600 战斗 / 2,976 背包 / 失败演练）在作业目录脚本里，本文件只守接线。
"""
import unittest
from pathlib import Path

import pygame

from game.assets import Assets
from game.skeletal_hero import SkeletalHeroRegistry

REPO = Path(__file__).resolve().parents[1]
HERO = (REPO.parent / "spine-animation-stash" / "jobs" /
        "hero-runtime-p1-20261213-01" / "p1a" / "export" / "hero_actions.json")


class HeroIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not pygame.get_init():
            pygame.display.init()
        if not pygame.font.get_init():
            pygame.font.init()
        cls.reg = SkeletalHeroRegistry(HERO)
        assert cls.reg.errors == [], cls.reg.errors

    def test_blit_pos_feet_registration(self):
        entry = self.reg.get("wukong/wait")
        for facing in (1, -1):
            for scale in (1.0, 1.7):
                surf, _anchor = entry.compose(1, 1, 1, facing)
                fx, fy = entry.game_feet
                cx = fx + entry.ox0 if facing > 0 else surf.get_width() - fx - entry.ox0
                cy = fy + entry.oy0
                bx, by = entry.blit_pos(100.0, 200.0, facing, scale)
                self.assertAlmostEqual(bx + scale * cx, 100.0, places=6)
                self.assertAlmostEqual(by + scale * cy, 200.0, places=6)

    def test_nomination_list(self):
        assets = Assets(defer=True, skeletal_hero=self.reg)
        self.assertIsNotNone(assets.hero_entry("wukong/wait"))
        # P3A：jump2 已提名；P3B：hurt 已提名；P5.1：walk 已提名但本测试
        # 用的 P1A 存档导出未含该条目（合并导出经门验收后启用）。
        self.assertIsNotNone(assets.hero_entry("wukong/jump2"))
        self.assertIsNotNone(assets.hero_entry("wukong/hurt"))
        self.assertIsNone(assets.hero_entry("wukong/walk"))
        self.assertIsNone(Assets(defer=True).hero_entry("wukong/wait"))

    def test_blit_pos_hurt(self):
        entry = self.reg.get("wukong/hurt")
        for facing in (1, -1):
            for scale in (1.0, 1.7):
                surf, _anchor = entry.compose(8, 1, 8, facing)
                fx, fy = entry.game_feet
                cx = fx + entry.ox0 if facing > 0 else surf.get_width() - fx - entry.ox0
                cy = fy + entry.oy0
                bx, by = entry.blit_pos(100.0, 200.0, facing, scale)
                self.assertAlmostEqual(bx + scale * cx, 100.0, places=6)
                self.assertAlmostEqual(by + scale * cy, 200.0, places=6)

    def test_hurt_compose_frames(self):
        entry = self.reg.get("wukong/hurt")
        for frame in range(1, 16):
            for facing in (1, -1):
                surf, _ = entry.compose(frame, 6, 8, facing)
                rect = pygame.mask.from_surface(surf).get_bounding_rects()
                self.assertTrue(rect and rect[0].width > 4, (frame, facing))

    def test_blit_pos_jump2(self):
        entry = self.reg.get("wukong/jump2")
        for facing in (1, -1):
            for scale in (1.0, 1.7):
                surf, _anchor = entry.compose(5, 1, 8, facing)
                fx, fy = entry.game_feet
                cx = fx + entry.ox0 if facing > 0 else surf.get_width() - fx - entry.ox0
                cy = fy + entry.oy0
                bx, by = entry.blit_pos(100.0, 200.0, facing, scale)
                self.assertAlmostEqual(bx + scale * cx, 100.0, places=6)
                self.assertAlmostEqual(by + scale * cy, 200.0, places=6)

    def test_jump2_compose_frames(self):
        entry = self.reg.get("wukong/jump2")
        for frame in range(1, 11):
            for facing in (1, -1):
                surf, _ = entry.compose(frame, 6, 8, facing)
                rect = pygame.mask.from_surface(surf).get_bounding_rects()
                self.assertTrue(rect and rect[0].width > 4, (frame, facing))

    def test_draw_and_flash(self):
        # draw 是合成语义（不清目标面）：确定性用两张新面比较。
        surf = pygame.Surface((200, 200), pygame.SRCALPHA)
        self.assertTrue(self.reg.draw("wukong/wait", 1, 1, 1, surf, 50, 150, 1))
        plain = pygame.image.tobytes(surf, "RGBA")
        surf_b = pygame.Surface((200, 200), pygame.SRCALPHA)
        self.assertTrue(self.reg.draw("wukong/wait", 1, 1, 1, surf_b, 50, 150, 1))
        self.assertEqual(plain, pygame.image.tobytes(surf_b, "RGBA"))
        self.assertTrue(self.reg.draw("wukong/wait", 1, 1, 1, surf, 50, 150, 1,
                                      flash=(255, 255, 255)))
        self.assertNotEqual(plain, pygame.image.tobytes(surf, "RGBA"))
        # 未导出动作不绘制；jump2 已发布但未被 Assets 提名（提名门在
        # hero_entry，注册表只认发布与否）。
        empty = pygame.Surface((200, 200), pygame.SRCALPHA)
        self.assertFalse(self.reg.draw("wukong/walk", 1, 1, 1, empty, 50, 150, 1))
        self.assertTrue(self.reg.draw("wukong/jump2", 1, 1, 1, empty, 50, 150, 1))

    def test_draw_opening_hero_branch(self):
        from game import ui
        assets = Assets(defer=True, skeletal_hero=self.reg)
        surf = pygame.Surface((ui.WIDTH, ui.HEIGHT), pygame.SRCALPHA)
        ui.draw_opening(surf, assets, "wukong")
        crop = surf.subsurface((300, 300, 340, 290))
        self.assertTrue(any(crop.get_at((x, y))[3] > 128
                            for x in range(0, 340, 4) for y in range(0, 290, 4)))
        ui.draw_opening(surf, assets, "tangseng")  # 未提名：旧分支，无 clip 不崩

    def test_preview_surface_hero_branch(self):
        from game import backpack
        assets = Assets(defer=True, skeletal_hero=self.reg)
        surf = backpack.build_preview_surface(assets, "wukong", 10, 6, 8)
        rect = pygame.mask.from_surface(surf).get_bounding_rects()[0]
        self.assertGreater(rect.width, 8)
        self.assertGreater(rect.height, 8)
        x0, y0, x1, y1 = backpack.PREVIEW_ART_BBOX["wukong"]
        px, py = backpack.preview_pos("wukong")
        self.assertGreaterEqual(rect[0], x0 - px - 1)
        self.assertGreaterEqual(rect[1], y0 - py - 1)
        self.assertLessEqual(rect[0] + rect.width, x1 - px + 1)
        self.assertLessEqual(rect[1] + rect.height, y1 - py + 1)


if __name__ == "__main__":
    unittest.main()