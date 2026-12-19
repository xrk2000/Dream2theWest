import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pygame

from game.player import Player
from game.world import _BattleKeys


class HeroDirectionTests(unittest.TestCase):
    def test_single_player_arrows(self):
        for arrow, key, opposite in ((pygame.K_LEFT, pygame.K_a, pygame.K_d),
                                     (pygame.K_RIGHT, pygame.K_d, pygame.K_a)):
            keys = _BattleKeys({arrow: True, key: False, opposite: False,
                                pygame.K_LEFT if arrow == pygame.K_RIGHT else pygame.K_RIGHT: False})
            self.assertTrue(keys[key])
            self.assertFalse(keys[opposite])
            scripted = [False] * 512
            scripted[key] = True
            self.assertTrue(_BattleKeys(scripted)[key])
            self.assertFalse(_BattleKeys(scripted)[opposite])

    def test_only_legacy_art_reverses_draw_direction(self):
        for legacy in (True, False):
            for direction in (-1, 1):
                rig = Mock()
                assets = NS(skeletal_hero=rig, hero_entry=Mock(return_value=NS(legacy_left_art=legacy)))
                actor = NS(assets=assets, hero='wukong', facing=direction, cloth_id=1,
                           weapon_id=1, anim=NS(clip=NS(name='wukong/walk'), frame_index=0))
                Player._draw_actor(actor, None, 0, 0, 255, None)
                self.assertEqual(rig.draw.call_args.args[7], -direction if legacy else direction)
                self.assertEqual(actor.facing, direction)
