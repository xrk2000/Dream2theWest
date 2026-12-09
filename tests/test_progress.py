import unittest
from types import SimpleNamespace

from game.progress import campaign_progress, collect_battle_rewards, record_clear


class ProgressTest(unittest.TestCase):
    def test_legacy_frontier_replay_and_last_level(self):
        data = {"cleared_levels": ["1-1", "1-2"]}
        player = SimpleNamespace(hero="wukong", equipment={}, skills={}, level_no=1,
                                 exp=0, max_hp=80, max_mp=50)
        battle = SimpleNamespace(player=player, level=SimpleNamespace(id="1-3"))
        self.assertEqual(campaign_progress(data), (1, 3))
        for lid in ("1-3", "1-1", "9-1"):
            battle.level.id = lid
            record_clear(data, battle)
            self.assertEqual(campaign_progress(data), (2, 1))
        self.assertEqual(data["cleared_levels"].count("1-1"), 1)
        data.update(cur_stage=4, cur_level=1)
        battle.level.id = "4-1"
        record_clear(data, battle)
        self.assertEqual(campaign_progress(data), (4, 1))

    def test_rewards_are_collected_once(self):
        for live in (False, True):
            with self.subTest(live=live):
                data = {"soul": 5 if live else 0, "gongxun": 0}
                battle = SimpleNamespace(soul_data=data if live else None,
                                         soul_gain=5, gongxun=7)
                collect_battle_rewards(data, battle)
                collect_battle_rewards(data, battle)
                self.assertEqual(data, {"soul": 5, "gongxun": 7})
