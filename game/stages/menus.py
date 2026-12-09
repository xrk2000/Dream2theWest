"""封面、选角、存档与设置菜单。"""
from __future__ import annotations

import pygame

from .. import ui
from ..constants import WIDTH
from ..save import delete_save, list_saves, load_save, write_settings
from .base import Stage

# 帮助界面返回按钮的命中区域：按素材在界面上的实际摆放尺寸与位置量得
# 矩形约为 (842,10)-(934,51)，这里直接沿用精确值，以保证点击反馈与看到的一致；
# 早期实现用过的 824,0,118,60 只是刻意放宽的兜底区域，容易把周边元素也误判为点击。
HELP_BACK_RECT = pygame.Rect(842, 10, 92, 41)
ABOUT_BACK_RECT = pygame.Rect(806, 506, 134, 76)


class TitleStage(Stage):
    def tick(self, dt: float) -> None:
        self.app.title_t += dt

    def handle_event(self, event: pygame.event.Event) -> bool:
        return self.app.cover.handle_key(event)

    def handle_mouse(self, event: pygame.event.Event) -> None:
        self.app.cover.handle_mouse(event)

    def draw(self, surface: pygame.Surface) -> None:
        app = self.app
        app.cover.draw(surface)
        if app.title_msg:
            ui.draw_text(surface, app.assets.font(16, bold=True), app.title_msg,
                         (WIDTH // 2, 520), (245, 210, 120), anchor="center")


class SlotsStage(Stage):
    def handle_event(self, event: pygame.event.Event) -> bool:
        app = self.app
        if event.type != pygame.KEYDOWN:
            return False
        if event.key in (pygame.K_UP, pygame.K_w):
            app.slot_sel = (app.slot_sel - 1) % 3
        elif event.key in (pygame.K_DOWN, pygame.K_s):
            app.slot_sel = (app.slot_sel + 1) % 3
        elif event.key in (pygame.K_1, pygame.K_2, pygame.K_3):
            app.slot_sel = event.key - pygame.K_1
        elif event.key in (pygame.K_RETURN, pygame.K_j):
            slot = app.slot_sel + 1
            if slot == 3:
                app._msg("双人战役暂未开放，可在地图进入竞技场", 2.0)
                return True
            data = load_save(slot=slot)
            if data is None:
                hero = "tangseng" if slot == 1 else "wukong"
                app.new_game_for_hero(hero, slot)
                app.to_opening()
                return True
            app.slot = slot
            app.save_data = data
            app.has_save = True
            app.to_map()
        elif event.key in (pygame.K_DELETE, pygame.K_BACKSPACE):
            delete_save(app.slot_sel + 1)
            if app.slot == app.slot_sel + 1:
                app.save_data = None
                app.has_save = False
        elif event.key == pygame.K_ESCAPE:
            app.to_title()
        return True

    def click(self, pos: tuple[int, int]) -> None:
        x, y = pos
        for i in range(3):
            ry = 120 + i * 125
            if 180 <= x <= 760 and ry <= y <= ry + 100:
                self.app.slot_sel = i
                self.handle_event(pygame.event.Event(
                    pygame.KEYDOWN, key=pygame.K_RETURN))
                return

    def draw(self, surface: pygame.Surface) -> None:
        app = self.app
        ui.draw_slots(surface, app.assets, app.slot_sel, list_saves())
        if app.title_msg:
            ui.draw_text(surface, app.assets.font(15, bold=True), app.title_msg,
                         (WIDTH // 2, 520), (245, 210, 120), anchor="center")


class HeroesStage(Stage):
    def tick(self, dt: float) -> None:
        if self.app.hero_select is None:
            self.app.to_title()

    def handle_event(self, event: pygame.event.Event) -> bool:
        return self.app.hero_select.handle_key(event)

    def handle_mouse(self, event: pygame.event.Event) -> None:
        app = self.app
        if app.hero_select is not None:
            app.hero_select.handle_mouse(event)

    def draw(self, surface: pygame.Surface) -> None:
        app = self.app
        if app.hero_select is not None:
            app.hero_select.draw(surface)


class HelpStage(Stage):
    def handle_event(self, event: pygame.event.Event) -> bool:
        if event.type == pygame.KEYDOWN and event.key in (pygame.K_ESCAPE, pygame.K_RETURN):
            self.app.close_help()
        return True

    def handle_mouse(self, event: pygame.event.Event) -> None:
        app = self.app
        if event.type == pygame.MOUSEMOTION:
            app.help_back_hover = HELP_BACK_RECT.collidepoint(event.pos)
            app._set_hand_cursor(app.help_back_hover)
        elif (event.type == pygame.MOUSEBUTTONDOWN
              and getattr(event, "button", 1) == 1
              and HELP_BACK_RECT.collidepoint(event.pos)):
            app.close_help()

    def draw(self, surface: pygame.Surface) -> None:
        app = self.app
        ui.draw_help(surface, app.assets, app.help_back_hover)


class AboutStage(Stage):
    def handle_event(self, event: pygame.event.Event) -> bool:
        if event.type == pygame.KEYDOWN and event.key in (pygame.K_ESCAPE, pygame.K_RETURN):
            self.app.close_about()
        return True

    def handle_mouse(self, event: pygame.event.Event) -> None:
        app = self.app
        if event.type == pygame.MOUSEMOTION:
            app.about_back_hover = ABOUT_BACK_RECT.collidepoint(event.pos)
            app._set_hand_cursor(app.about_back_hover)
        elif (event.type == pygame.MOUSEBUTTONDOWN
              and getattr(event, "button", 1) == 1
              and ABOUT_BACK_RECT.collidepoint(event.pos)):
            app.close_about()

    def draw(self, surface: pygame.Surface) -> None:
        app = self.app
        ui.draw_about(surface, app.assets, app.about_back_hover)


class SettingsStage(Stage):
    def handle_event(self, event: pygame.event.Event) -> bool:
        app = self.app
        if event.type != pygame.KEYDOWN:
            return False
        if event.key == pygame.K_ESCAPE:
            app.to_title()
            return True
        if event.key in (pygame.K_UP, pygame.K_w):
            app.settings_sel = (app.settings_sel - 1) % 4
        elif event.key in (pygame.K_DOWN, pygame.K_s):
            app.settings_sel = (app.settings_sel + 1) % 4
        elif event.key in (pygame.K_LEFT, pygame.K_RIGHT, pygame.K_a, pygame.K_d):
            delta = -0.05 if event.key in (pygame.K_LEFT, pygame.K_a) else 0.05
            if app.settings_sel == 1:
                app.settings["music"] = max(0.0, min(1.0, float(app.settings["music"]) + delta))
                app.assets.music_volume = app.settings["music"]
                app.assets.play_music(app.assets.music_volume, app.assets.current_music)
            elif app.settings_sel == 2:
                app.settings["sfx"] = max(0.0, min(1.0, float(app.settings["sfx"]) + delta))
                app.assets.sfx_volume = app.settings["sfx"]
            elif app.settings_sel == 0:
                app.settings["muted"] = not app.settings["muted"]
                app.assets.set_muted(app.settings["muted"])
            write_settings(app.settings)
        elif event.key in (pygame.K_RETURN, pygame.K_j):
            if app.settings_sel == 0:
                app.settings["muted"] = not app.settings["muted"]
                app.assets.set_muted(app.settings["muted"])
                write_settings(app.settings)
            elif app.settings_sel == 3:
                app.to_title()
        return True

    def click(self, pos: tuple[int, int]) -> None:
        x, y = pos
        for i in range(4):
            ry = 140 + i * 66
            if 230 <= x <= 710 and ry <= y <= ry + 46:
                self.app.settings_sel = i
                self.handle_event(pygame.event.Event(
                    pygame.KEYDOWN, key=pygame.K_RETURN))
                return

    def draw(self, surface: pygame.Surface) -> None:
        app = self.app
        ui.draw_settings(surface, app.assets, app.settings_sel, app.settings)
