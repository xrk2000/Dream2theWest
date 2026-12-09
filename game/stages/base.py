"""活动场景的输入分发与帧更新接口。"""
from __future__ import annotations

from typing import TYPE_CHECKING

import pygame

if TYPE_CHECKING:
    from ..app import GameApp


POINTER_EVENTS = (pygame.MOUSEMOTION, pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP)


class Stage:
    def __init__(self, app: GameApp):
        self.app = app

    def update(self, dt: float, keys, events) -> None:
        self.tick(dt)
        for event in events:
            if self.app.current_stage is not self:
                break
            if event.type in POINTER_EVENTS:
                self.handle_mouse(event)
            else:
                self.handle_event(event)

    def tick(self, dt: float) -> None:
        pass

    def handle_event(self, event: pygame.event.Event) -> bool:
        return False

    def handle_mouse(self, event: pygame.event.Event) -> None:
        if event.type == pygame.MOUSEBUTTONDOWN and getattr(event, "button", 1) == 1:
            self.click(event.pos)

    def click(self, pos: tuple[int, int]) -> None:
        pass

    def draw(self, surface: pygame.Surface) -> None:
        raise NotImplementedError
