"""用实际素材、虚拟显示和临时存档验证跨模块的场景流程。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

from game import save
from game.app import GameApp
from game.constants import FPS
from game.entities import Monster, Player


class GameFlowTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(save, "SAVE_DIR", directory))
        self.enterContext(patch.object(save, "SETTINGS_PATH", directory / "settings.json"))
        self.addCleanup(pygame.quit)
        self.app = GameApp(headless=True, audio=False)

    def frame(self, key=None):
        events = [] if key is None else [pygame.event.Event(pygame.KEYDOWN, key=key)]
        self.app.update(1 / FPS, pygame.key.get_pressed(), events)
        self.app.draw()

    def test_battle_and_menus(self):
        app = self.app
        self.frame()
        app.start_hero_select()
        self.frame()
        app.new_game_for_hero("wukong")
        app.to_opening()
        self.frame(pygame.K_RETURN)
        self.assertEqual(app.state, "map")
        self.frame(pygame.K_RETURN)
        self.assertEqual(app.state, "battle")
        world = app.battle
        self.assertIsInstance(world.player, Player)
        self.assertIsInstance(world.spawn_monster(world.level.spawns[0]), Monster)
        for _ in range(6):
            self.frame()

        self.frame(pygame.K_ESCAPE)
        self.assertTrue(app.paused)
        app.to_help("pause")
        self.frame(pygame.K_ESCAPE)
        self.assertTrue(app.setmenu.active)
        self.frame(pygame.K_ESCAPE)
        self.assertFalse(app.paused)
        for key, state in [(pygame.K_c, "inventory"), (pygame.K_v, "skills")]:
            self.frame(key)
            self.assertEqual(app.state, state)
            self.frame(pygame.K_ESCAPE)
            self.assertEqual(app.state, "battle")
            self.assertIs(world, app.battle)

        world.gongxun = 7
        merit = app.save_data["gongxun"]
        world.finished = world.won = True
        self.frame()
        self.assertEqual(app.state, "result")
        self.frame(pygame.K_RETURN)
        self.assertEqual(app.state, "map")
        self.assertEqual(app.progress, (1, 2))
        self.assertEqual(save.load_save(slot=app.slot)["gongxun"], merit + 7)

    def test_continue_and_retry(self):
        app = self.app
        app.new_game_for_hero("tangseng")
        self.assertTrue(app.continue_from_slot(app.slot))
        app.start_battle(level_id="2-2")
        self.frame(pygame.K_j)
        self.assertEqual(app.battle.player.hero, "tangseng")
        app.battle.finished = True
        self.frame()
        self.assertEqual(app.state, "result")
        self.frame(pygame.K_r)
        self.assertEqual((app.state, app.battle.level.id), ("battle", "2-2"))

    def test_click_survives_short_frame_and_is_consumed_once(self):
        app = self.app
        app.new_game_for_hero("wukong")
        app.to_slots()
        click = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(400, 280))
        # 两个 10 ms 渲染帧只执行一次逻辑更新，随后退出主循环。
        app.clock = Mock()
        app.clock.tick.side_effect = [10, 10, 20]
        batches = [[click], [], [pygame.event.Event(pygame.QUIT)]]
        with patch.object(pygame.event, "get", side_effect=batches):
            with self.assertRaises(SystemExit):
                app.run()
        self.assertEqual(app.state, "map")
        self.assertEqual(app.slot, 2)
