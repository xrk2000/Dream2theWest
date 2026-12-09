"""保留旧版角色、敌人及战斗工具的导入路径。"""
from .combat import Action, Hit, physical_damage
from .constants import LOGIC_DT as FRAME_DT
from .enemies import MONSTER_DEFS, MONSTER_STATS, BossHand, Monster, MonsterBullet
from .physics import apply_physics, body_rect
from .player import (
    FATHER_FRAMES, FATHER_INTERVAL_MS, FATHER_TOTAL, HERO_COLLISION_BOTTOM,
    HERO_MANIFEST_ANCHOR, LEVEL_EXP, GxpAfterimage, Player, Shadow, hero_stats,
    wukong_stats,
)
