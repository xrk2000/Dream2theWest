"""剧情、地图、背包和技能页的场景流程。"""
from __future__ import annotations

import pygame

from .. import ui
from ..skills import normalize
from .base import Stage


class OpeningStage(Stage):
    def tick(self, dt: float) -> None:
        app = self.app
        if app.opening is not None:
            app.opening.update(dt)
            if app.opening.finished:
                # 开场播放结束会发出“开场结束”事件，且从不写存档；
                # 本次会话的已看标记在 to_opening() 里就已设置。
                app.opening = None
                app.to_map()
                return

    def handle_event(self, event: pygame.event.Event) -> bool:
        app = self.app
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            # 开场动画本身带一个真实的跳过按钮；本实现同样接受点击该按钮，
            # 回车/退出键也仍然可以跳过。
            if app.opening is not None and ui.OPENING_SKIP_RECT.collidepoint(event.pos):
                app.opening.skip()
                app.opening = None
                app.to_map()
                return True
            return False
        if event.type != pygame.KEYDOWN:
            return False
        # 跳过开场：停止开场音乐，发出“开场结束”事件并移除自身。
        # 此过程不写存档；收到开场结束事件后进入地图。
        if app.opening is not None:
            app.opening.skip()
        app.opening = None
        app.to_map()
        return True

    def click(self, pos: tuple[int, int]) -> None:
        self.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN))

    def draw(self, surface: pygame.Surface) -> None:
        app = self.app
        if app.opening is not None:
            app.opening.draw(surface)
            ui.draw_opening_skip_button(surface, app.assets)
        else:
            ui.draw_opening(surface, app.assets,
                            (app.save_data or {}).get("hero", "wukong"),
                            app.opening_page)


class EndingStage(Stage):
    def tick(self, dt: float) -> None:
        app = self.app
        if app.ending is not None:
            app.ending.update(dt)
            if app.ending.finished:
                # 结束画面播到最后一帧会自动走完：先销毁结束画面，
                # 再进入关卡完成流程并切到选关地图。
                # 这个切换不需要玩家按键。
                app.ending_done = True
                app.ending = None
                app.to_map()
                return

    def handle_event(self, event: pygame.event.Event) -> bool:
        app = self.app
        if event.type == pygame.KEYDOWN:
            if app.ending is not None:
                app.ending.skip()
            app.ending_done = True
            app.ending = None
            app.to_map()
        return True

    def click(self, pos: tuple[int, int]) -> None:
        self.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN))

    def draw(self, surface: pygame.Surface) -> None:
        app = self.app
        if app.ending is not None:
            app.ending.draw(surface)
        else:
            # 仅在结局素材缺失时使用的兜底：退化为纯代码绘制结局画面。
            ui.draw_ending(surface, app.assets,
                           (app.save_data or {}).get("hero", "wukong"))


class InventoryStage(Stage):
    def tick(self, dt: float) -> None:
        self.app.backpack.update(dt)

    def handle_event(self, event: pygame.event.Event) -> bool:
        return self.app.backpack.handle_event(event)

    def handle_mouse(self, event: pygame.event.Event) -> None:
        self.app.backpack.handle_mouse(event)

    def draw(self, surface: pygame.Surface) -> None:
        app = self.app
        if app.battle is not None and app.menu_back == "battle":
            app.battle.draw(surface)
        app.backpack.draw(surface)


class SkillsStage(Stage):
    def tick(self, dt: float) -> None:
        app = self.app
        if app.skill_page is not None:
            app.skill_page.update(dt)

    def handle_event(self, event: pygame.event.Event) -> bool:
        app = self.app
        if app.skill_page is None:
            return False
        return app.skill_page.handle_key(event)

    def handle_mouse(self, event: pygame.event.Event) -> None:
        app = self.app
        if app.skill_page is not None:
            app.skill_page.handle_mouse(event)

    def draw(self, surface: pygame.Surface) -> None:
        app = self.app
        if app.skill_page is not None:
            app.skill_page.draw(surface)
        else:
            # 旧存档或状态切换不完整时的兜底：直接内联绘制技能商店。
            data = app.save_data or {}
            hero = data.get("hero", "wukong")
            ui.draw_skill_shop(surface, app.assets, hero,
                               normalize(hero, data.get("player", {}).get("skills")),
                               int(data.get("soul", 0)), app.skill_sel,
                               app.skill_msg, app.skill_tab)


class MapStage(Stage):
    def update(self, dt: float, keys, events) -> None:
        app = self.app
        scene = app._ensure_map_scene()
        scene.update(dt)
        for event in events:
            if app._pointer_locked and event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
                continue
            scene.handle_event(event)
            if app.current_stage is not self:
                break
        app._pointer_locked = False

    def draw(self, surface: pygame.Surface) -> None:
        self.app._ensure_map_scene().draw(surface)
