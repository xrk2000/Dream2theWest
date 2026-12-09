"""应用场景注册表。"""
from __future__ import annotations

from typing import TYPE_CHECKING

from .base import Stage
from .battle import ArenaStage, BattleStage, ResultStage
from .campaign import EndingStage, InventoryStage, MapStage, OpeningStage, SkillsStage
from .menus import AboutStage, HelpStage, HeroesStage, SettingsStage, SlotsStage, TitleStage

if TYPE_CHECKING:
    from ..app import GameApp


def create_stages(app: GameApp) -> dict[str, Stage]:
    return {
        "title": TitleStage(app),
        "slots": SlotsStage(app),
        "heroes": HeroesStage(app),
        "help": HelpStage(app),
        "about": AboutStage(app),
        "settings": SettingsStage(app),
        "opening": OpeningStage(app),
        "ending": EndingStage(app),
        "inventory": InventoryStage(app),
        "skills": SkillsStage(app),
        "map": MapStage(app),
        "arena": ArenaStage(app),
        "battle": BattleStage(app),
        "result": ResultStage(app),
    }
