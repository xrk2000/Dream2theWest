"""实机测试配套功能三件套的回归：

1. K_c 在背包内关闭（与 Esc 同路径）；
2. 一键出售同品质（二次确认流 + 账目与筛选断言）；
3. 作弊台弹窗（Ctrl+~ 唤出、blacksheepwall 提交、本次运行生效）
   与 World 掉落翻转（cheat_loot=True 时装备必掉）。
"""
import os
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

from game import save
from game.app import GameApp
from game.backpack import MENU_FOUR, Backpack
from game.items import quality_key, sell_price


class FeaturesTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(save, "SAVE_DIR", directory))
        self.enterContext(patch.object(save, "SETTINGS_PATH", directory / "settings.json"))
        self.addCleanup(pygame.quit)
        self.app = GameApp(headless=True, audio=False)

    def _enter_battle_with_bag(self, items):
        """开一局战斗并把 items 追加进背包（保持存档列表引用不被替换）。"""
        app = self.app
        app.new_game_for_hero("wukong")
        app.to_opening()
        app.update(0.01, pygame.key.get_pressed(),
                   [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN)])
        app.update(0.01, pygame.key.get_pressed(),
                   [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN)])
        # battle.inventory 与 save_data["inventory"] 是同一列表（World 直引），
        # 这里只追加不替换，维持生产语义。
        app.save_data["inventory"].extend(items)
        return app.battle

    def _sell_same_via_keys(self, times=1):
        """背包页签下按 A 触发出售同品质。"""
        for _ in range(times):
            self.app.backpack.handle_event(
                pygame.event.Event(pygame.KEYDOWN, key=pygame.K_a))

    # ---------------------------------------------------------- 功能 1：K_c
    def test_kc_toggles_backpack(self):
        app = self.app
        app.new_game_for_hero("wukong")
        app.to_opening()
        app.update(0.01, pygame.key.get_pressed(),
                   [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN)])
        app.update(0.01, pygame.key.get_pressed(),
                   [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN)])
        # 战斗中按 C 打开背包（既有行为，回归锁）。
        app.update(0.01, pygame.key.get_pressed(),
                   [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_c)])
        self.assertEqual(app.state, "inventory")
        # 背包内按 C 关闭（新增行为），且与 Esc 等价回到来路。
        for key in (pygame.K_c, pygame.K_ESCAPE, pygame.K_c):
            app.backpack.handle_event(
                pygame.event.Event(pygame.KEYDOWN, key=key))
            self.assertEqual(app.state, "battle")

    # ------------------------------------------------- 功能 2：出售同品质
    def test_sell_same_quality_confirm_flow(self):
        items = [
            {"id": "cc1", "fill": "cc1", "quality": "粗 糙", "slot": "武器",
             "name": "粗糙一", "uid": 1},
            {"id": "cc2", "fill": "cc2", "quality": "粗糙", "slot": "布甲",
             "name": "粗糙二", "uid": 2},
            {"id": "pt1", "fill": "pt1", "quality": "普通", "slot": "布甲",
             "name": "普通一", "uid": 3},
            {"id": "ss1", "fill": "ss1", "quality": "史诗", "slot": "武器",
             "name": "史诗一", "uid": 4},
        ]
        world = self._enter_battle_with_bag(items)
        app = self.app
        app.to_inventory("battle")
        bag = app.backpack
        data = app.save_data
        soul0, score0 = int(data["soul"]), int(data["myscore"])
        rough_total = sum(sell_price(it) for it in items[:2])
        # 首按：只提示不落账。
        bag._set_selected(0)
        self._sell_same_via_keys()
        self.assertEqual(len(bag._inv()), 4)
        self.assertEqual(int(data["soul"]), soul0)
        self.assertIn("再按一次确认", bag.msg)
        # 同格再按：仅同品质被清。
        self._sell_same_via_keys()
        remain = bag._inv()
        self.assertEqual({it["fill"] for it in remain}, {"pt1", "ss1"})
        self.assertEqual(int(data["soul"]), soul0 + rough_total)
        self.assertEqual(int(data["myscore"]), score0 + rough_total)
        self.assertIn("出售 2 件", bag.msg)
        # world.inventory 是存档列表的引用（同一对象），战斗内拾取口径一致。
        self.assertEqual(world.inventory, remain)

    def test_sell_same_pending_cancels_on_move(self):
        items = [
            {"id": "cc1", "fill": "cc1", "quality": "粗糙", "slot": "武器",
             "name": "粗糙一", "uid": 1},
            {"id": "pt1", "fill": "pt1", "quality": "普通", "slot": "布甲",
             "name": "普通一", "uid": 2},
        ]
        self._enter_battle_with_bag(items)
        app = self.app
        app.to_inventory("battle")
        bag = app.backpack
        soul0 = int(app.save_data["soul"])
        bag._set_selected(0)
        self._sell_same_via_keys()
        self.assertIsNotNone(bag._sell_same_pending)
        # 换格后旧 pending 失效：直接在新格触发首按提示（不执行旧确认）。
        bag._set_selected(1)
        self._sell_same_via_keys()
        self.assertEqual(len(bag._inv()), 2)
        self.assertEqual(int(app.save_data["soul"]), soul0)
        # TAB 换页签取消 pending。
        bag._set_selected(0)
        self._sell_same_via_keys()
        bag._switch_tab("merit")
        self.assertIsNone(bag._sell_same_pending)

    def test_sell_same_menu_four_buttons(self):
        bag = Backpack.__new__(Backpack)
        bag.menu_slot = 0
        bag.tab = "equip"
        bag.page = 0
        bag.app = self.app
        bag._sell_same_pending = None
        buttons = bag._menu_buttons()
        self.assertEqual([a for a, _ in buttons],
                         ["equip", "give", "sell", "sell_same"])
        rect = dict(buttons)["sell_same"]
        mx, my = bag._menu_pos()
        self.assertEqual(rect, pygame.Rect(mx + 3, my + 116, 77, 31))
        self.assertEqual(MENU_FOUR, (87, 153))
        # 菜单贴边 clamp 后仍在面板内（_menu_pos 用 PANEL_RECT 夹紧）。
        from game import backpack as bp
        self.assertTrue(bp.PANEL_RECT.contains(pygame.Rect(mx, my, *MENU_FOUR)))

    # ------------------------------------------------- 功能 3：作弊台
    def _cheat_key(self, **kwargs):
        return pygame.event.Event(pygame.KEYDOWN, **kwargs)

    def test_cheat_box_flow(self):
        app = self.app
        events = [self._cheat_key(key=pygame.K_BACKQUOTE, mod=pygame.KMOD_CTRL)]
        self.assertTrue(app._cheat_handle(events))
        self.assertTrue(app.cheat_box_active)
        # 激活时事件被吞（普通键不下发 stage）；TEXTINPUT 混合大小写累积，
        # 提交时统一 lower 命中（black + sheepwall）。
        self.assertTrue(app._cheat_handle(
            [pygame.event.Event(pygame.TEXTINPUT, text="BLACK"),
             pygame.event.Event(pygame.TEXTINPUT, text="sheepwall")]))
        self.assertEqual(app.cheat_text, "BLACKsheepwall")
        # BACKSPACE 删末字符（单独验证后补回）。
        app._cheat_handle([self._cheat_key(key=pygame.K_BACKSPACE)])
        self.assertEqual(app.cheat_text, "BLACKsheepwal")
        app.cheat_text = "BLACKsheepwall"
        self.assertTrue(app._cheat_handle([self._cheat_key(key=pygame.K_RETURN)]))
        self.assertTrue(app.cheat_loot)
        self.assertIn("100% 装备掉落", app.cheat_msg)
        app._cheat_close()
        self.assertFalse(app.cheat_box_active)

    def test_cheat_box_rejects_unknown_code(self):
        app = self.app
        app._cheat_handle([self._cheat_key(key=pygame.K_BACKQUOTE,
                                           mod=pygame.KMOD_CTRL)])
        app._cheat_handle([pygame.event.Event(pygame.TEXTINPUT, text="iddqd"),
                           self._cheat_key(key=pygame.K_RETURN)])
        self.assertFalse(app.cheat_loot)
        self.assertIn("未知作弊码", app.cheat_msg)

    def test_cheat_loot_forces_drops(self):
        world = self._enter_battle_with_bag([])
        class _Fake:
            type = 1
            fallList = ["qxsh", "jhcz", "ryjgb"]
            probability = 0.01
            x, y = 300.0, 300.0
        world.rng = random.Random(7)
        # 未启用：按 1% 概率掷点，只统计装备掉落（药品是独立 roll，不计入）。
        drops0 = sum(1 for d in world.drops if d.item)
        for _ in range(100):
            world._roll_drop(_Fake())
        self.assertLessEqual(sum(1 for d in world.drops if d.item) - drops0, 100)
        # 启用：100 次全部出装备（药品照旧独立）。
        world.cheat_loot = True
        world.rng = random.Random(7)
        drops1 = sum(1 for d in world.drops if d.item)
        for _ in range(100):
            world._roll_drop(_Fake())
        self.assertEqual(sum(1 for d in world.drops if d.item) - drops1, 100)

    def test_start_battle_inherits_cheat(self):
        app = self.app
        app.new_game_for_hero("wukong")
        app.cheat_loot = True
        app.start_battle(level_id="1-1")
        self.assertTrue(app.battle.cheat_loot)

    # ------------------------------------------------- G：卸载 + 金色按钮
    def _equip_one(self, item):
        """把 items 里第一件穿到身上（走 _action_equip 正路）。"""
        app = self.app
        app.to_inventory("battle")
        bag = app.backpack
        idx = next(i for i, it in enumerate(bag._inv())
                   if it["id"] == item["id"])
        bag._action_equip(idx)
        return bag

    def test_click_equipped_slot_unequips(self):
        item = {"id": "pt1", "fill": "pt1", "quality": "普通",
                "slot": "zbwq", "name": "普通一", "uid": 3}
        self._enter_battle_with_bag([item])
        bag = self._equip_one(item)
        app = self.app
        self.assertEqual(bag._inv(), [])          # 已穿身上
        equipment = bag._equipment()
        self.assertEqual(equipment.get("zbwq"), item)
        soul0, score0 = int(app.save_data["soul"]), int(app.save_data["myscore"])
        # 点击武器槽（SLOT_POS["zbwq"] 中心合成鼠标按下）→ 卸下回背包。
        sx, sy = pygame.Rect(round(314.15), round(159.35 - 2), 60, 60).center
        bag.handle_mouse(pygame.event.Event(pygame.MOUSEBUTTONDOWN,
                                            pos=(sx, sy), button=1))
        self.assertEqual(bag._equipment().get("zbwq"), None)
        self.assertEqual([it["id"] for it in bag._inv()], ["pt1"])
        self.assertEqual(int(app.save_data["soul"]), soul0)
        self.assertEqual(int(app.save_data["myscore"]), score0)
        self.assertIn("已卸下", bag.msg)

    def test_unequip_rejected_when_bag_full(self):
        from game.items import MAX_BAG
        item = {"id": "pt1", "fill": "pt1", "quality": "普通",
                "slot": "zbwq", "name": "普通一", "uid": 3}
        self._enter_battle_with_bag([item])
        bag = self._equip_one(item)
        # 灌满背包（MAX_BAG 件占位），此时卸载应被拒。
        bag._inv().extend({"id": f"f{i}", "fill": "pt1", "quality": "普通",
                           "slot": "zbfb", "name": f"占位{i}", "uid": 100 + i}
                          for i in range(MAX_BAG))
        self.assertEqual(len(bag._inv()), MAX_BAG)
        bag._action_unequip("zbwq")
        self.assertIsNotNone(bag._equipment().get("zbwq"))   # 仍在身上
        self.assertEqual(len(bag._inv()), MAX_BAG)           # 拒绝：长度不变
        self.assertEqual(bag.msg, "背包已满")

    def test_gold_button_smoke(self):
        app = self.app
        surface = pygame.Surface((200, 200))
        app.backpack.app = app
        rect = pygame.Rect(10, 10, 77, 31)
        app.backpack._draw_gold_button(surface, rect, "同品质售")
        app.backpack._draw_gold_button(surface, rect, "再按确认")
        # 渐变首行与末行颜色不同（垂直渐变生效）。
        self.assertNotEqual(surface.get_at((48, 11)), surface.get_at((48, 40)))

    # ------------------------------------- H：限本职业掉落 / 背包两页 / IME
    def test_cheat_class_only_filters_drops(self):
        from game.items import can_equip
        world = self._enter_battle_with_bag([])

        class _Fake:
            type = 1
            fallList = ["qxsh", "jhcz", "ryjgb"]
            probability = 1.0
            x, y = 300.0, 300.0

        # 唐僧视角：过滤开启后掉落全部可由唐僧穿（或通用件）。
        world.player.hero = "tangseng"
        world.cheat_loot = True
        world.cheat_class_only = True
        world.rng = random.Random(11)
        base = len(world.drops)
        for _ in range(100):
            world._roll_drop(_Fake())
        dropped = [d.item for d in world.drops[base:] if d.item]
        self.assertGreater(len(dropped), 0)
        self.assertTrue(all(can_equip(it, "tangseng") for it in dropped))
        # 对照：不开启过滤时允许出现异职业件（固定种子下确定性断言）。
        world.cheat_class_only = False
        world.cheat_loot = False
        world.rng = random.Random(11)
        base2 = len(world.drops)
        for _ in range(100):
            world._roll_drop(_Fake())
        dropped2 = [d.item for d in world.drops[base2:] if d.item]
        self.assertTrue(any(not can_equip(it, "tangseng") for it in dropped2),
                        "对照相未出现异职业件，过滤对照失效")

    def test_cheat_class_only_boss_mixed_table(self):
        """禺狨王场景回归：falls=[dsyj(战), dsqz(法)] 双开必掉本职业件。

        旧实现在 fill 组内重掷（组内职业恒同）→ 抽到异职业 fill 时
        12 次重掷全空 → 必掉被过滤取消、什么都不掉（用户实测 bug）。
        新实现在 falls 表层先筛 fill。
        """
        from game.items import can_equip
        world = self._enter_battle_with_bag([])

        class _Fake:
            type = 1
            fallList = ["dsyj", "dsqz"]      # 禺狨王真实掉落表
            probability = 0.35
            x, y = 300.0, 300.0

        for hero, want_fill in (("tangseng", "dsqz"), ("wukong", "dsyj")):
            world.player.hero = hero
            world.cheat_loot = True
            world.cheat_class_only = True
            world.rng = random.Random(23)
            base = len(world.drops)
            for _ in range(60):
                world._roll_drop(_Fake())
            dropped = [d.item for d in world.drops[base:] if d.item]
            self.assertEqual(len(dropped), 60, f"{hero} 必掉被过滤取消")
            self.assertTrue(all(it["fill"] == want_fill for it in dropped),
                            f"{hero} 应只掉 {want_fill}")
        # 整表异职业：falls 全战士 + 唐僧双开 → 不掉（语义护栏）。
        world.player.hero = "tangseng"
        world.rng = random.Random(23)

        class _AllWarrior(_Fake):
            fallList = ["dsyj"]

        base3 = len(world.drops)
        for _ in range(60):
            world._roll_drop(_AllWarrior())
        self.assertEqual(sum(1 for d in world.drops[base3:] if d.item), 0)

    def test_cheat_myclassonly_submit(self):
        app = self.app
        app._cheat_handle([self._cheat_key(key=pygame.K_BACKQUOTE,
                                           mod=pygame.KMOD_CTRL)])
        app._cheat_handle([pygame.event.Event(pygame.TEXTINPUT,
                                              text="MyClassOnly"),
                           self._cheat_key(key=pygame.K_RETURN)])
        self.assertTrue(app.cheat_class_only)
        self.assertFalse(app.cheat_loot)          # 两个码互不连带
        app.start_battle(level_id="1-1")
        self.assertTrue(app.battle.cheat_class_only)
        self.assertFalse(app.battle.cheat_loot)

    def test_backpack_two_pages(self):
        from game import backpack as bp
        from game.items import MAX_BAG
        self.assertEqual(MAX_BAG, 50)
        self.assertEqual(bp.PAGE, 25)
        self.assertEqual(bp.MAX_PAGES, 2)
        items = [{"id": f"it{i}", "fill": "pt1", "quality": "普通",
                  "slot": "zbfb", "name": f"件{i}", "uid": i + 1}
                 for i in range(26)]
        self._enter_battle_with_bag(items)
        app = self.app
        app.to_inventory("battle")
        bag = app.backpack
        # 第 26 件全局索引 25：_item 全局取物与页无关；页只决定显示与命中。
        self.assertIsNotNone(bag._item(25))
        bag._flip_page(1)
        self.assertEqual(bag.page, 1)
        self.assertEqual(bag._page_base(), 25)
        # 页 2 第一格（GRID_X, GRID_Y）命中 → 全局 25。
        pos = (486, 122)
        self.assertEqual(bag._hit_slot(pos), 25)
        # 点击开菜单 → menu_slot 全局 25，菜单整体仍夹在面板内。
        bag.handle_mouse(pygame.event.Event(pygame.MOUSEBUTTONDOWN,
                                            pos=pos, button=1))
        self.assertEqual(bag.menu_slot, 25)
        mx, my = bag._menu_pos()
        self.assertTrue(bp.PANEL_RECT.collidepoint((mx, my)))
        self.assertLessEqual(my + bp.MENU_FOUR[1], bp.PANEL_RECT.bottom)
        # PageUp/PageDown 键翻页。
        bag.handle_event(pygame.event.Event(pygame.KEYDOWN,
                                            key=pygame.K_PAGEUP))
        self.assertEqual(bag.page, 0)
        bag.handle_event(pygame.event.Event(pygame.KEYDOWN,
                                            key=pygame.K_PAGEDOWN))
        self.assertEqual(bag.page, 1)
        # 滚轮翻页（button 5=下 / 4=上）。
        bag.handle_mouse(pygame.event.Event(pygame.MOUSEBUTTONDOWN,
                                            pos=(600, 300), button=5))
        self.assertEqual(bag.page, 1)
        bag.handle_mouse(pygame.event.Event(pygame.MOUSEBUTTONDOWN,
                                            pos=(600, 300), button=4))
        self.assertEqual(bag.page, 0)
        # 页码按钮命中（PAGE_TAB_RECTS[1] 中心）。
        rect = bp.PAGE_TAB_RECTS[1]
        bag.handle_mouse(pygame.event.Event(pygame.MOUSEBUTTONDOWN,
                                            pos=rect.center, button=1))
        self.assertEqual(bag.page, 1)
        # 翻页收起菜单与悬停，选中全局保持。
        bag._set_selected(25)
        bag.menu_slot = 25
        bag._flip_page(-1)
        self.assertEqual(bag.menu_slot, -1)
        self.assertEqual(bag.hover, -1)
        self.assertEqual(bag._selected(), 25)
        # 满员口径 50：灌到 50 件。
        bag._inv().extend({"id": f"x{i}", "fill": "pt1", "quality": "普通",
                           "slot": "zbfb", "name": f"补{i}", "uid": 1000 + i}
                          for i in range(50 - len(bag._inv())))
        self.assertEqual(len(bag._inv()), 50)

    # ------------------------------------------------- I：火魔斩索敌优化
    def _grab_world(self):
        """开战并返回 (world, monsters)——用场上的真实刷怪。"""
        world = self._enter_battle_with_bag([])
        world.camera_x = 0.0
        player = world.player
        player.x, player.y = 300.0, 300.0
        return world, player

    def _place(self, world, x, y):
        m = world.spawn_monster(world.level.spawns[0])
        m.x, m.y = float(x), float(y)
        m.dead = False
        m.removed = False
        return m

    def test_hit10_grab_reach_and_nearest(self):
        world, player = self._grab_world()
        player.hero = "wukong"
        # 距离 180（旧判定 130 抓不到）的单怪 → 现在能抓住并锁定。
        m = self._place(world, player.x + 180.0, player.y)
        m._root_y = lambda: player.root_y        # 同层：只测水平距离
        self.assertTrue(world.hit10_grab(player))
        self.assertIs(player.hit10_target, m)
        self.assertEqual((player.x, player.y), (m.x, m.y))
        # 两怪时取距离最近者（旧实现取遍历序第一个，会"抓远漏近"）。
        # 注意第一次抓取已把玩家传送到 m1 身上（距离 0）——先把它挪远。
        player.hit10_target = None
        m.x = player.x + 400.0
        far = self._place(world, player.x + 170.0, player.y)
        near = self._place(world, player.x + 60.0, player.y)
        far._root_y = lambda: player.root_y
        near._root_y = lambda: player.root_y
        self.assertTrue(world.hit10_grab(player))
        self.assertIs(player.hit10_target, near)

    def test_hit10_stage_fallback_rect_widened(self):
        from unittest.mock import patch
        world, player = self._grab_world()
        player.hero = "wukong"
        player.hit10_target = None               # 无目标 → 走兜底盒
        captured = {}
        real = world.player_attack_hit

        def spy(p, dmg, **kwargs):
            captured["rect"] = kwargs.get("rect")
            return real(p, dmg, **kwargs)

        with patch.object(world, "player_attack_hit", spy):
            world.hit10_stage(player, "hit10-2")
        rect = captured["rect"]
        # 加宽后横向 ±220、纵向 420（原 ±180/380）。
        self.assertEqual(rect.width, 440)
        self.assertEqual(rect.height, 420)
        self.assertEqual(rect.centerx, round(player.x))
        with patch.object(world, "player_attack_hit", spy):
            world.hit10_stage(player, "hit10-3")
        rect3 = captured["rect"]
        self.assertEqual(rect3.width, 300)
        self.assertEqual(rect3.height, 300)

    # ------------------------------------- J：火魔斩第三段丢失 + BOSS 必掉
    def _hit10_player(self):
        world, player = self._grab_world()
        player.hero = "wukong"
        player.mp = 100
        player.start_action("hit10", timer=7, attack_id=False,
                            state="skill", mp=50)
        return world, player

    def test_hit10_hold_compensates_flush(self):
        from unittest.mock import patch
        world, player = self._hit10_player()
        # 路径 b：落地早于 47 帧（hit10_flushed=False）→ hold 结束补触发。
        player.last_hit = "hit10-2"
        player.hit10_hold = 1
        with patch.object(world, "hit10_flush") as spy:
            player._update_frame_action(1 / 24.0, [], world)
        spy.assert_called_once_with(player)
        # 路径 a：47 帧事件已正常触发（标记置位）→ 不重复结算。
        player2_world, player2 = self._hit10_player()
        player2.hit10_flushed = True
        player2.hit10_hold = 1
        with patch.object(player2_world, "hit10_flush") as spy2:
            player2._update_frame_action(1 / 24.0, [], player2_world)
        spy2.assert_not_called()

    def test_arena_hit10_stages(self):
        from game.arena import ArenaWorld

        for distance in (80, 340):
            with self.subTest(distance=distance):
                world = ArenaWorld(self.app.assets)
                player = world.p1
                world.p2.x = player.x + distance
                player.start_action("hit10", timer=7, attack_id=False,
                                    state="skill", mp=50)
                with patch.object(world, "hit10_stage", wraps=world.hit10_stage) as stage:
                    for frame in range(1, 75):
                        world.p2.y = player.y
                        if frame >= 49:
                            player.on_ground = True
                        player._update_frame_action(1 / 24, [], world)
                stages = [call.args[1] for call in stage.call_args_list]
                self.assertEqual(stages.count("hit10-1"), int(distance == 80))
                self.assertEqual(stages.count("hit10-3"), 1)
                self.assertEqual(stages.count("hit10-2"), 1)

    def _hit10_chain(self, ground_from):
        """悟空开局完整推进 hit10 帧链，返回伤害 stage 序列。

        ground_from：从该帧起 on_ground=True（模拟落地时机）。
        """
        from unittest.mock import patch
        app = self.app
        app.new_game_for_hero("wukong")
        app.start_battle(level_id="1-1")
        world = app.battle
        player = world.player
        player.mp = 100
        m = world.spawn_monster(world.level.spawns[0])
        m.x = player.x + 100.0
        m.dead = False
        m.removed = False
        m._root_y = lambda: player.root_y
        world.camera_x = 0.0
        stages = []
        real = world.player_attack_hit

        def spy(p, dmg, **kw):
            stages.append(getattr(kw.get("hit"), "stage", None))
            return real(p, dmg, **kw)

        player.start_action("hit10", timer=7, attack_id=False,
                            state="skill", mp=50)
        with patch.object(world, "player_attack_hit", spy):
            for f in range(1, 75):
                if f >= ground_from:
                    player.on_ground = True
                player._update_frame_action(1 / 24.0, [], world)
        return world, player, stages

    def test_hit10_full_chain_exactly_seven_hits(self):
        """K 回归：抓取 1 段 + 空中连斩 4 段 + 终结 1 段 + 落地 1 段。

        J 补偿曾因 last_hit 防重被覆盖导致 flush/落地段各结算两次
        （stages=[1000,1001,1002,1001,1002]）；K 改一次性标记后恰 7 段。
        """
        _world, _player, stages = self._hit10_chain(ground_from=49)
        self.assertEqual(stages, [1000, 5000, 5001, 5002, 5003, 1001, 1002])
        # 落地时机提前（on_ground 早 True）不改变帧事件次序：
        # land 轮询固定在 f49 起，slash 全部在 f47 前 → 同样恰 7 段。
        _w2, _p2, stages2 = self._hit10_chain(ground_from=43)
        self.assertEqual(stages2, [1000, 5000, 5001, 5002, 5003, 1001, 1002])

    def test_hit10_grab_empty_single_flush(self):
        """抓空路径：无怪可抓 → f7 跳 47 帧触发终结剑气恰一次。

        剑气是 Projectile（需 world.update 才结算），所以伤害 stage 断言
        不适用；这里直接断言 hit10_flush 被调恰一次、无抓取段。
        """
        from unittest.mock import patch
        app = self.app
        app.new_game_for_hero("wukong")
        app.start_battle(level_id="1-1")
        world = app.battle
        player = world.player
        player.mp = 100
        world.camera_x = 0.0
        stages = []
        real = world.player_attack_hit

        def spy(p, dmg, **kw):
            stages.append(getattr(kw.get("hit"), "stage", None))
            return real(p, dmg, **kw)

        player.start_action("hit10", timer=7, attack_id=False,
                            state="skill", mp=50)
        with patch.object(world, "player_attack_hit", spy), \
                patch.object(world, "hit10_flush", wraps=world.hit10_flush) as fs:
            for f in range(1, 75):
                if f >= 49:
                    player.on_ground = True
                player._update_frame_action(1 / 24.0, [], world)
        fs.assert_called_once()
        # 剑气路径不产生贴目标伤害段；落地段正常一次。
        self.assertNotIn(1000, stages)
        self.assertEqual(stages.count(1002), 1)

    def test_level_boss_always_drops(self):
        world = self._enter_battle_with_bag([])
        world.cheat_loot = False                    # 关闭作弊：BOSS 仍必掉
        world.player.hero = "wukong"

        class _Boss:
            type = 21
            level_boss = True
            fallList = ["jcsz", "jcbj", "jcys"]
            probability = 0.25
            x, y = 300.0, 300.0

        world.rng = random.Random(7)
        base = len(world.drops)
        for _ in range(100):
            world._roll_drop(_Boss())
        dropped = [d.item for d in world.drops[base:] if d.item]
        self.assertEqual(len(dropped), 100)         # 100 次全掉
        # 非 BOSS（0.25）在不开作弊时存在不掉样本（对照护栏）。
        class _Minion(_Boss):
            level_boss = False

        world.rng = random.Random(7)
        base2 = len(world.drops)
        for _ in range(100):
            world._roll_drop(_Minion())
        minion_dropped = [d.item for d in world.drops[base2:] if d.item]
        self.assertLess(len(minion_dropped), 100)
        self.assertGreater(len(minion_dropped), 0)
        # BOSS + myclassonly：唐僧必掉可穿件（jcys 法师 / jcsz 通用）。
        from game.items import can_equip
        world.player.hero = "tangseng"
        world.cheat_class_only = True
        world.rng = random.Random(7)
        base3 = len(world.drops)
        for _ in range(60):
            world._roll_drop(_Boss())
        for d in world.drops[base3:]:
            if d.item:
                self.assertTrue(can_equip(d.item, "tangseng"))


if __name__ == "__main__":
    unittest.main()
