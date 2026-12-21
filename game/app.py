"""应用主循环与场景切换。"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pygame

from .arena import ArenaWorld
from . import ui
from .assets import Assets
from .backpack import Backpack
from .constants import (ASSETS_DIR, FPS, HEIGHT, MAIN_LEVELS, TITLE, WIDTH)
from .cover_scene import CoverScene
from .hero_select import HeroSelectScene
from .level import load_level
from .loading import LoadingView, load_assets_with_loading
from .map_scene import MapScene
from .menu_data import (HERO_SLOT, ROLE_TO_HERO, SLOT_DOUBLE,
                        SLOT_TANGSENG, SLOT_WUKONG)
from .narration import NARRATION, Narration
from .player import hero_stats
from .progress import campaign_progress, collect_battle_rewards, record_clear
from .save import (default_player, load_save, load_settings, new_save,
                   update_player_from_save, write_save)
from .setmenu import SetMenu
from .skill_page import SkillPage
from .skills import default_state, normalize
from .stages import Stage, create_stages
from .world import World


class GameApp:
    def __init__(self, headless: bool = False, audio: bool = True, warp: float | None = None,
                 start_level: int | None = None, level_id: str = "1-1",
                 fullscreen: bool = False, show_loading: bool | None = None,
                 loading_stats: bool = False, skeletal_pilot_path=None,
                 skeletal_monster_path=None, skeletal_hero_path=None,
                 perf_sample=None, perf_script=None, perf_warmup: float = 2.0,
                 perf_sample_s: float = 20.0, perf_stop_frames: int = 0,
                 hero_cache_cap: int | None = None,
                 guard_nokeep: bool = True):
        self.headless = headless
        self.start_level = start_level
        self.level_id = level_id
        self.warp = warp
        self.perf_sample = perf_sample
        # P6.1 窗口测量驱动：--perf-script 固定输入表（idle/battle/chain）、
        # 预热帧数不计入 P95、采样时长与总帧数上限（到帧即干净退出）。
        self.perf_script = perf_script
        self.perf_stop_frames = perf_stop_frames
        # P6.2 已采纳（用户拍板 20261218）：启动守卫照常全量合成 48 组合
        # 验证缺件，但验证后不驻留缓存（缺件语义/撤回语义不变）。原
        # P6.1 行为（守卫结果驻留）由 --guard-keep 选择性恢复。
        self.guard_nokeep = guard_nokeep
        self._perf_warmup_frames = int(max(0.0, perf_warmup) * FPS)
        self._perf = None
        if perf_sample is not None:
            self._perf = {"start": time.perf_counter(), "dts": [], "walls": [],
                          "peak_ws": 0, "frames": 0, "cache": 0,
                          "focus_lost": 0, "last_wall": None,
                          "warmup_frames": self._perf_warmup_frames,
                          "script": perf_script}
        pygame.init()
        flags = 0 if headless else pygame.SCALED
        if fullscreen:
            flags |= pygame.FULLSCREEN
        self.screen = pygame.display.set_mode((WIDTH, HEIGHT), flags)
        pygame.display.set_caption(TITLE)
        # 启动即解除窗口与系统输入法的关联（Windows）：游戏没有中文输入
        # 需求，避免打开游戏就是中文态、按键弹出候选框；英文按键直进
        # TEXTINPUT（作弊台不受影响）。失败（headless/非 Windows）静默跳过。
        if not headless and sys.platform == "win32":
            try:
                import ctypes
                hwnd = pygame.display.get_wm_info().get("window")
                if hwnd:
                    ctypes.windll.imm32.ImmAssociateContext(hwnd, None)
            except Exception:
                pass
        self.clock = pygame.time.Clock()
        pilot = None
        if skeletal_pilot_path is not None:
            from .skeletal_pilot import SkeletalPilot

            pilot = SkeletalPilot(skeletal_pilot_path)
        monster_rig = None
        if skeletal_monster_path is not None:
            from .skeletal_monster import SkeletalMonsterRegistry

            monster_rig = SkeletalMonsterRegistry(skeletal_monster_path)
            # 清单条目失败只回退该动作（PNG），但必须可观测：生产总清单
            # 冒烟要求 errors 为空，这里显式上报，避免配置错误静默。
            self.skeletal_errors = monster_rig.errors
            for item in self.skeletal_errors:
                print(f"[skeletal] manifest entry failed: "
                      f"{item['entry']}: {item['error']}", file=sys.stderr)
        else:
            self.skeletal_errors = []
        hero_rig = None
        self.hero_errors = []
        self.hero_withdrawn = []
        if skeletal_hero_path is not None:
            from .skeletal_hero import PilotConflict, SkeletalHeroRegistry

            # 旧 jump2 pilot 占用的 clip 由注册表 pilot_clips 明确拒绝争用。
            # 口径（P3A.4 用户确认）：构造期未发布（导出损坏）或 pilot 争用
            # 的提名动作按动作优雅撤回——该动作走旧路径，其余提名动作继续
            # 走英雄；已发布条目的 prepare/48 组合失败才整体停用。
            hero_rig = SkeletalHeroRegistry(
                skeletal_hero_path,
                pilot_clips=({pilot.clip_name} if pilot is not None else set()))
            nominated = Assets.HERO_ACTIONS
            if getattr(hero_rig, "bundle", False):
                nominated = (*nominated, *Assets.BUNDLE_ACTIONS)
            for action in nominated:
                if hero_rig.get(action) is None:
                    self.hero_withdrawn.append(
                        {"entry": action, "error": "not published at construction"})
                    continue
                try:
                    hero_rig.prepare(action)
                except PilotConflict as exc:
                    self.hero_withdrawn.append({"entry": action, "error": str(exc)})
                    continue
                except Exception as exc:  # 与怪物注册表同口径：记条目不拖垮启动
                    self.hero_errors.append({"entry": action, "error": str(exc)})
            # 逐动作合成有效外观。旧单表保持整体回退，双英雄试装隔离失败条目。
            # 遍历提名清单而非只查首个：P3A 扩清单时守卫面自动跟随。
            # 已撤回的动作（未发布/pilot 争用）不进守卫：它们不走英雄路径，
            # 其合成失败不应连坐整体停用（P3A.4 按动作撤回语义）。
            withdrawn = {e["entry"] for e in self.hero_withdrawn}
            for name in nominated:
                if self.hero_errors and not hero_rig.bundle:
                    break
                if any(e["entry"] == name for e in self.hero_errors):
                    continue
                if name in withdrawn:
                    continue
                entry = hero_rig.get(name)
                if entry is None:  # prepare 已失败的条目，错误已记录
                    continue
                pairs = entry.appearances or ((c, w) for c in range(1, 7) for w in range(1, 9))
                for cloth, weapon in pairs:
                    try:
                        entry.compose(1, cloth, weapon, keep=not self.guard_nokeep)
                    except Exception as exc:
                        self.hero_errors.append(
                            {"entry": name, "error": f"f1 ({cloth},{weapon}): {exc}"})
                        break
            # P6.2 探针旗标：条目级缓存容量覆盖（默认 None = MAX_CACHE 不变）。
            if hero_cache_cap:
                for entry in hero_rig.entries.values():
                    entry.cache_cap = int(hero_cache_cap)
            for item in self.hero_withdrawn:
                print(f"[skeletal-hero] action withdrawn: "
                      f"{item['entry']}: {item['error']}", file=sys.stderr)
            if self.hero_errors:
                for item in self.hero_errors:
                    print(f"[skeletal-hero] entry failed: "
                          f"{item['entry']}: {item['error']}", file=sys.stderr)
                if hero_rig.bundle:
                    for item in self.hero_errors:
                        hero_rig.entries.pop(item["entry"], None)
                else:
                    hero_rig = None
            # P4.4 发布包进场前缺件失败：内置英雄骨骼表时，注册表加载失败、
            # 条目解析失败或导出内动作未发布必须在进入玩法前明确停止，禁止
            # 空帧进入战斗。开发环境保持上面的优雅回退语义不变；
            # 「提名但导出未含」（单动作撤回重建包）属有意回退，不在此列。
            if getattr(sys, "frozen", False) and skeletal_hero_path is not None:
                if hero_rig is None:
                    raise SystemExit(
                        "[skeletal-hero] 发布包英雄骨骼表不可用"
                        "（加载失败或已发布条目校验失败），拒绝进入玩法")
                missing = [name for name in hero_rig.export.get("actions", {})
                           if hero_rig.get(name) is None]
                if missing:
                    raise SystemExit(
                        f"[skeletal-hero] 发布包英雄动作缺件 {missing}，拒绝进入玩法")
        if show_loading is None:
            # 无窗口的工具与测试不需要启动加载画面；真正显示窗口时才需要，
            # 加载进度条也只在窗口模式下出现。
            show_loading = not headless
        self.loading: LoadingView | None = None
        if show_loading:
            self.loading = LoadingView.try_create(ASSETS_DIR)
        if self.loading is not None:
            self.assets = load_assets_with_loading(
                self.screen, self.loading, audio=audio,
                assets=Assets(defer=True, skeletal_pilot=pilot,
                              skeletal_monster=monster_rig, skeletal_hero=hero_rig),
                print_stats=loading_stats,
            )
        else:
            if show_loading:
                self._draw_boot_loading()
            self.assets = Assets(audio=audio, skeletal_pilot=pilot,
                                 skeletal_monster=monster_rig, skeletal_hero=hero_rig)
        self.assets.hero_withdrawn = {e["entry"] for e in self.hero_withdrawn}
        self.settings = load_settings()
        self.assets.muted = bool(self.settings.get("muted", False))
        self.assets.music_volume = float(self.settings.get("music", 0.35))
        self.assets.sfx_volume = float(self.settings.get("sfx", 0.6))
        self.assets.play_music(self.assets.music_volume, "begin")
        self.settings_sel = 0
        self._stages = create_stages(self)
        self.state = "title"
        self.title_t = 0.0
        self.menu_sel = 0
        self.title_msg = ""
        self.title_msg_t = 0.0
        self.air_mode = bool(self.settings.get("air_mode", False))
        self.battle: World | None = None
        self.arena: ArenaWorld | None = None
        self.paused = False
        self.pause_sel = 0
        self.setmenu = SetMenu(self.assets, lambda: self.assets.muted)
        self.result_won = False
        self.result_sel = 0
        # 仅用鼠标操作时不显示键盘焦点框；
        # 只有用 WASD 或方向键导航后才出现。
        self.result_keyboard_focus = False
        # 作弊台（测试辅助）：Ctrl+~ 唤出输入弹窗；cheat_loot 进程内持久，
        # 不写存档，start_battle 时传给 World（本次运行每场战斗生效）。
        self.cheat_loot = False
        self.cheat_class_only = False
        self.cheat_box_active = False
        self.cheat_text = ""
        self.cheat_msg = ""
        # 场景切换后的第一帧要吃掉鼠标点击（失败面板/按钮不穿透，T15 A-11）
        self._pointer_locked = False
        self.map_sel = 0
        self.map_msg = ""
        self.map_scene: MapScene | None = None
        self.save_cd = 0.0
        # 游戏人数与模式标记：``play_num`` / ``game_mode`` 为 1 表示单人，2 表示双人。
        self.play_num = 1
        self.game_mode = 1
        self.slot = 1
        self.slot_sel = 0
        self.hero_sel = 0
        self.inv_sel = 0
        self.inv_msg = ""
        self.skill_sel = 0
        self.skill_tab = 0
        self.skill_msg = ""
        self.skill_page: SkillPage | None = None
        self.help_back = "title"
        self.help_back_hover = False
        self.about_back_hover = False
        self.menu_back = "map"
        self.save_data = load_save(slot=self.slot)
        self.has_save = self.save_data is not None
        self.backpack = Backpack(self)
        self.opening_page = 0
        self.opening: Narration | None = None
        self.ending: Narration | None = None
        # 仅为兼容会打印该字段的工具与探测脚本而保留；
        # 当前流程没有“结局画面停留等待按键”的第二个阶段，
        # 结局播完最后一帧就直接回到地图。
        self.ending_done = False
        self.demo_t = 0.0
        self.demo_next_attack = 0.4
        self.demo_next_jump = 2.2
        self.demo_w_until = 0.0
        # 开场剧情的已播放标记只在本次运行期间有效：本次已经播过开场后，
        # 之后再选择“新游戏”会直接进入选关地图。
        self.opening_seen_session = False
        # 双人模式的封面与选角界面已经完整（需要依次选择两名角色），
        # 但双人战役本身尚未实现，暂不在本版本范围内。
        self.double_campaign_ready = False
        self.last_double_pick: list[str] = []
        self.cover = CoverScene(self)
        self.hero_select: HeroSelectScene | None = None

    # ------------------------------------------------------------------ 场景
    def _draw_boot_loading(self) -> None:
        """加载画面占位提示：在资源加载期间显示。"""
        self.screen.fill((8, 26, 44))
        try:
            font = pygame.font.Font(r"C:\Windows\Fonts\msyh.ttc", 26)
        except Exception:
            font = pygame.font.Font(None, 26)
        img = font.render("游戏加载中…", True, (225, 240, 180))
        self.screen.blit(img, img.get_rect(center=(WIDTH // 2, HEIGHT // 2)))
        pygame.display.flip()

    def start_battle(self, saved_player: dict | None = None, level_id: str | None = None):
        if level_id:
            self.level_id = level_id
        # 场景切换后的第一帧鼠标点击要被新场景吃掉（失败面板/地图按钮不穿透）。
        self._pointer_locked = True
        if saved_player is None:
            saved_player = (update_player_from_save(self.save_data)
                            if self.save_data is not None
                            else default_player(self.start_level))
        level = load_level(self.level_id)
        inventory = (self.save_data.get("inventory")
                     if self.save_data is not None else None)
        if not isinstance(inventory, list):
            inventory = []
            if self.save_data is not None:
                self.save_data["inventory"] = inventory
        self.battle = World(self.assets, level, saved_player, inventory=inventory,
                            soul_data=self.save_data)
        # 作弊台（本次运行生效）：新开的每场战斗都继承掉落作弊标记。
        self.battle.cheat_loot = bool(self.cheat_loot)
        if self.battle.player.hero == "tangseng":
            from .effect_registry import preload_tang_effects
            preload_tang_effects()
        self.battle.cheat_class_only = bool(self.cheat_class_only)
        if self.warp is not None:
            self.battle.player.x = self.warp
            self.battle.player.y = level.ground_y
            idx = 0
            while idx < len(self.battle.stops) and self.battle.stops[idx].x < self.warp:
                idx += 1
            self.battle.stop_index = idx
            self.battle.camera.reset(
                max(0.0, min(self.warp - WIDTH / 2, level.max_camera_x)))
        self.state = "battle"
        self._exit_map()
        self.skill_page = None
        self.paused = False
        self.pause_sel = 0
        self.setmenu.close()
        self.assets.play_music(self.assets.music_volume, level.music)

    def save_clear(self) -> None:
        assert self.battle is not None
        data = self.save_data or new_save(self.slot)
        record_clear(data, self.battle)
        self.save_data = data
        write_save(data, slot=self.slot)
        self.has_save = True

    def _bank_battle_currency(self) -> None:
        """结算已结束战斗中获得经验、等级、魂值与功勋，并写回存档。

        经验与等级在战斗结束时就已经同步到当前玩家数据上，因此
        关卡失败或退回选关地图也会保留经验；只有无双槽是本场战斗内的
        临时数据，不在此持久化。
        """
        if self.battle is None:
            return
        sync = getattr(self.battle, "sync_player_progress", None)
        if sync is not None:
            sync()
        data = self.save_data or new_save(self.slot)
        collect_battle_rewards(data, self.battle)
        self.save_data = data
        write_save(data, slot=self.slot)

    def _player_snapshot(self) -> dict:
        p = self.battle.player
        return {
            "hero": p.hero, "level": p.level_no, "exp": p.exp,
            "hp": p.hp, "mp": p.mp, "equipment": p.equipment,
            "skills": p.skills,
        }

    def finish_battle(self) -> None:
        assert self.battle is not None
        battle = self.battle
        if battle.transition_target:
            # 通过传送门切到下一关时不会走通关存档流程；因此必须
            # 先结算本关获得的魂值与功勋，否则本次吸收的
            # 所有魂珠都会在切关时丢失。
            self._bank_battle_currency()
            snapshot = self._player_snapshot()
            self.start_battle(snapshot, level_id=battle.transition_target)
            return
        self.result_won = battle.won
        self.result_sel = 0
        self.result_keyboard_focus = False
        if self.result_won:
            self.save_clear()
            if battle.level.id == "4-1":
                self.save_data["game_cleared"] = True
                write_save(self.save_data, slot=self.slot)
                self.start_ending()
                return
            if (getattr(battle, "portal_entered", False)
                    and getattr(battle, "portal_clear_done", False)):
                # 普通传送门通关会保存进度并直接切换到选关地图；
                # 因此只有失败，
                # 以及非传送门（强制结算）通关的情况，
                # 才会留在结算面板。
                self.to_map()
                return
        else:
            # 失败时保留已经获得的经验、等级、魂值与功勋；
            # 经验与等级在获取时便已同步到玩家数据，故失败不会丢失。
            # 无双槽（player.gxp）故意不持久化。
            self._bank_battle_currency()
        self.state = "result"

    def start_arena(self) -> None:
        self._exit_map()
        self.arena = ArenaWorld(self.assets)
        from .effect_registry import preload_tang_effects
        preload_tang_effects()
        self.battle = None
        self.skill_page = None
        self.state = "arena"
        self.assets.play_music(self.assets.music_volume, "bg1")

    def to_title(self) -> None:
        if self.battle is not None:
            # 中途离开关卡会保留经验、等级与魂值；无双槽仅在战斗内有效。
            self._bank_battle_currency()
        self.state = "title"
        self.battle = None
        self.arena = None
        self.skill_page = None
        self._exit_map()
        self.paused = False
        self.setmenu.close()
        self.title_msg = ""
        self.hero_select = None
        self.cover.to_main()
        self.assets.play_music(self.assets.music_volume, "begin")

    def result_button_rects(self) -> tuple[pygame.Rect, pygame.Rect]:
        """失败面板两个按钮的矩形（绘制高亮与鼠标命中共用同一份数据）。

        矩形与 ``ui/fail.png`` 中已烘焙的橙色文字对齐
        （重新挑战 x=310..424，返回地图 x=470..588，y=398..422）。
        """
        return ui.RESULT_BUTTON_RECTS[0], ui.RESULT_BUTTON_RECTS[1]

    def hit_test_result(self, pos: tuple[int, int]) -> int | None:
        """返回命中的按钮索引（0 = 重新挑战，1 = 返回地图）。"""
        for i, rect in enumerate(self.result_button_rects()):
            if rect.collidepoint(pos):
                return i
        return None

    def to_map(self) -> None:
        # 失败面板的“返回地图”点击不得穿透到选关地图的关卡节点。
        self._pointer_locked = True
        if self.battle is not None:
            # 从战斗进入选关地图（通过暂停菜单或失败面板）时，
            # 必须保留本次挑战中已经获得的经验与等级。
            self._bank_battle_currency()
        self._exit_map()
        self.state = "map"
        self.battle = None
        self.arena = None
        self.skill_page = None
        self.paused = False
        self.setmenu.close()
        stage, level = self.progress
        current = f"{stage}-{level}"
        self.map_sel = (ui.MAP_SELECT_ORDER.index(current)
                        if current in ui.MAP_SELECT_ORDER else 0)
        self.map_scene = MapScene(self)
        self.assets.play_music(self.assets.music_volume, "begin")

    def _ensure_map_scene(self) -> MapScene:
        if self.map_scene is None:
            if not 0 <= self.map_sel < len(ui.MAP_SELECT_ORDER):
                self.map_sel = 0
            self.map_scene = MapScene(self)
        return self.map_scene

    def _exit_map(self) -> None:
        if self.map_scene is not None:
            self.map_scene.exit()
            self.map_scene = None

    # ------------------------------------------------------- 封面/选角流程
    def slot_exists(self, slot: int) -> bool:
        return load_save(slot=int(slot)) is not None

    def has_save_for_mode(self, mode: int) -> bool:
        """判断指定模式是否有可继续的存档：单人看任意角色槽位，双人看 2 号槽位。"""
        if int(mode) == 2:
            return self.slot_exists(SLOT_DOUBLE)
        return self.slot_exists(SLOT_TANGSENG) or self.slot_exists(SLOT_WUKONG)

    def toast(self, text: str, ttl: float = 1.8) -> None:
        self._msg(text, ttl)

    def to_cadpa(self) -> None:
        # 适龄提示是全屏静态公告；本实现没有对应图形面板，
        # 因此直接用文字提示展示公告文案。
        self.toast("适龄提示：12+  CADPA", 2.2)

    def _player_payload(self, hero: str, level: int | None = None) -> dict:
        lv = max(1, int(level if level is not None else (self.start_level or 1)))
        stats = hero_stats(hero, lv)
        return {
            "hero": hero,
            "equipment": {},
            "skills": default_state(hero),
            "level": lv,
            "exp": 0,
            "hp": stats["max_hp"],
            "max_hp": stats["max_hp"],
            "mp": stats["max_mp"],
            "max_mp": stats["max_mp"],
        }

    def _new_save_for_hero(self, hero: str, slot: int, level: int | None = None) -> dict:
        data = new_save(slot)
        data["slot"] = int(slot)
        data["hero"] = hero
        data["player"] = self._player_payload(hero, level)
        data["inventory"] = []
        return data

    def start_hero_select(self, play_num: int = 1, game_mode: int = 1) -> None:
        """进入角色选择流程：保存人数与模式，切换到选角场景。"""
        self.play_num = int(play_num)
        self.game_mode = int(game_mode)
        self.hero_select = HeroSelectScene(self, self.play_num, self.game_mode)
        self.state = "heroes"
        self.battle = None
        self.arena = None
        self._exit_map()
        # 菜单与选角界面继续播放菜单背景音乐（播放接口会避免重新开始
        # 同一首“begin”）；因此这里不要调用 stop_music。

    def to_heroes(self) -> None:
        """兼容旧调用方的别名方法。"""
        self.start_hero_select(self.play_num, self.game_mode)

    def finish_hero_select(self, roles: list[int], play_num: int,
                           game_mode: int) -> None:
        """选角完成后的收尾：创建新存档并进入开场剧情或选关地图。"""
        if not roles:
            return
        had_save = self.has_save_for_mode(play_num)
        self.play_num = int(play_num)
        self.game_mode = int(game_mode)
        if self.play_num == 2:
            r1 = int(roles[0])
            r2 = int(roles[1]) if len(roles) > 1 else r1
            h1, h2 = ROLE_TO_HERO[r1], ROLE_TO_HERO[r2]
            if not self.double_campaign_ready:
                # 双人战役（两名英雄同场）尚未实现；
                # 这里仍然保留双人选角流程，但要明确告知玩家，
                # 而不是悄悄按单人战斗开局。
                self.last_double_pick = [h1, h2]
                self.hero_select = None
                self.to_title()
                self.toast("双人战役暂未开放：已按原版完成双人选角", 2.8)
                return
            slot = SLOT_DOUBLE
            data = self._new_save_for_hero(h1, slot)
            data["hero2"] = h2
            data["player2"] = self._player_payload(h2, data["player"].get("level"))
            data["role2"] = r2
        else:
            role = int(roles[0])
            hero = ROLE_TO_HERO[role]
            slot = HERO_SLOT[hero]
            data = self._new_save_for_hero(hero, slot)
        self.slot = slot
        self.save_data = data
        # 选角流程本身不写存档；
        # 存档由通关结算或地图上的保存操作写入。
        self.has_save = False
        self.hero_select = None
        if had_save or self.opening_seen_session:
            self.to_map()
        else:
            self.to_opening()

    def continue_from_slot(self, slot: int, play_num: int = 1) -> bool:
        """从指定槽位读取存档并继续游戏；成功时进入选关地图。"""
        if int(play_num) == 2 and not self.double_campaign_ready:
            self.toast("双人战役暂未开放")
            return False
        data = load_save(slot=int(slot))
        if data is None:
            self.toast("没有找到该存档")
            return False
        self.slot = int(slot)
        self.save_data = data
        self.has_save = True
        self.play_num = int(play_num)
        self.game_mode = 1 if self.play_num == 1 else 2
        self.hero_select = None
        self.to_map()
        return True

    def to_slots(self) -> None:
        self.state = "slots"
        self.slot_sel = max(0, self.slot - 1)
        self.assets.stop_music()

    def to_help(self, back: str = "title") -> None:
        self.help_back = back
        self.help_back_hover = False
        if back == "pause":
            # 帮助界面只是覆盖在已暂停的设置菜单之上。
            self.paused = True
        self.state = "help"

    def to_about(self) -> None:
        self.about_back_hover = False
        self.state = "about"

    def to_settings(self) -> None:
        self.state = "settings"
        self.settings_sel = 0

    def to_inventory(self, back: str = "map") -> None:
        if back == "map":
            self._exit_map()
        self.state = "inventory"
        self.menu_back = back
        self.inv_sel = 0
        self.inv_msg = ""
        self.backpack.open(back)

    def _narration(self, key: str) -> Narration | None:
        """根据 data/narration.json 构建剧情播放器。

        素材缺失或损坏时回退到 ui.draw_opening / ui.draw_ending
        的静态卡片绘制，避免场景切换直接崩溃。
        """
        spec = NARRATION.get(key)
        if not spec:
            return None
        try:
            return Narration(spec, ASSETS_DIR)
        except (KeyError, OSError, pygame.error, ValueError):
            return None

    def to_opening(self) -> None:
        self.state = "opening"
        self.opening_page = 0
        # 开场剧情加入后即标记为已播放；初始化数据时不会重置该标记，
        # 因此它只在本次运行期间有效。
        self.opening_seen_session = True
        # 开场演出：插画在 49 帧内淡入，
        # 剧情文字以每帧 3.4 像素滚动。
        self.opening = self._narration("opening")
        # 开场剧情不主动切换音乐：封面场景的“begin”曲目继续播放，
        # 直到进入地图或战斗时才切换。

    def start_ending(self) -> None:
        self.state = "ending"
        self.ending_done = False
        # 结局演出：胜利画面加总长 1205 帧的制作者名单时间线。
        # 结局不主动切换音乐：4-1 的“bg4”曲目持续播放，
        # 直到调用 to_map() 切换到选关地图的“begin”曲目。
        self.ending = self._narration("ending")

    def to_skill_shop(self, back: str = "map") -> None:
        if back == "map":
            self._exit_map()
        if self.save_data is None:
            self.to_map()
            return
        self.menu_back = back
        self.skill_sel = 0
        self.skill_tab = 0
        self.skill_msg = ""
        self.skill_page = SkillPage(self, back)
        self.state = "skills"

    # ------------------------------------------------------------------ 存档
    @property
    def progress(self) -> tuple[int, int]:
        """当前进度边界：大关与小关（均从 1 开始计数）。"""
        return campaign_progress(self.save_data or {})

    def is_level_unlocked(self, level_id: str) -> bool:
        if level_id == "arena":
            return self.play_num == 2
        if level_id not in MAIN_LEVELS:
            return False
        try:
            stage, level = (int(x) for x in level_id.split("-"))
        except ValueError:
            return False
        cur_stage, cur_level = self.progress
        return stage < cur_stage or (stage == cur_stage and level <= cur_level)

    def new_game_for_hero(self, hero: str, slot: int | None = None) -> None:
        self.slot = slot or HERO_SLOT[hero]
        data = self._new_save_for_hero(hero, self.slot)
        write_save(data, slot=self.slot)
        self.save_data = data
        self.has_save = True

    def open_hero(self, hero: str) -> None:
        slot = HERO_SLOT[hero]
        data = load_save(slot=slot)
        if data is None:
            self.new_game_for_hero(hero, slot)
            self.to_opening()
            return
        self.slot = slot
        self.save_data = data
        self.has_save = True
        if not data.get("opening_seen", False):
            self.to_opening()
        else:
            self.to_map()

    # ------------------------------------------------------------------ 输入
    def _msg(self, text: str, ttl: float = 1.6) -> None:
        self.title_msg = text
        self.title_msg_t = ttl

    def close_help(self) -> None:
        """帮助界面的返回按钮 / Esc：关闭覆盖层并回到打开它的界面。"""
        self.help_back_hover = False
        self._set_hand_cursor(False)
        if self.help_back == "pause":
            self.state = "battle"
            self.paused = True
            # 帮助界面叠在暂停菜单之上；若调用方（旧工具/测试）直接设置了
            # paused 标志，这里也把暂停面板重新打开，保持一致。
            if not self.setmenu.active:
                self.setmenu.open()
        elif self.help_back == "map":
            self.to_map()
        else:
            self.to_title()

    def close_about(self) -> None:
        self.about_back_hover = False
        self._set_hand_cursor(False)
        self.to_title()

    # ---------------------------------------------------------- 暂停/暂停菜单
    def open_pause(self) -> None:
        """战斗界面的设置按钮打开暂停菜单；它是覆盖层，不是场景切换。"""
        if self.state != "battle" or self.setmenu.active:
            return
        self.setmenu.open()
        self.paused = True
        self.pause_sel = 0
        self._set_hand_cursor(False)

    def close_pause(self) -> None:
        self.setmenu.close()
        self.paused = False
        self._set_hand_cursor(False)

    def handle_setmenu_action(self, action: str) -> None:
        if action == "close":
            self.close_pause()
        elif action == "sound":
            # 暂停菜单里的声音开关只切换全局静音状态 0/1，不写入 settings.json。
            self.assets.set_muted(not self.assets.muted)
        elif action == "map":
            self.close_pause()
            self.to_map()
        elif action == "menu":
            self.close_pause()
            self.to_title()
        elif action == "help":
            self.to_help("pause")

    def handle_pause_event(self, e: pygame.event.Event) -> bool:
        """兼容入口；真正的菜单逻辑由 game.setmenu 承载。"""
        if not self.setmenu.active:
            if e.type == pygame.KEYDOWN and e.key == pygame.K_ESCAPE:
                self.paused = False
                return True
            return False
        action = self.setmenu.handle_key(e)
        if action is not None:
            self.handle_setmenu_action(action)
        return e.type == pygame.KEYDOWN

    # ------------------------------------------------------------------ 更新
    @property
    def current_stage(self) -> Stage:
        return self._stages[self.state]

    def update(self, dt: float, keys, events) -> None:
        for event in events:
            if event.type == pygame.QUIT:
                self._quit()
            if event.type == pygame.KEYDOWN and event.key == pygame.K_F11:
                try:
                    pygame.display.toggle_fullscreen()
                except pygame.error:
                    pass
        # 作弊弹窗：事件在 stage 分发之前拦截（激活时吞掉，防误操作）。
        if self._cheat_handle(events):
            return
        if self.state != "battle":
            self.title_msg_t = max(0.0, self.title_msg_t - dt)
            if self.title_msg_t <= 0:
                self.title_msg = ""
        self.current_stage.update(dt, keys, events)

    def _cheat_handle(self, events) -> bool:
        """Ctrl+~ 唤出作弊输入弹窗；返回 True 表示本帧事件已被弹窗消费。"""
        if not self.cheat_box_active:
            for event in events:
                if (event.type == pygame.KEYDOWN and event.key == pygame.K_BACKQUOTE
                        and event.mod & pygame.KMOD_CTRL):
                    self.cheat_box_active = True
                    self.cheat_text = ""
                    self.cheat_msg = "作弊码：blacksheepwall=必掉 / myclassonly=限本职业"
                    pygame.key.start_text_input()
                    return True
            return False
        consumed = False
        for event in events:
            if event.type == pygame.TEXTINPUT:
                self.cheat_text += str(event.text)[:32]
                consumed = True
            elif event.type == pygame.KEYDOWN:
                consumed = True
                if event.key in (pygame.K_ESCAPE, pygame.K_BACKQUOTE):
                    self._cheat_close()
                elif event.key == pygame.K_BACKSPACE:
                    self.cheat_text = self.cheat_text[:-1]
                elif event.key == pygame.K_RETURN:
                    self._cheat_submit()
        return consumed

    def _cheat_submit(self) -> None:
        code = self.cheat_text.strip().lower()
        table = {"blacksheepwall": "100% 装备掉落",
                 "myclassonly": "掉落限本职业"}
        if code in table:
            if code == "blacksheepwall":
                self.cheat_loot = True
            elif code == "myclassonly":
                self.cheat_class_only = True
            self.cheat_msg = f"已启用：{table[code]}（本次运行）"
            # 生效即关：不留窗挡画面；未知码保留弹窗供修改重试。
            self._cheat_close()
        else:
            self.cheat_msg = "未知作弊码，可用：blacksheepwall / myclassonly"

    def _cheat_close(self) -> None:
        self.cheat_box_active = False
        self.cheat_text = ""
        pygame.key.stop_text_input()

    def _quit(self) -> None:
        if self.battle is not None:
            # 关卡中途关闭窗口时，已获得的经验和魂魄仍要结算保留。
            self._bank_battle_currency()
        pygame.quit()
        sys.exit(0)

    def _set_hand_cursor(self, hand: bool) -> None:
        try:
            pygame.mouse.set_cursor(
                pygame.SYSTEM_CURSOR_HAND if hand else pygame.SYSTEM_CURSOR_ARROW)
        except Exception:
            pass

    # ------------------------------------------------------------------ 鼠标
    def handle_mouse(self, event: pygame.event.Event) -> None:
        self.current_stage.handle_mouse(event)

    def _stats_view(self) -> dict:
        data = self.save_data or {}
        p = self.battle.player if self.battle else None
        if p is not None:
            return {
                "hp": p.max_hp, "mp": p.max_mp, "atk": f"{p.atk_min}-{p.atk_max}",
                "def": p.defense, "crit": f"{int(p.crit * 100)}%",
                "miss": f"{int(p.miss * 100)}%", "hp_regen": p.hp_regen,
                "mp_regen": p.mp_regen, "level": p.level_no,
                "exp": p.exp, "exp_need": p.exp_need,
                "gongxun": int(data.get("gongxun", 0)),
            }
        from .items import bonuses
        from .skills import passive_bonus
        hero = data.get("hero", "wukong")
        pdata = data.get("player", {})
        level = int(pdata.get("level", 1))
        skills = normalize(hero, pdata.get("skills"))
        stats = hero_stats(hero, level)
        pb = passive_bonus(hero, skills)
        eq = bonuses(pdata.get("equipment", {}))
        return {
            "hp": int(stats["max_hp"]) + pb["hp"] + eq["hp"],
            "mp": int(stats["max_mp"]) + pb["mp"] + eq["mp"],
            "atk": f"{int(stats['atk_min']) + eq['atk']}-{int(stats['atk_max']) + eq['atk']}",
            "def": int(stats["defense"]) + eq["def"],
            "crit": f"{int((eq['crit'] + pb['crit']) * 100)}%",
            "miss": f"{int(eq['miss'] * 100)}%",
            "hp_regen": int(eq["hp_regen"]) + pb["hp_regen"],
            "mp_regen": int(eq["mp_regen"]) + pb["mp_regen"],
            "level": level, "exp": int(pdata.get("exp", 0)),
            "exp_need": stats["exp_need"], "gongxun": int(data.get("gongxun", 0)),
        }

    # ------------------------------------------------------------------ 绘制
    def draw(self) -> None:
        self.screen.fill((0, 0, 0))
        self.current_stage.draw(self.screen)
        if self.cheat_box_active:
            from .ui import draw_cheat_box
            draw_cheat_box(self.screen, self.assets, self.cheat_text,
                           self.cheat_msg)

    # ------------------------------------------------------------------ 主循环
    # P6.1 固定输入调度：--demo 混战表（与 run_headless 同一张）与
    # --perf-script chain 非循环动作链（固定节奏 J 键 + 一次 K 跳跃）。
    _CHAIN_J_TIMES = tuple(round(0.6 + 0.9 * k, 4) for k in range(10))
    _CHAIN_K_TIME = 10.0

    def _script_inputs(self, t: float, demo: bool = False):
        """headless 与窗口两分支共用的固定输入表，保证两口径输入一致。

        返回 (state, events)：state 为 512 键布尔表（同 run_headless 现状），
        events 为注入的 KEYDOWN。非战斗场景不注入。
        """
        state = {k: False for k in range(512)}
        events = []
        if self.state != "battle":
            return state, events
        if demo:
            state[pygame.K_d] = t > 0.2
            if t >= self.demo_next_attack:
                events.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_j))
                self.demo_next_attack += 1.05
            if t >= self.demo_next_jump:
                events.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_k))
                self.demo_next_jump += 3.2
            if 4.0 <= t <= 4.08:
                state[pygame.K_w] = True
                if abs(t - 4.0) < 1 / FPS:
                    events.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_j))
        elif self.perf_script == "chain":
            if any(abs(t - jt) < 1 / (2 * FPS) for jt in self._CHAIN_J_TIMES):
                events.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_j))
            if abs(t - self._CHAIN_K_TIME) < 1 / (2 * FPS):
                events.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_k))
        return state, events

    def _perf_working_set(self):
        """当前进程工作集字节数（Windows psapi；其他平台返回 0）。"""
        if sys.platform != "win32":
            return 0
        import ctypes
        from ctypes import wintypes

        class PMC_EX(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t)]

        pmc = PMC_EX()
        pmc.cb = ctypes.sizeof(PMC_EX)
        psapi = ctypes.windll.psapi
        if not psapi.GetProcessMemoryInfo(
                wintypes.HANDLE(-1), ctypes.byref(pmc), pmc.cb):
            return 0
        # 进程级峰值（自启动起单调不减）比采样 max 更接近真实峰值。
        return int(pmc.PeakWorkingSetSize)

    def _perf_flush(self):
        p = self._perf
        if p is None or self.perf_sample is None:
            return
        rig = getattr(self.assets, "skeletal_hero", None) if \
            hasattr(self, "assets") else None
        stats = self._hero_cache_stats(rig)
        p["cache"] = stats["cache_entries"]
        # 预热帧不计入耗时统计（P6.1：预热 2s + 采样 20s 分界）。
        w = min(p.get("warmup_frames", 0), len(p["dts"]))
        dts = sorted(p["dts"][w:])
        walls = sorted(p["walls"][w:])
        n = len(dts)
        nw = len(walls)
        out = {"start": p["start"], "frames": p["frames"],
               "dt_median": dts[n // 2] if n else 0.0,
               "dt_p95": dts[int(n * 0.95) - 1] if n else 0.0,
               "dt_max": dts[-1] if n else 0.0,
               "peak_working_set": p["peak_ws"], "hero_cache": stats["cache_entries"],
               "wall_median": walls[nw // 2] if nw else 0.0,
               "wall_p95": walls[int(nw * 0.95) - 1] if nw else 0.0,
               "warmup_frames": w, "sample_frames": n,
               "rig": rig is not None,
               "scene": getattr(self, "state", ""),
               "script": p.get("script"),
               "focus_lost": p.get("focus_lost", 0),
               "hero_errors": len(getattr(self, "hero_errors", []) or []),
               "hero_withdrawn": len(getattr(self, "hero_withdrawn", []) or []),
               **stats}
        # 输出目录由调用方任意指定，写前确保存在（--perf-sample 指向
        # 不存在的目录时曾在此逐帧崩溃）。
        self.perf_sample.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(self.perf_sample) + ".tmp")
        tmp.write_text(json.dumps(out), encoding="utf8")
        os.replace(tmp, self.perf_sample)

    @staticmethod
    def _surf_bytes(surf) -> int:
        try:
            return surf.get_width() * surf.get_height() * surf.get_bytesize()
        except Exception:
            return 0

    @staticmethod
    def _hero_cache_stats(rig):
        """英雄缓存内存口径（P6.1）：compose 缓存 + 部件面缓存的条目与字节。

        P6.2 追加命中/未命中/淘汰/重建耗时计数（compose 内累计，热路径只
        加法）。"""
        entries = total = parts = part_total = 0
        hits = misses = evictions = 0
        rebuild_ms = 0.0
        if rig is not None:
            for e in rig.entries.values():
                entries += len(e.cache)
                for item in e.cache.values():
                    total += GameApp._surf_bytes(item[0])
                part_cache = getattr(e, "_surface_cache", None) or {}
                parts += len(part_cache)
                for s in part_cache.values():
                    if s is not None:
                        part_total += GameApp._surf_bytes(s)
                st = getattr(e, "stats", None)
                if st:
                    hits += st.get("hits", 0)
                    misses += st.get("misses", 0)
                    evictions += st.get("evictions", 0)
                    rebuild_ms += st.get("rebuild_ms", 0.0)
        return {"cache_entries": entries, "cache_bytes": total,
                "part_entries": parts, "part_bytes": part_total,
                "cache_hits": hits, "cache_misses": misses,
                "cache_evictions": evictions,
                "cache_rebuild_ms": round(rebuild_ms, 3)}

    def _perf_tick(self, dt):
        p = self._perf
        if p is None:
            return
        p["dts"].append(dt)
        now = time.perf_counter()
        if p["last_wall"] is not None:
            p["walls"].append(now - p["last_wall"])
        p["last_wall"] = now
        p["frames"] += 1
        if p["frames"] % 12 == 0:
            ws = self._perf_working_set()
            if ws > p["peak_ws"]:
                p["peak_ws"] = ws
        if p["frames"] % 30 == 0 or p["frames"] == 1:
            self._perf_flush()

    def run(self) -> None:
        accumulator = 0.0
        step = 1.0 / FPS
        pending_events = []
        frame_no = 0
        focus_type = getattr(pygame, "WINDOWFOCUSLOST", None)
        try:
            while True:
                frame_dt = min(self.clock.tick(FPS) / 1000.0, 0.10)
                accumulator += frame_dt
                evs = pygame.event.get()
                if self._perf is not None and focus_type is not None:
                    self._perf["focus_lost"] += sum(
                        1 for ev in evs if ev.type == focus_type)
                sstate = None
                if self.perf_script is not None:
                    sstate, script_events = self._script_inputs(
                        frame_no / FPS, demo=(self.perf_script == "battle"))
                    pending_events.extend(script_events)
                pending_events.extend(evs)
                keys = pygame.key.get_pressed()
                if sstate is not None:
                    # update 侧对 keys 只做按下查询（keys[code]），dict 可直接
                    # 代用（run_headless 同法）；真实按键与脚本输入按或合并。
                    keys = {code: bool(keys[code]) or bool(sstate[code])
                            for code in range(512)}
                steps = 0
                work_t0 = time.perf_counter()
                while accumulator >= step and steps < 5:
                    self.update(step, keys, pending_events)
                    pending_events = []
                    accumulator -= step
                    steps += 1
                if steps == 5:
                    accumulator = 0.0
                self.draw()
                pygame.display.flip()
                self._perf_tick(time.perf_counter() - work_t0)
                frame_no += 1
                if (self.perf_stop_frames
                        and self._perf is not None
                        and self._perf["frames"] >= self.perf_stop_frames):
                    break
        finally:
            # QUIT 经 sys.exit 穿透本循环；增量 flush 每 30 帧落盘，
            # 这里补收尾，窗口模式尾部样本不丢。
            self._perf_flush()

    def run_headless(self, seconds: float, screenshot: str | None = None,
                     battle: bool = False, demo: bool = False) -> None:
        if battle:
            self.start_battle(update_player_from_save(self.save_data) if self.has_save else None)
        frames = int(seconds * FPS)
        self.demo_t = 0.0
        self.demo_next_attack = 0.4
        self.demo_next_jump = 2.2
        for i in range(frames):
            t = i / FPS
            state, script_events = self._script_inputs(t, demo=demo)
            events = list(script_events)
            work_t0 = time.perf_counter()
            self.update(1 / FPS, state, events)
            self.draw()
            pygame.display.flip()
            self._perf_tick(time.perf_counter() - work_t0)
        if screenshot:
            os.makedirs(os.path.dirname(os.path.abspath(screenshot)), exist_ok=True)
            pygame.image.save(self.screen, screenshot)
        self._perf_flush()
