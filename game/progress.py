"""地图解锁与战斗结算规则，读写现有存档字典。"""
from __future__ import annotations

from typing import TYPE_CHECKING

from .constants import MAIN_LEVELS
from .items import MAX_BAG

if TYPE_CHECKING:
    from .world import World


def frontier_from_cleared(cleared) -> tuple[int, int]:
    done = set(cleared or ())
    level_id = next((lid for lid in MAIN_LEVELS if lid not in done), MAIN_LEVELS[-1])
    stage, level = level_id.split("-")
    return int(stage), int(level)


def campaign_progress(data: dict) -> tuple[int, int]:
    """合并存档记录的进度和旧版已通关列表。"""
    derived = frontier_from_cleared(data.get("cleared_levels"))
    try:
        stage = int(data.get("cur_stage", 0))
        level = int(data.get("cur_level", 0))
    except (TypeError, ValueError):
        return derived
    if 1 <= stage <= 4 and 1 <= level <= 3:
        return max((stage, level), derived)
    return derived


def collect_battle_rewards(data: dict, battle: World) -> None:
    # 魂在拾取时就可能写入当前存档，功勋则在离开战斗时结算。
    if getattr(battle, "soul_data", None) is not data:
        data["soul"] = int(data.get("soul", 0)) + int(getattr(battle, "soul_gain", 0))
    data["gongxun"] = int(data.get("gongxun", 0)) + int(getattr(battle, "gongxun", 0))
    battle.soul_gain = 0
    battle.gongxun = 0


def record_clear(data: dict, battle: World) -> None:
    stage, level = campaign_progress(data)
    lid = battle.level.id
    cleared = list(data.get("cleared_levels", []))
    if lid not in cleared:
        cleared.append(lid)
    if lid == MAIN_LEVELS[-1] and stage == 4:
        stage, level = 4, 1
    elif lid == f"{stage}-{level}" and lid in MAIN_LEVELS:
        next_id = MAIN_LEVELS[MAIN_LEVELS.index(lid) + 1]
        stage, level = map(int, next_id.split("-"))
    data.update(cleared=True, level_id=lid, cleared_levels=cleared,
                cur_stage=stage, cur_level=level)

    player = battle.player
    data["hero"] = player.hero
    data["player"] = {
        "hero": player.hero, "equipment": player.equipment, "skills": player.skills,
        "level": player.level_no, "exp": player.exp,
        "hp": player.max_hp, "max_hp": player.max_hp,
        "mp": player.max_mp, "max_mp": player.max_mp,
    }
    data["inventory"] = list(getattr(battle, "inventory", data.get("inventory", [])))[:MAX_BAG]
    collect_battle_rewards(data, battle)
