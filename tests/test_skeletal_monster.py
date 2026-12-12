import json
import os
from types import SimpleNamespace
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

import pygame

from game import save
from game.skeletal_monster import (SkeletalMonsterRegistry, SkeletalMonsterRig,
                                   _static_swaps)

ROOT = Path(__file__).resolve().parents[1]
STASH = Path(os.environ.get("SKELETAL_STASH") or ROOT.parent / "spine-animation-stash")


class MonsterTest(unittest.TestCase):
    def test_courier_curve_and_order(self):
        source = STASH / "original-pilot"
        dll = STASH / "skeletal_pixels_v2.dll"
        if not dll.exists() or not (source / "after.json").exists():
            self.skipTest("requires courier export and native DLL")
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "curve.json"
            cfg.write_text(json.dumps(dict(
                type=6, clip="monster/6/hit2", animation="sweep",
                library=str(dll.resolve()), skeleton=str((source / "after.json").resolve()),
                atlas=str((source / "after.atlas").resolve()))), encoding="utf8")
            rig = SkeletalMonsterRig(cfg)
        clip = SimpleNamespace(width=96, height=96, anchor_x=48, anchor_y=96, frame_count=13)
        actor = SimpleNamespace(type=6, action="hit2", facing=-1, _clip=lambda _: clip)
        rig.prepare(clip)
        self.assertFalse(rig.static)
        self.assertFalse(rig.cache)
        for skin in ("amber", "mint"):
            rig.pose.skin = rig.skeleton.find_skin(skin)
            self.assertIsNotNone(rig.pose.skin)
            poses = []
            for frame in (1, 4, 7, 10, 13, 1):
                actor.frame = frame
                image = pygame.Surface((96, 96), pygame.SRCALPHA)
                self.assertTrue(rig.draw(actor, image, 48, 96, 255))
                self.assertEqual(list(rig.pose.draw_order), [1, 0] if frame in (7, 10) else [0, 1])
                poses.append(pygame.image.tobytes(image, "RGBA"))
            self.assertNotEqual(poses[0], poses[1])
            self.assertNotEqual(poses[1], poses[3])  # same angle, reversed stacking
            self.assertEqual(poses[0], poses[-1])

    def test_dynamic_tracks(self):
        self.assertTrue(_static_swaps({"slots": {"a": {"attachment": []}}}))
        for key in ("bones", "drawOrder", "deform"):
            self.assertFalse(_static_swaps({key: {}}))
        self.assertFalse(_static_swaps({"slots": {"a": {"rgba": []}}}))

    def test_monsters(self):
        if not (STASH / "skeletal_pixels_v2.dll").exists():
            self.skipTest("requires local monster pilot and DLL")
        folder = STASH / "monster-pilot"
        for cfg in (folder / "experiments" / "monster-pilot.json",
                    folder / "experiments" / "monster-pilot-16.json",
                    folder / "layers" / "monster-pilot.json"):
            script = ROOT / "tools/skeletal-pilot/verify_monster.py"
            with self.subTest(config=cfg), tempfile.TemporaryDirectory() as tmp, (
                patch.object(save, "SAVE_DIR", Path(tmp))
            ), patch.object(save, "SETTINGS_PATH", Path(tmp) / "settings.json"), patch.object(
                sys, "argv", [str(script), str(cfg)]
            ):
                data = runpy.run_path(str(script))
                self.check_frames(data["m"], data["rig"], data["clip"], data["app"])
                pygame.quit()
                del data

    def check_frames(self, m, rig, clip, app):
        size = clip.width, clip.height
        bad = []
        for i in range(clip.frame_count):
            m.frame = i + 1
            left = pygame.Surface(size, pygame.SRCALPHA)
            m.facing = -1
            rig.draw(m, left, clip.anchor_x, clip.anchor_y, 255)
            if m.type == 16:
                path = ROOT / f"assets/sprites/monster/16/hit2/frame_{i:03}.png"
                if pygame.image.tobytes(left, "RGBA") != pygame.image.tobytes(
                        pygame.image.load(str(path)), "RGBA"):
                    bad.append(i)
            right = pygame.Surface(size, pygame.SRCALPHA)
            m.facing = 1
            rig.draw(m, right, clip.width - clip.anchor_x, clip.anchor_y, 255)
            self.assertTrue(pygame.image.tobytes(right, "RGBA") ==
                            pygame.image.tobytes(pygame.transform.flip(left, True, False), "RGBA"), i)
            if i in (0, 32, 46, 66, 81):
                app.draw()
                direct = pygame.Surface(size, pygame.SRCALPHA)
                rig._draw_pose(m, direct, clip.width - clip.anchor_x, clip.anchor_y, 255)
                mask = pygame.mask.from_surface(right, 0)
                mask.erase(pygame.mask.from_surface(direct, 0), (0, 0))
                self.assertEqual(mask.count(), 0)
        # monster/16 的第 8/15/17 帧与烘焙 PNG 存在已知像素差异（导出精度），
        # 容差集就此冻结：任何扩大都必须先用 tools/skeletal-pilot/
        # compare_monster6.py 逐帧排查差异原因，不允许静默加入新帧。
        self.assertTrue(set(bad) <= {8, 15, 17}, bad)
        if m.type == 6:
            events = []
            execute = m._do_op

            def record(op):
                if m.action == rig.action:
                    events.append((m.frame, op["op"]))
                return execute(op)

            with patch.object(m, "_do_op", record):
                for _ in range(2):
                    m._play(rig.action)
                    for _ in range(82):
                        m._advance_clip()
                    self.assertNotEqual(m.action, rig.action)
            self.assertEqual([f for f, op in events if op == "new_attack"],
                             [47, 51, 56, 62, 68] * 2)
            self.assertEqual([f for f, op in events if op == "end"], [83, 83])
        m._play(rig.action)
        self.assertIsNotNone(m.take_damage(1))
        app.draw()
        m._play(rig.action)
        m.dead = True
        m.death_timer = m.death_duration / 2
        app.draw()
        m.removed = True
        with patch.object(rig, "draw") as draw:
            app.draw()
            draw.assert_not_called()


class RegistryErrorTest(unittest.TestCase):
    """清单容错语义：单条失败只记 errors 并回退 PNG，不拖垮其余条目。

    用缺失的配置文件构造失败条目——在加载 DLL/骨架之前就失败，无需素材。
    """

    def test_broken_entries_recorded_and_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "manifest.json"
            manifest.write_text(json.dumps({"rigs": ["missing.json"]}), encoding="utf8")
            registry = SkeletalMonsterRegistry(manifest)
            self.assertEqual(registry.rigs, {})
            self.assertEqual(len(registry.errors), 1)
            self.assertEqual(registry.errors[0]["entry"], "missing.json")
            self.assertTrue(registry.errors[0]["error"])
            self.assertIsNone(registry.get("monster/6/hit2"))

    def test_empty_manifest_keeps_png_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "manifest.json"
            manifest.write_text(json.dumps({"rigs": []}), encoding="utf8")
            registry = SkeletalMonsterRegistry(manifest)
            self.assertEqual(registry.rigs, {})
            self.assertEqual(registry.errors, [])
            self.assertFalse(registry.will_draw(SimpleNamespace(type=6, action="hit2")))
