"""英雄和敌人使用的伤害计算及攻击窗口。"""
from __future__ import annotations

from dataclasses import dataclass, field

from .assets import Clip


def physical_damage(attack: float, defense: float) -> int:
    return max(1, int(round(attack - defense)))


@dataclass
class Hit:
    """一次攻击中的一个有效命中窗口。"""
    start: float
    end: float
    mult: float = 1.0
    fixed: int = 0
    kind: str = "physics"
    kb: tuple[float, float] = (0, 0)
    interval: float = 4 / 24
    hit_max: int = 1
    stage: int = 0


@dataclass
class Action:
    name: str
    clip: Clip
    hits: list[Hit] = field(default_factory=list)
    dash: float = 0.0
    invuln: float = 0.0
    projectile: bool = False
    aoe: float = 0.0
    heal: bool = False
    on_finish: str = ""
