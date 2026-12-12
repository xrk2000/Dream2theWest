"""Smoke test: vendored runtime default resolves and the pilot config loads.

Skips when the stash pilot assets are absent so the suite stays portable.
"""

import json
import os
import sys
import tempfile
from pathlib import Path
import unittest

REPO = Path(__file__).resolve().parents[1]
STASH = REPO.parent / "spine-animation-stash"
PILOT = STASH / "original-pilot"


class SkeletalPilotVendoredRuntimeTest(unittest.TestCase):
    def test_jump_replay_24hz(self):
        import gc
        import random
        from unittest.mock import patch
        import pygame
        from game import save
        from game.app import GameApp

        config = PILOT / "game-pilot.json"
        if not config.exists() or not (STASH / "skeletal_pixels_v2.dll").exists():
            self.skipTest("requires local pilot and DLL")

        def replay(path):
            random.seed(24)
            app = GameApp(headless=True, audio=False, skeletal_pilot_path=path)
            app.start_battle(saved_player=save.default_player())
            p = app.battle.player
            keys = dict.fromkeys(range(512), False)
            trace = []
            for tick in range(330):
                events = []
                down = tick in (30, 45, 180, 195)
                if down or tick in (31, 46, 181, 196):
                    keys[pygame.K_k] = down
                    events.append(pygame.event.Event(
                        pygame.KEYDOWN if down else pygame.KEYUP, key=pygame.K_k))
                app.update(1 / 60, keys, events)
                app.draw()
                trace.append((p.anim.clip.name, p.anim.frame_index, p.anim.time,
                              p.state, p.x, p.y, p.vy, p.jumps, p.on_ground,
                              p.can_next, tuple(p.hit_rect), tuple(p.attack_rect()),
                              p.stick_rect_now))
            # Check every source pose independently of post-update sampling.
            p.anim.play(p._clip("jump2"), loop=False, restart=True)
            for i in range(10):
                p.anim.time = (i + 0.5) / 24
                self.assertEqual(p.anim.frame_index, i)
                self.assertIsNotNone(p._snapshot_body())
            return trace

        rng = random.getstate()
        self.addCleanup(random.setstate, rng)
        self.addCleanup(pygame.quit)
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(save, "SAVE_DIR", Path(tmp)),
            patch.object(save, "SETTINGS_PATH", Path(tmp) / "settings.json"),
            patch.dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy"),
        ):
            baseline = replay(None)
            gc.collect()
            pilot = replay(config)
        for tick, (old, new) in enumerate(zip(baseline, pilot)):
            self.assertEqual(old, new, tick)
        for start in (30, 180):
            cycle = pilot[start:start + 150]
            self.assertIn("wukong/jump1", {row[0] for row in cycle})
            names = [row[0] for row in cycle]
            self.assertIn("wukong/jump3", names)
            second = [row[1] for row in cycle if row[0] == "wukong/jump2"]
            self.assertTrue(second)
            self.assertEqual(second, sorted(second))
            self.assertEqual(second[-1], 9)
            self.assertIn("wukong/jump3", names[names.index("wukong/jump2") + 1:])
            self.assertTrue(cycle[-1][8])
            self.assertNotEqual(cycle[-1][0], "wukong/jump2")

    def tearDown(self):
        # SkeletalPilot puts third_party/rigby2d on sys.path; drop the
        # imported modules so later tests never see this vendored copy.
        for name in [name for name in sys.modules
                     if name == "rigby2d" or name.startswith("rigby2d.")]:
            del sys.modules[name]

    def test_vendored_runtime_loads_courier(self):
        if not (PILOT / "after.json").is_file():
            self.skipTest("stash pilot assets missing")
        sys.modules.pop("rigby2d", None)
        from game.skeletal_pilot import SkeletalPilot

        config = json.loads((PILOT / "game-pilot.json").read_text(encoding="utf-8"))
        config.pop("runtime", None)  # 走 vendored 缺省路径
        # 配置必须与素材同目录（路径相对配置解析），但用唯一临时文件名，
        # 避免与并行运行或其他工具冲突。
        fd, temp_name = tempfile.mkstemp(dir=PILOT, suffix=".json")
        temp = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(config, handle)
            pilot = SkeletalPilot(temp)
        finally:
            temp.unlink(missing_ok=True)

        import rigby2d

        self.assertTrue(str(Path(rigby2d.__file__).resolve()).startswith(
            str(REPO / "third_party")))
        self.assertGreater(len(pilot.skeleton.bones), 0)
        self.assertEqual(len(pilot.skins), 2)


if __name__ == "__main__":
    unittest.main()
