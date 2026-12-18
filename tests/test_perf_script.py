# -*- coding: utf-8 -*-
"""P6.1 测量 harness：固定输入表与 perf JSON 扩展字段的回归保护。

窗口/无头两分支共用 _script_inputs 同一张输入表——这是两包同口径
测量的前提；本文件锁住调度确定性与 perf 字段契约。
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

from game import save
from game.app import GameApp
from game.constants import FPS


def _make(state="battle", script=None):
    """绕过完整初始化，只提供 _script_inputs 依赖的属性。"""
    app = GameApp.__new__(GameApp)
    app.state = state
    app.perf_script = script
    app.demo_next_attack = 0.4
    app.demo_next_jump = 2.2
    return app


class ScriptInputsTest(unittest.TestCase):
    def test_chain_presses_landing_once(self):
        app = _make(script="chain")
        press_frames = 0
        for i in range(int(11.0 * FPS)):
            _, events = app._script_inputs(i / FPS)
            keys = {e.key for e in events}
            if pygame.K_j in keys:
                press_frames += 1
            if abs(i / FPS - 10.0) < 1 / (2 * FPS):
                self.assertIn(pygame.K_k, keys)
            else:
                self.assertNotIn(pygame.K_k, keys)
        self.assertEqual(press_frames, len(GameApp._CHAIN_J_TIMES))

    def test_chain_no_events_outside_windows(self):
        app = _make(script="chain")
        for t in (0.0, 0.66, 1.0, 5.55, 9.5, 10.5):
            _, events = app._script_inputs(t)
            self.assertEqual(events, [])

    def test_chain_ignored_off_battle(self):
        app = _make(state="title", script="chain")
        _, events = app._script_inputs(0.6)
        self.assertEqual(events, [])

    def test_demo_schedule_matches_legacy(self):
        app = _make()
        state, events = app._script_inputs(0.1, demo=True)
        self.assertFalse(state[pygame.K_d])
        self.assertEqual(events, [])
        state, events = app._script_inputs(0.3, demo=True)
        self.assertTrue(state[pygame.K_d])
        self.assertEqual(events, [])
        _, events = app._script_inputs(0.4, demo=True)
        self.assertEqual([e.key for e in events], [pygame.K_j])
        _, events = app._script_inputs(2.2, demo=True)
        # t=2.2 恰同时越过 1.45 的下一次攻击点与 2.2 的跳跃点：
        # 旧 run_headless 内联表同帧注入 J+K，共用表保持逐帧一致。
        self.assertEqual([e.key for e in events], [pygame.K_j, pygame.K_k])

    def test_demo_ignored_off_battle(self):
        app = _make(state="title")
        state, events = app._script_inputs(5.0, demo=True)
        self.assertFalse(state[pygame.K_d])
        self.assertEqual(events, [])


class PerfFieldsTest(unittest.TestCase):
    def test_headless_perf_json_extended_fields(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(save, "SAVE_DIR", directory))
        self.enterContext(patch.object(save, "SETTINGS_PATH",
                                       directory / "settings.json"))
        self.addCleanup(pygame.quit)
        out = directory / "perf.json"
        app = GameApp(headless=True, audio=False, perf_sample=out,
                      perf_warmup=0.0, perf_sample_s=0.1)
        app.run_headless(0.1, battle=True, demo=True)
        data = json.loads(out.read_text(encoding="utf8"))
        for key in ("dt_median", "dt_p95", "dt_max", "peak_working_set",
                    "hero_cache", "wall_median", "wall_p95", "warmup_frames",
                    "sample_frames", "rig", "scene", "script", "focus_lost",
                    "hero_errors", "hero_withdrawn", "cache_entries",
                    "cache_bytes", "part_entries", "part_bytes"):
            self.assertIn(key, data)
        self.assertFalse(data["rig"])
        self.assertEqual(data["scene"], "battle")
        self.assertGreater(data["sample_frames"], 0)


if __name__ == "__main__":
    unittest.main()
