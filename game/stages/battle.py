"""关卡、竞技场与结算界面的输入和绘制。"""
from __future__ import annotations

import pygame

from .. import ui
from ..save import update_player_from_save
from .base import POINTER_EVENTS, Stage


class ArenaStage(Stage):
    def update(self, dt: float, keys, events) -> None:
        app = self.app
        arena = app.arena
        for event in events:
            if event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE or (
                    arena and arena.finished and event.key in (pygame.K_RETURN, pygame.K_j)
                ):
                    app.to_map()
                    return
        if arena:
            arena.update(dt, keys, events)

    def draw(self, surface: pygame.Surface) -> None:
        app = self.app
        if app.arena:
            app.arena.draw(surface)
            ui.draw_arena_hud(surface, app.assets, app.arena)


class BattleStage(Stage):
    def update(self, dt: float, keys, events) -> None:
        app = self.app
        for event in events:
            if event.type in POINTER_EVENTS:
                self.handle_mouse(event)
            elif app.setmenu.active or app.paused:
                app.handle_pause_event(event)
            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    app.open_pause()
                elif event.key == pygame.K_m:
                    app.assets.toggle_mute()
                elif event.key == pygame.K_c:
                    app.to_inventory("battle")
                elif event.key == pygame.K_v:
                    app.to_skill_shop("battle")
            if app.current_stage is not self:
                return
        if app.battle and not app.paused:
            # app.update() 已统一处理 QUIT；这里过滤掉再下发，
            # 防止其滞留在 World 的事件缓存里。
            app.battle.update(dt, keys, [e for e in events if e.type != pygame.QUIT])
            if app.battle.finished:
                app.finish_battle()

    def handle_mouse(self, event: pygame.event.Event) -> None:
        app = self.app
        if app.setmenu.active:
            action = app.setmenu.handle(event)
            if event.type == pygame.MOUSEMOTION:
                app._set_hand_cursor(app.setmenu.hit_test(event.pos) is not None)
            if action is not None:
                app.handle_setmenu_action(action)
        elif event.type == pygame.MOUSEMOTION and not app.paused and app.battle:
            app.battle.hud.set_mouse_pos(event.pos)
            app._set_hand_cursor(app.battle.hud.hit_test(event.pos) is not None)
        else:
            super().handle_mouse(event)

    def click(self, pos: tuple[int, int]) -> None:
        app = self.app
        if app.paused:
            if pygame.Rect(578, 86, 40, 40).collidepoint(pos):
                app.close_pause()
            return
        if app.battle:
            app.battle.hud.set_mouse_pos(pos)
            action = app.battle.hud.hit_test(pos)
            if action == "study":
                app.to_skill_shop("battle")
            elif action == "bag":
                app.to_inventory("battle")
            elif action == "set":
                app.open_pause()

    def draw(self, surface: pygame.Surface) -> None:
        app = self.app
        if app.battle:
            app.battle.draw(surface)
        if app.setmenu.active:
            app.setmenu.draw(surface)


class ResultStage(Stage):
    def handle_event(self, event: pygame.event.Event) -> bool:
        app = self.app
        if event.type != pygame.KEYDOWN:
            return False
        if app.result_won:
            if event.key in (pygame.K_RETURN, pygame.K_ESCAPE):
                app.to_map()
            return True
        if event.key in (pygame.K_LEFT, pygame.K_RIGHT, pygame.K_UP,
                         pygame.K_DOWN, pygame.K_a, pygame.K_d,
                         pygame.K_w, pygame.K_s):
            app.result_keyboard_focus = True
        if event.key in (pygame.K_LEFT, pygame.K_RIGHT, pygame.K_a, pygame.K_d):
            app.result_sel = 1 - app.result_sel
        elif event.key == pygame.K_r:
            app.start_battle(update_player_from_save(app.save_data),
                             level_id=app.level_id)
        elif event.key == pygame.K_RETURN:
            if app.result_sel == 0:
                # T15 A-11：“重新挑战”固定重开当前关，不复用上一次的 level_id
                app.start_battle(update_player_from_save(app.save_data),
                                 level_id=app.level_id)
            else:
                app.to_map()
        elif event.key == pygame.K_ESCAPE:
            app.to_map()
        return True

    def handle_mouse(self, event: pygame.event.Event) -> None:
        app = self.app
        if not app.result_won and event.type == pygame.MOUSEMOTION:
            app.result_keyboard_focus = False
        super().handle_mouse(event)

    def click(self, pos: tuple[int, int]) -> None:
        app = self.app
        if app.result_won:
            return
        app.result_keyboard_focus = False
        index = app.hit_test_result(pos)
        if index is not None:
            app.result_sel = index
            self.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN))
            app._pointer_locked = True

    def draw(self, surface: pygame.Surface) -> None:
        app = self.app
        if app.battle:
            app.battle.draw(surface)
        ui.draw_result(surface, app.assets, app.result_won,
                       app.battle.player if app.battle else None,
                       app.title_t, app.result_sel,
                       app.result_keyboard_focus)
