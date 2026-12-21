"""英雄的成长、输入、动作与绘制。"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

import pygame

from . import tang
from .action_data import ActionDB, ActionDef
from .assets import Animation, Assets, Clip
from .combat import Action, Hit, physical_damage
from .constants import HitKey, JUMP_SPEED, RUN_SPEED, WALK_SPEED, next_hit_ns
from .frame_action import FrameAction
from .items import appearance_id, bonuses
from .level import Level
from .paperdoll import action_layer_overrides
from .physics import apply_physics, body_rect
from .skills import normalize, passive_bonus


LEVEL_EXP = [135, 145, 155, 165, 175, 185, 625, 675, 725, 775,
             825, 875, 1950, 2050, 2150, 2250, 2350, 2450, 5000]

# 英雄碰撞椭圆中心相对脚底的高度（像素）。角色贴图原始尺寸 100x90，
# 缩放系数 0.45/1.0001，纵向平移量按英雄区分：悟空 -0.05、唐僧 -4.2。
# 纸娃娃动画的锚点在根节点 +45 px 处；因此把根节点画在
# ``foot_y - collision_bottom`` 位置再叠加 45，即可得到正确的落地对齐。
HERO_COLLISION_BOTTOM = {"wukong": 44.95, "tangseng": 40.8}
HERO_MANIFEST_ANCHOR = 45.0

# ---- 人物连击保护（father / 霸体）：挂在本方角色上的常驻增益效果，
# 连续受击 5 次后触发 48 帧（2.0 秒）免伤与红/蓝辉光；
# 相邻两次受击间隔 ≥1000 ms 则计数清零；竞技场模式下不生效。
FATHER_TOTAL = 5            # 触发霸体所需的连续受击次数，累计满 5 次即触发
FATHER_FRAMES = 48          # 免伤持续 48 帧，按 24 帧/秒计为 2.0 秒
FATHER_INTERVAL_MS = 1000   # 计数清零间隔：两次受击相隔 ≥1 s 就把累计数清零


def hero_stats(hero: str, level: int) -> dict:
    """按等级计算英雄基础属性（沿用逐级成长公式）。"""
    level = max(1, int(level))
    exp_need = LEVEL_EXP[level - 1] if level <= 19 else 5000 + (level - 19) * 5000
    if hero == "tangseng":
        return {
            "max_hp": 50 + 20 * (level - 1),
            "max_mp": 100 + 40 * (level - 1),
            "atk_min": 12 + 8 * (level - 1),
            "atk_max": 12 + 8 * (level - 1),
            "defense": max(0, level - 1),
            "exp_need": exp_need,
        }
    max_hp = 80 + 50 * (level - 1)
    max_mp = 50 + 20 * (level - 1)
    atk_min = 10 + 5 * (level - 1)
    atk_max = 14 + 5 * (level - 1)
    if level < 15:
        defense = 2 + 2 * (level - 1)
    else:
        defense = 2 + 2 * (14 - 1) + (level - 14) * 5
    return {
        "max_hp": max_hp, "max_mp": max_mp, "atk_min": atk_min, "atk_max": atk_max,
        "defense": defense, "exp_need": exp_need,
    }


def wukong_stats(level: int) -> dict:
    return hero_stats("wukong", level)


@dataclass
class GxpAfterimage:
    """一帧残影快照（位图 + 坐标 + 已存活时长）。"""

    surface: pygame.Surface
    x: float
    y: float
    age: float = 0.0
    blend_snapshot: object | None = None

    @property
    def alpha(self) -> int:
        # 默认缓出曲线：1-(1-t)^2，透明度随存活时间平方衰减。
        p = min(1.0, max(0.0, self.age))
        return int(255 * (1.0 - p) ** 2)


# 幻影甘露的残影生成帧：技能动作共 50 帧，加血动作占 34 帧，故从第 16 帧起生成残影。
_SHADOW_CURE_FRAME = 16


@dataclass
class Shadow:
    """唐僧的纯黑剪影分身。

    * 存活 192 帧，到时自动消失；
    * ``action`` 为 ``"walk"`` 时以 8 px/帧朝召唤时的朝向移动，
      左右边界为屏幕 ``[20,920]``，撞到即停；
    * 释放冰柱或加血技能后转为静止，动作分别停留 50 帧；
    * 不进入英雄数组，也没有近战判定循环 → 怪物不会把它当目标，
      它也不会产生近战伤害。
    """

    x: float
    y: float
    facing: int = 1
    source: "Player | None" = None
    frames: int = 0
    action: str = ""              # 空串表示行走，另可为 "hit3" / "hit5"
    action_frames: int = 0
    attack_id: int = 0            # 攻击编号，初值 0 且永不自增
    # 幻影是独立的英雄实例，拥有自己的一份身份命名空间。
    hit_ns: int = field(default_factory=next_hit_ns)
    is_gxp: bool = False          # 分身不参与幻影甘露增益，恒为 False
    anim: Animation | None = None
    w: int = 45
    h: int = 90
    collision_bottom: float = 40.8   # 与唐僧本体相同的碰撞椭圆，脚底偏移 40.8
    vx: float = 0.0
    vy: float = 0.0
    on_ground: bool = False
    support_y: float = 0.0
    support_wall: object | None = None
    dead: bool = False

    @property
    def hit_rect(self) -> pygame.Rect:
        return body_rect(self.x, self.y, self.w, self.h)

    @property
    def clip_name(self) -> str:
        return tang.SHADOW_CLIPS.get(self.action, "shadow_walk")

    @property
    def damage_owner(self) -> "Player | None":
        """伤害计算取召唤者（英雄）的攻击力与幻影甘露增益。"""
        return self.source


class Player:
    def __init__(self, assets: Assets, level: Level, saved: dict | None = None):
        self.assets = assets
        self.level = level
        self.saved = saved or {}
        # 世界反向引用（World/ArenaWorld 构造后绑定）：技能引爆的实体是同步
        # 生成的，按键处理里必须立刻拿到 world 才能挂到正确场景。
        self.world = None
        self.hero = str(self.saved.get("hero", "wukong"))
        self.level_no = int(self.saved.get("level", 1))
        self.exp = int(self.saved.get("exp", 0))
        # 经验值一变就要立刻写回实时存档对象，所以 World 把这里接到
        # 存活的 save_data 上（这样死亡或退出后经验也不会丢）。
        self.on_exp_change = None
        stats = hero_stats(self.hero, self.level_no)
        self.equipment = dict(self.saved.get("equipment") or {})
        self.skills = normalize(self.hero, self.saved.get("skills"))
        self.equip_bonus = bonuses(self.equipment)
        # 纸娃娃外观帧号：按当前装备的服装、武器查表得到
        self.cloth_id = appearance_id(self.equipment.get("zbfj"))
        self.weapon_id = appearance_id(self.equipment.get("zbwq"))
        pb = passive_bonus(self.hero, self.skills)
        self.crit = max(0.0, min(1.0, float(self.equip_bonus.get("crit", 0)) + pb["crit"]))
        self.miss = max(0.0, min(0.6, float(self.equip_bonus.get("miss", 0))))
        self.hp_regen = int(self.equip_bonus.get("hp_regen", 0)) + pb["hp_regen"]
        self.mp_regen = int(self.equip_bonus.get("mp_regen", 0)) + pb["mp_regen"]
        self.max_hp = int(stats["max_hp"]) + pb["hp"] + self.equip_bonus["hp"]
        self.max_mp = int(stats["max_mp"]) + pb["mp"] + self.equip_bonus["mp"]
        self.hp = int(self.saved.get("hp", self.max_hp))
        self.hp = max(1, min(self.hp, self.max_hp))
        # 恢复计数（T15 B-10）：自然回血、回蓝每 24 帧结算一次。
        self.regen_count = 0
        self.mp = int(self.saved.get("mp", self.max_mp))
        self.mp = max(0, min(self.mp, self.max_mp))
        self.defense = int(stats["defense"]) + self.equip_bonus["def"]
        self.exp_need = stats["exp_need"]
        self.atk_min = int(stats["atk_min"]) + self.equip_bonus["atk"]
        self.atk_max = int(stats["atk_max"]) + self.equip_bonus["atk"]

        self.collision_bottom = HERO_COLLISION_BOTTOM.get(self.hero, 45.0)
        self.x, self.y = (float(level.player_start[0]), float(level.player_start[1]))
        self.support_y = float(level.ground_y)
        self.support_wall = None
        self.spawn_x, self.spawn_y = self.x, self.y
        self.vx = self.vy = 0.0
        self.camera_speed = 0.0
        self.w, self.h = 45, 90
        self.facing = 1
        self.on_ground = True
        self.jumps = 0
        self.running = False
        self.run_timer = 0.0
        self.double_count = 0
        self.last_dir_tap = 0
        self.last_tap = {"left": -10.0, "right": -10.0}
        self.state = "idle"
        self.anim = Animation(self._clip("wait"), loop=True)
        # 动作帧数据表（data/actions.json）：帧号、判定盒与帧事件
        self.action_db = ActionDB.load()
        self.frame_action = FrameAction(self.action_db, self.hero)
        self.action_after: list[str] = []
        self.action_gravity: float | None = None
        self.action_locked = False
        self.clock = 0.0
        self.timers = 0.0          # 当前动作剩余计时，单位=帧
        self.can_next = True       # 是否允许接下一段动作
        self.hit_num = 1           # 悟空连招段数
        self.last_attack_clock = -10.0
        self.charge_frames = 0     # 唐僧 hit2 蓄力帧
        self.round_active = False  # 唐僧 hit4 的圆形判定实体是否已就位
        self.hit4_detonate_requested = False
        self.hit10_hold = 0       # 火魔斩第 2 段的 13 帧落地停顿
        self.hit10_serial = 0     # 每次火魔斩的伤害实体命名空间
        self.hit10_target = None  # 当前被抓住的怪物
        self.hit10_flushed = False  # 第 47 帧终结段是否已结算（防重）
        self.hit10_landed = False   # 落地段是否已结算（防重）
        self.last_hit = ""
        self.base_power_hit = 0.0
        self.combo = 0
        self.combo_timer = 0.0
        self.attack_time = 0.0
        self.attack: Action | None = None
        self.hit_stages: set[int] = set()
        self.queued_attack = False
        self.skill_cd = 0.0
        self.invuln = 0.0
        self.hurt_timer = 0.0
        self.hurt_elapsed = 0.0
        self.dead = False
        self.hidden = False
        # 抓取类技能 hit5：被抓住期间角色隐藏，直到释放流程结束才重新显示。
        self.hidden_in_grab = False
        self.death_timer = 0.0
        self._dead_fx = False
        self.flash = 0.0
        self.attack_id = 0
        # ---- 水幻影：英雄身上的 shadow 字段只是可指挥、可换位的
        # 引用；幻影实例本身独立存在于场景中（存活 192 帧 / 冰柱 50 / 加血 50）。
        self.shadow: Shadow | None = None        # 引用（指挥或换位后置为 None）
        self.shadows: list[Shadow] = []          # 场上全部存活的幻影实例
        self._tang_release_pending = False       # 松开 J 后：下一帧恢复身体动画播放
        self._charge_bar_alpha = 0.0             # 蓄力条 0.5 秒淡入/淡出
        self._charge_bar_flicker = 0             # 满槽颜色按 24Hz 逐帧交替闪烁
        # 怒气槽取值是 0..100 的整数，必须保持整数语义：
        # 这样 99+1 恰好到 100，而 99+2 会被拒绝（上限判断是 ``<= 100``）；
        # 两个浮点累加器分别实现每秒 1 点的自然流失，
        # 以及 GXP 开启期间额外每秒 6 点的流失。
        self.gxp = 0
        # 怒气流失与幻影计数都是 24 Hz 的逐帧计数器；
        # 这里保留整数计数加一个帧累加器，
        # 让 60 Hz 的调用方仍按 24 帧/秒的节奏推进。
        self.gxp_tick_acc = 0.0
        self.gxp_shadow_count = 0
        self.gxp_natural_count = 0
        self.gxp_afterimages: list[GxpAfterimage] = []
        self.gxp_glow_blur = 15
        self.gxp_glow_alpha = 1.0
        self.gxp_glow_started = False
        # 怒气特效冻结的 1 秒内为 False：此时不推进特效动画，
        # 所以光晕要等冻结结束后才开始实时播放。
        self.gxp_visual_active = True
        self._gxp_glow_cache: dict[tuple, pygame.Surface] = {}
        self._round_mc_cache: dict[tuple, tuple] = {}
        self.is_gxp = False
        self.j_hold = 0.0
        self.water_stage = 0
        self.miss_timer = 0.0
        self.drop_timer = 0.0
        self.air_walk_until_land = False
        # 怪物身上的持续状态效果：中毒与冰冻。
        self.effects: list[dict] = []
        self.frozen = False
        self.grabbed = False
        self.immune = False
        # 命中身份（名字 + attack_id）：被其它攻击者打中时用
        # (攻击者 hit_ns, attack_id, stage) 三元组去重（见 take_damage）。
        self.hit_ns = 1                  # 英雄命中命名空间 = "1"/"2"（由 World/Arena 创建时赋值）
        self.hit_ids: set[HitKey] = set()
        # 最近一次 take_damage 的拦截原因（T2 round-2 F1/F3）："" = 真实结算，
        # 其它值 = "dead" / "immune" / "grabbed" / "dedupe" / "father" / "miss"。
        # 子弹/怪物子弹据此区分"不消耗"（father/无敌/去重）与"消耗+登记"（miss）。
        self.hit_block = ""
        # ---- father / 霸体（常驻的 "father" 效果，见模块常量）----
        self.father_frames = 0           # 霸体剩余帧数
        self.father_hits = 0             # 霸体已承受的命中次数
        self.last_be_hit_ms = 0          # 上次被击中的时间戳（毫秒）
        self.has_father_effect = True    # 初始自带霸体（个别模式除外）
        self._father_glow_cache: dict[tuple, pygame.Surface] = {}

    # ------------------------------------------------------------------ 动画片段
    def _clip(self, name: str) -> Clip:
        return self.assets.clips.get(f"{self.hero}/{name}") or self.assets.clips[f"wukong/{name}"]

    @property
    def body(self) -> pygame.Rect:
        return body_rect(self.x, self.y, self.w, self.h)

    @property
    def hit_rect(self) -> pygame.Rect:
        """英雄碰撞椭圆的轴对齐包围盒（竞技场里唐僧技能打 P1/P2 时用）。"""
        return self.body

    def attack_rect(self, aoe: float = 0.0) -> pygame.Rect:
        """``player_attack_hit`` 的默认近战判定矩形（无逐帧 stick 时）。

        仅用于**没有逐帧 body.stick 数据**的动作（唐僧普攻等）。
        顶边以 root 为基准（武器框本就相对 root 定义）；底边贴地时盖到脚下，
        空中用统一的有界下探（见 :meth:`_bounded_reach`）。
        """
        if aoe:
            return pygame.Rect(round(self.x - aoe), round(self.y - self.h - 60),
                               round(aoe * 2), round(self.h + 80))
        top = round(self.root_y - 104)
        bottom = round(self._bounded_reach())
        height = max(1, bottom - top)
        if self.facing > 0:
            return pygame.Rect(round(self.x + 4), top, 96, height)
        return pygame.Rect(round(self.x - 100), top, 96, height)

    def _bounded_reach(self) -> float:
        """无逐帧 stick 时的近战框下沿（唐僧 ``attack_rect`` 兜底）。

        v2 #3 修正了 wukong 的逐帧 stick 数据后，v1 B-2 的"补大命中框"
        （``_stick_envelope``/``root+140``）不再是 wukong 的判定路径；
        这里只保留给**没有逐帧 stick 数据**的调用（唐僧普攻）。
        """
        if not self.on_ground:
            return float(self.root_y + 140.0)
        return float(self.y - 20.0)

    @property
    def stick_rect_now(self) -> pygame.Rect | None:
        """当前帧的攻击判定框（世界坐标），对应 ``hero.body.stick``。

        可击落敌方子弹的命中判据：子弹包围盒与本帧攻击框相交。
        判断时**任意**攻击动作的当帧攻击框都算数，
        与英雄放的是哪一招无关。
        逐帧动作（悟空连招/技能、唐僧普攻）用 ``frame_action.stick_box``；
        没有逐帧 stick 数据的远程/法术招（唐僧）用 :meth:`attack_rect` 兜底。
        非攻击/施法状态返回 ``None``（走路撞到子弹不算"攻击命中"）。
        """
        if self.state not in ("attack", "skill"):
            return None
        if self.using_frame_action:
            box = self.frame_action.stick_box(self.facing)
            if box is not None:
                x0, x1, y0, y1 = box
                return pygame.Rect(round(self.x + x0),
                                   round(self.y - 45 + y0),
                                   max(1, round(x1 - x0)),
                                   max(1, round(y1 - y0)))
            if self.frame_action.action is not None and self.frame_action.action.sticks:
                # 逐帧动作里该帧本来就没有判定框（本实现同样返回 None）。
                return None
        return self.attack_rect()

    @property
    def damage_owner(self) -> "Player":
        """子弹伤害/无双归属：英雄就是自己（幻影见 ``Shadow.damage_owner``）。"""
        return self

    def _skill(self, index: int) -> dict:
        return self.assets_skills[index]

    @property
    def assets_skills(self) -> list[dict]:
        from .skills import SKILLS
        return SKILLS[self.hero]["active"]

    def learned(self, index: int) -> bool:
        return bool(self.skills["active"][index])

    @property
    def hit_sound(self) -> str:
        """怪物被攻击时按攻击者职业播放的受击音效（不含死亡音效）。"""
        return "BeattackByRole1" if self.hero == "wukong" else "BeattackByRole2"

    # ------------------------------------------------------------------ 输入
    def tap_direction(self, direction: int, now: float) -> None:
        key = "right" if direction > 0 else "left"
        if self.last_dir_tap and self.last_dir_tap != direction:
            self.double_count = 0
        if now - self.last_tap[key] < 0.5:      # 500 毫秒内二次点按同方向视为双击
            self.double_count = 1
            self.running = True
        self.last_tap[key] = now
        self.last_dir_tap = direction

    @property
    def draw_offset(self) -> int:
        """从脚底换算到纸娃娃锚点（锚点在 root 上方 45 px）。

        纸娃娃动画素材导出时统一以 ``anchor_y = root + 45`` 作为锚点。
        把 root 画在 ``foot_y - collision_bottom`` 处，再加上清单里的
        锚点，悟空（44.95）与唐僧（40.8）就能得到一致的对位结果，
        无需再为每个角色单独调偏移。

        这里刻意不加 ``ground_art_delta``：它描述的是绘制草地顶部与
        碰撞顶部之间的差；角色 root 始终对齐碰撞线，
        让草叶自然盖住脚面。
        加上它会让每个角色按关卡抬高 2.5~10 px，
        反而与截图对不上。
        """
        return int(round(-self.collision_bottom + HERO_MANIFEST_ANCHOR))

    @property
    def root_y(self) -> float:
        """角色 root 原点（= 脚底线 − collision_bottom，比脚底高约 45 px）。

        渲染用的角色 y 就是 root；灵魂吸收、攻击判定等
        都以 root 为基准（T15 B-2/B-12）。
        `draw_offset = -collision_bottom + HERO_MANIFEST_ANCHOR(45)`，
        两者的 45 px 偏移量一致。
        """
        return float(self.y - self.collision_bottom)

    # ------------------------------------------------------- 帧动作
    @staticmethod
    def _key_down(keys, code: int) -> bool:
        try:
            return bool(keys[code])
        except (KeyError, IndexError, TypeError):
            return False

    @property
    def using_frame_action(self) -> bool:
        return (self.state in ("attack", "skill")
                and self.frame_action.action is not None
                and not self.frame_action.finished)

    def hit10_stage_id(self, key: str) -> int:
        """火魔斩单次伤害实体的去重键。

        这段连招会生成三个各自命名的弹体，因此每个都有独立的攻击编号；
        而英雄本身并没有为这段连招递增攻击编号。
        若直接用 ``player.attack_id``，会与上一段 hit8 的第 0 段撞号，
        导致抓取目标的伤害被静默丢掉；
        因此改为把施放序号与实体序号编码进键值。
        """
        index = {"hit10-1": 0, "hit10-3": 1, "hit10-2": 2}[key]
        return 1000 + self.hit10_serial * 3 + index

    def start_action(self, name: str, *, timer: int | None = None,
                     attack_id: bool = True, state: str = "attack",
                     mp: int = 0) -> None:
        """开始一个由数据表驱动的动作（设计文档 §13.5）。

        ``attack_id`` 表示动作开始时是否推进攻击编号；
        注意 hit9/hit10 这类动作是刻意不递增编号的。
        """
        adef = self.action_db.for_hero(self.hero).get(name)
        self.frame_action.play(name)
        self.action_clock = 0.0
        self.action_first_tick = True
        self.action_gravity = None
        self.action_locked = False
        self.state = state
        self.attack_time = 0.0
        self.hit_stages.clear()
        self.queued_attack = False
        self.round_active = False
        self.hit10_hold = 0
        self.hit10_flushed = False
        self.hit10_landed = False
        self._release_hit10_target()
        self.last_hit = name
        self.vx = 0.0
        if attack_id:
            self.attack_id += 1
        self.timers = float(adef.timers if timer is None else timer)
        if mp:
            self.mp = max(0, self.mp - mp)
        self.anim.play(self._clip(name), loop=adef.loop, restart=True)
        # T15 B-2：hit1/hit2 在腾空时会把动作切换到 "jump1"（空中攻击）。
        # 本实现的 jump1 没有逐帧判定数据 ⇒ 视觉切到 jump1，
        # 判定仍沿用本段的判定盒（数据补齐前记为已知缺口）。
        self.anim.time = 0.0
        self.attack = Action(name, self._clip(name), [],
                             dash=0.0, invuln=0.0,
                             projectile=(self.hero == "tangseng"),
                             heal=(name == "hit5"))
        self.base_power_hit = self._expected_power(adef)

    def _expected_power(self, adef: ActionDef) -> float:
        spec = adef.damage or {}
        fixed = float(spec.get("fixed", 0) or 0)
        if fixed:
            return fixed * (1.5 if self.is_gxp else 1.0)
        mult = float(spec.get("mult", 1.0))
        avg = (self.atk_min + self.atk_max) / 2.0 * mult
        return avg * (1.5 if self.is_gxp else 1.0)

    def roll_damage(self, mult: float = 1.0, fixed: float = 0.0,
                    crit: bool = True) -> tuple[int, float]:
        """返回（实际伤害骰值, 用于怒气槽估算的期望伤害）。"""
        expected = (fixed if fixed else (self.atk_min + self.atk_max) / 2.0 * mult)
        raw = fixed if fixed else random.randint(self.atk_min, self.atk_max) * mult
        if crit and not fixed and random.random() < self.crit:
            raw *= 2.0
        if self.is_gxp:
            raw *= 1.5
            expected *= 1.5
        return max(1, int(raw)), expected

    def _end_action_to(self, target: str) -> None:
        self.frame_action.finished = True
        self.attack = None
        self.action_gravity = None
        self.action_locked = False
        self.round_active = False
        self.hit10_hold = 0
        self._release_hit10_target()
        if target in ("jump1", "jump2", "jump3"):
            self.state = "jump"
            self.on_ground = False
            self.air_walk_until_land = False
            self.anim.play(self._clip(target), loop=False, restart=True)
        elif target == "walk":
            self.state = "idle"
            self.air_walk_until_land = not self.on_ground
        elif target == "run":
            self.state = "idle"
            self.running = True
            self.air_walk_until_land = not self.on_ground
        else:
            self.state = "idle"
            self.air_walk_until_land = not self.on_ground
            self.anim.play(self._clip("wait"), loop=True, restart=True)

    def _choose_fallback(self, fallback: dict, keys) -> str:
        if not self.on_ground and fallback.get("sky"):
            return str(fallback["sky"])
        moving = (self._key_down(keys, pygame.K_a) or self._key_down(keys, pygame.K_d))
        if moving and fallback.get("move"):
            return str(fallback["move"])
        return str(fallback.get("static", "wait"))

    def _drain_frame_events(self, events: list[dict], world, keys) -> None:
        for e in events:
            op = str(e.get("op", ""))
            if op == "sfx":
                self.assets.play(str(e.get("name", "")), 0.55)
            elif op == "attack_id":
                self.attack_id += 1
            elif op == "speed":
                sx = float(e.get("x", 0))
                if (self.frame_action.name == "hit6"
                        and self.frame_action.frame == 1 and self.is_gxp):
                    sx *= 2.0
                self.vx = self.facing * sx * 24.0
                self.vy = float(e.get("y", 0)) * 24.0
            elif op == "speed_mul":
                self.vx *= float(e.get("x", 1.0))
            elif op == "static":
                self.vx = 0.0
            elif op == "gravity":
                self.action_gravity = float(e.get("value", 0.0))
            elif op == "input_lock":
                self.action_locked = bool(e.get("value", True))
            elif op == "spawn_fx" and world is not None:
                name = str(e.get("name", ""))
                # 帧事件里的坐标以角色 root 为原点；Player.y 是脚底，
                # root = 脚底 - collision_bottom（唐僧为 40.8，R1-07）。
                scale = e.get("scale", 1.0)
                if name == "cure":
                    # GXP 状态下直接把横向、纵向缩放都设为 1.6，
                    # 不再经过 1.26 的折算。
                    scale = (1.6, 1.6) if self.is_gxp else 1.0
                    ttl = max(float(e.get("ttl", 1.2)), 34 / 24.0)
                else:
                    ttl = float(e.get("ttl", 1.2))
                fx_x = self.x + float(e.get("dx", 0))
                fx_y = tang.root_y(self) + float(e.get("dy", 0))
                heal_at = (fx_x, fx_y)
                if name == "cure":
                    # 外层治疗特效挂在 (root_x, root_y-60)，其内嵌子特效的矩阵是
                    # (-4.5,-24.5)；GXP 时外层特效的横向、纵向缩放为 1.6，
                    # 内嵌偏移也随之放大 1.6 倍：
                    #   内嵌子特效原点 = (root_x, root_y-60) + 1.6×(-4.5,-24.5)
                    #   代入后为 (root_x-7.2, root_y-99.2)，即再向左上偏移。
                    # 治疗点仍取外层特效的位置（修复方案 B4b，
                    # GXP 缩放见 R4-01）。
                    scale_off = 1.6 if self.is_gxp else 1.0
                    fx_x -= 4.5 * scale_off
                    fx_y -= 24.5 * scale_off
                world.add_effect(name, fx_x, fx_y, self.facing,
                                 ttl=ttl, scale=scale)
                if name == "cure":
                    # 内嵌治疗子特效在起手时独立加入场景：它的第 34 帧
                    # 派发治疗事件，与英雄当前动作无关（方案 §7.7 / R1-02）。
                    world.add_tang_cure(self, heal_at[0], heal_at[1])
            elif op == "fall_check":
                if not self.on_ground and self.vy > 0:
                    self.state = "jump"
                    self.anim.play(self._clip("jump3"), loop=False, restart=True)
                    self.frame_action.finished = True
                    self.attack = None
            elif op == "fire_dash":
                self.vx = self.facing * 45.0 * 24.0
                self.invuln = max(self.invuln, 12 / 24.0)
                self.immune = True
                if world is not None:
                    world.add_effect("hit7_fire", self.x, self.y, self.facing)
            elif op == "freeze":
                self.frame_action.freeze()
            elif op == "tang_charge_check":
                # 蓄力判定：已学会第一技能、蓝量足够且 J 仍按住
                if (self.learned(0) and self.mp >= tang.CHARGE_MP
                        and self._key_down(keys, pygame.K_j)):
                    # 蓄力后的动作不另写计时，直接沿用 hit1 的剩余值（R1-08）。
                    self.start_action("hit2", timer=self.timers,
                                      attack_id=False, state="skill")
                    self.frame_action.freeze()
                    self.charge_frames = 0
                    return
            elif op == "tang_release" and world is not None:
                # 松手流程：先播放音效并扣蓝，再发射弹体。
                charged = self.charge_frames >= tang.CHARGE_FRAMES
                self.assets.play("Role2_hit2" if charged else "Role2_hit1", 0.55)
                if charged:
                    self.mp = max(0, self.mp - tang.CHARGE_MP)
                spec = {
                    "name": "Role2Bullet2" if charged else "Role2Bullet1",
                    "speed": 15 if charged else 8,
                    "distance": 600 if charged else 400,
                    "scale": [0.8, 1.0] if charged else [0.6, 1.0],
                    "action": "hit2" if charged else "hit1",
                    "mult": 0.2 if charged else 1.0,
                    "kind": "magic" if charged else "physics",
                    "kb": [20, -5] if charged else [4, -7],
                    "hit_max": 200 if charged else 1,
                    "interval": 4 if charged else 0,
                    "attack_range": 0 if charged else 60,
                }
                world.spawn_tang_bullet(self, spec)
            elif op == "spawn_bullet" and world is not None:
                if str(e.get("name")) == "hit10Flush":
                    # 第 47 帧终结段：一次性标记防重（hold 补偿可能已在
                    # 落地停顿结束时补触发过）。
                    if not self.hit10_flushed:
                        self.hit10_flushed = True
                        world.hit10_flush(self)
                else:
                    spec = dict(e)
                    adef = self.frame_action.action
                    dmg = (adef.damage if adef is not None else None) or {}
                    spec.setdefault("mult", float(dmg.get("mult", 1.0)))
                    spec.setdefault("kind", str(dmg.get("kind", "magic")))
                    spec.setdefault("kb", dmg.get("kb", [20, -5]))
                    spec.setdefault("hit_max", int(dmg.get("hit_max", 1)))
                    # 只有 hit1 的数据里带 attack_range: 60。
                    spec.setdefault("attack_range",
                                    float(dmg.get("attack_range", 0) or 0))
                    world.spawn_tang_bullet(self, spec)
            elif op == "hit10_grab" and world is not None:
                # 抓取前先把速度清零，再生成第一段伤害实体。
                self.vx = 0.0
                self.vy = 0.0
                if not world.hit10_grab(self):
                    self.frame_action.goto_frame(47)
                    self._drain_frame_events(
                        self.frame_action.take_events(), world, keys)
                    return
            elif op == "hit10_land" and world is not None:
                # 落地后的第一帧进入第二段伤害并冻结身体；
                # 该段固定持续 13 帧，随后强制把身体推进到第 70 帧，
                # 第 70 帧起继续正常的收招与落地流程。
                # 落地段防重用一次性标记（last_hit 会被终结段/兜底路径
                # 相互覆盖，J 单的重复结算即由此而来）。
                if (self.on_ground and not self.hit10_landed
                        and self.hit10_hold == 0):
                    self.hit10_landed = True
                    world.hit10_land(self)
                    self.last_hit = "hit10-2"
                    self.vx = 0.0
                    self.vy = 0.0
                    self.hit10_hold = 13
                    self.anim.time = max(
                        0.0, (self.frame_action.frame - 1) / 24.0)
            elif op == "hit10_finish" and world is not None:
                self.vx = 0.0  # 第 70 帧转静态：水平速度清零
                if not self.hit10_landed:
                    self.hit10_landed = True
                    world.hit10_land(self)
                self.hit10_hold = 0
                self.action_gravity = None
                self.action_locked = False
                self.immune = False
                target = self._choose_fallback(
                    {"sky": "jump1", "static": "wait", "move": "walk"}, keys)
                self._end_action_to(target)
                return
            elif op == "round_marker":
                self.round_active = True
            elif op == "skip_to_end":
                self.frame_action.skip_to_end()
                self._drain_frame_events(self.frame_action.take_events(), world, keys)
                return
            elif op == "tang_aoe" and world is not None:
                world.spawn_tang_aoe(self)
            elif op == "tang_heal" and world is not None:
                world.tang_heal(self)
            elif op == "end":
                target = self._choose_fallback(e.get("fallback", {}) or {}, keys)
                if e.get("zero_speed"):
                    self.vx = 0.0
                self._end_action_to(target)
                return
            elif op == "stop":
                if self.state in ("attack", "skill"):
                    self._end_action_to("wait")
                return
            # 其余操作由各技能专属的逻辑处理，
            # 例如唐僧蓄力与悟空火魔斩的后续阶段。

    def _resolve_frame_stick(self, world) -> None:
        if world is None or not self.using_frame_action:
            return
        box = self.frame_action.stick_box(self.facing)
        if box is None:
            return
        adef = self.frame_action.action
        if adef is None or adef.damage is None:
            return
        spec = adef.damage
        mult = float(spec.get("mult", 1.0))
        fixed = float(spec.get("fixed", 0) or 0)
        kind = str(spec.get("kind", "physics"))
        kb = spec.get("kb", [0, 0])
        raw, expected = self.roll_damage(mult, fixed)
        # T15 B-2：命中框统一走 `stick_rect_now`（逐帧 body.stick；上挑段
        # hit3 会与 root 兜底框取并集），与"打掉子弹"共用同一来源。
        rect = self.stick_rect_now
        if rect is None:
            return
        hit = Hit(0.0, 0.0, mult=mult, fixed=int(fixed), kind=kind,
                  kb=(float(kb[0]), float(kb[1])),
                  hit_max=int(spec.get("hit_max", 1)), stage=0)
        world.player_attack_hit(self, int(raw), hit=hit, attack_id=self.attack_id,
                                rect=rect, base_power=expected)

    def _sync_camera_speed(self) -> None:
        """把本帧的水平速度同步给摄像机控制器。

        摄像机是在角色可移动性检查之后才读取水平速度的，
        因此所有会写 ``vx`` 的分支——走路/跑步、
        帧动作（hit7 1080 px/s）、旧有技能与受击击退——都必须把速度发布出来。
        被抓或死亡时保持 :meth:`_update_body` 开头写入的 0
        （转静态会清空水平速度）。
        这样摄像机就不会读到过期的速度值。
        """
        self.camera_speed = self.vx

    def _update_frame_action(self, dt: float, keys, world) -> None:
        self.attack_time += dt
        self._sync_hit10_target()
        if self.frame_action.name == "hit7" and self.invuln > 0:
            self.immune = True
        if self.frame_action.name == "hit10":
            self.immune = True
        if self.hit10_hold > 0:
            # 火魔斩落地停滞：身体在落地帧停住不动，直到该动作第 13 帧
            # 把角色切到第 70 帧。
            self.hit10_hold -= 1
            self.vx = self.vy = 0.0
            self.anim.time = max(0.0, (self.frame_action.frame - 1) / 24.0)
            apply_physics(self, dt, world.player_walls, world.level.slopes,
                          gravity_scale=0.0)
            self._sync_hit10_target()
            if self.hit10_hold == 0:
                if not self.hit10_flushed and world is not None:
                    # 落地早于第 47 帧时，下面的 goto_frame(70) 会跳过
                    # hit10Flush 帧事件——第三段（终结段）从未打出（实测
                    # 只有第一段和落地段有伤害）。这里补触发一次；
                    # 一次性标记保证 f47 已触发过时不重复结算。
                    self.hit10_flushed = True
                    world.hit10_flush(self)
                self.frame_action.goto_frame(70)
                self._drain_frame_events(
                    self.frame_action.take_events(), world, keys)
                if self.state in ("attack", "skill"):
                    target = self._choose_fallback(
                        {"sky": "jump1", "static": "wait", "move": "walk"},
                        keys)
                    self._end_action_to(target)
            self._sync_camera_speed()
            return
        if self.frame_action._frozen:
            if self._tang_release_pending:
                # 松手后的这一帧只恢复播放（即 body.play()）；f2 的结算脚本
                # 要等下一帧的帧事件。hit2 f1 的冻结事件已经执行过，
                # 必须丢掉，否则会在这里被重新冻结/多吃一帧。
                self._tang_release_pending = False
                self.frame_action.unfreeze()
                self.frame_action.take_events()
                self.action_first_tick = False
                apply_physics(self, dt, world.player_walls, world.level.slopes,
                              gravity_scale=2.5 if self.is_gxp else 1.0)
                self._sync_camera_speed()
                return
            self._tang_tick_charge(dt)
            lock_x, _ = self._tang_move_lock()
            if lock_x:
                self.vx = 0.0
            apply_physics(self, dt, world.player_walls, world.level.slopes,
                          gravity_scale=2.5 if self.is_gxp else 1.0)
            self._sync_camera_speed()
            return
        # 每个 24 Hz 逻辑 tick 只推进一个动作帧。第一个 tick 显示 f1 且
        # 只执行它的帧事件；下一个 tick 才前进到 f2。也就是“先停在首帧、
        # 等下一帧再前进”的推进方式。
        if self.action_first_tick:
            self.action_first_tick = False
        else:
            self.frame_action.advance()
            self.anim.time = max(0.0, (self.frame_action.frame - 1) / 24.0)
        self._drain_frame_events(self.frame_action.take_events(), world, keys)
        # 火魔斩连斩段：抓取成功后的空中窗口（f15/23/31/39）每 8 帧对
        # 被抓目标结算一小段物理伤害——怪物持续受击僵直被控在连斩里
        # （用户设计口径：空中不能失控；观感对齐原版 44 帧连斩刀光）。
        if (self.frame_action.name == "hit10" and world is not None
                and self.hit10_target is not None
                and self.frame_action.frame in (15, 23, 31, 39)):
            world.hit10_slash_tick(
                self, (self.frame_action.frame - 15) // 8)
        if self.state not in ("attack", "skill"):
            self._sync_camera_speed()
            return
        self._resolve_frame_stick(world)
        if self.frame_action.finished and self.state in ("attack", "skill"):
            self._end_action_to("wait")
            self._sync_camera_speed()
            return
        gravity_scale = 0.0 if self.action_gravity == 0.0 else (
            2.5 if self.is_gxp else 1.0)
        lock_x, lock_y = self._tang_move_lock()
        if lock_x:
            self.vx = 0.0
        if lock_y:
            self.vy = 0.0
            gravity_scale = 0.0
        apply_physics(self, dt, world.player_walls, world.level.slopes,
                      gravity_scale=gravity_scale)
        self._sync_hit10_target()
        self._sync_camera_speed()

    def _tang_move_lock(self) -> tuple[bool, bool]:
        """唐僧在动作帧期间的移动锁 → ``(lock_x, lock_y)``。

        * 施法悬停类动作（hit3 / hit5）= ``speed.x = speed.y = 0``：
          施法期间悬停、不能水平移动；
        * 地面施法类动作（hit1 / hit2 且 ``jumps==0``，
          以及 hit4）：
          → 只清 ``speed.x``，仍受重力；
        * 其余动作（wait/walk/run/jump/hurt 以及空中的 hit1/hit2）不锁。

        锁 y 时必须同时把 ``speed.y`` 归零，否则下一帧的重力会把它带回来
        （每个逻辑步的移动结算都要清一次）。
        """
        if self.hero != "tangseng" or not self.using_frame_action:
            return False, False
        name = self.frame_action.name
        if name in ("hit3", "hit5"):
            return True, True
        if name == "hit4":
            return True, False
        if name in ("hit1", "hit2") and self.on_ground:
            return True, False
        return False, False

    def frame_action_active(self) -> bool:
        return self.using_frame_action


    def jump(self) -> None:
        if self.dead or self.hurt_timer > 0 or self.grabbed or self.frozen:
            return
        if not self.can_next or self.using_frame_action:
            return
        if self.state in ("attack", "skill"):
            return
        if not self.on_ground and self.jumps >= 2:
            return
        if self.jumps < 2:
            self.vy = JUMP_SPEED * (1.5 if self.is_gxp else 1.0)
            self.on_ground = False
            self.jumps = 2 if self.jumps >= 1 else 1
            self.state = "jump"
            clip = self._clip("jump2" if self.jumps == 2 else "jump1")
            # 唐僧 jump1 的身体只有 2 帧且没有 stop()，因此会循环；
            # 而悟空的 jump1 在唯一一帧上显式调用了 stop()。
            loop = (self.hero == "tangseng" and self.jumps == 1)
            self.anim.play(clip, loop=loop, restart=True)
            self.can_next = False

    def normal_attack(self) -> None:
        if self.dead or self.hurt_timer > 0 or self.grabbed or self.frozen:
            return
        if not self.can_next:
            return
        if self.hero == "tangseng":
            if self.state in ("attack", "skill"):
                return
            self._start_tang_normal()
            return
        # 悟空：逐帧精确的五段普攻连击。
        now = self.clock
        if self.timers > 0:
            self.last_attack_clock = now
            return
        if not self.on_ground:
            self.hit_num = 0
            self.start_action("hit3", timer=15, attack_id=True)
            self.can_next = False
            self.last_attack_clock = now
            return
        if self.state in ("attack", "skill") and not self.frame_action.finished:
            # 只有 hit1..hit4 能被下一次普攻取消。
            if not (self.frame_action.name in ("hit1", "hit2", "hit3", "hit4")
                    and self.frame_action.frame / max(1, self.frame_action.action.frames) >= 0.7):
                return
        if self.running:
            if self.learned(1) and self.mp >= 20:
                self.mp -= 20
                self.running = False
                self.double_count = 0
                self.start_action("hit6", timer=0, attack_id=True, state="skill")
                self.can_next = False
                self.last_attack_clock = now
                return
            self.running = False
            self.double_count = 0
        prev = self.hit_num
        timer = 18 if prev == 4 else 15 if prev == 3 else 8
        if now - self.last_attack_clock > 1.0:
            self.hit_num = 1
        else:
            self.hit_num += 1
            if self.hit_num > 5:
                self.hit_num = 1
        name = f"hit{self.hit_num}"
        self.start_action(name, timer=timer, attack_id=True)
        self.can_next = False
        self.last_attack_clock = now

    def _start_tang_normal(self) -> None:
        # 普通攻击命中分支里只有 timers<=0 才能起手；否则这次输入被直接吞掉
        # （方案 §4.8 最后一行）。
        if self.timers > 0:
            return
        self.combo = 1
        self.combo_timer = 0.8
        self.charge_frames = 0
        self._charge_bar_alpha = 0.0
        self.start_action("hit1", timer=18, attack_id=True, state="attack")
        self.can_next = False

    def request_tang_release(self) -> None:
        """松开攻击键：等价于 ``body.play()``（只置标记）。

        按键抬起只恢复动作播放，f2 的结算脚本要等**下一帧**的帧事件才执行
        （方案 §4.4 / R1-08）。hit1（起手）阶段也要接收：竞技场事件循环
        先于身体更新，1 tick 快速松键的 KEYUP 到达时动作还叫 hit1，切
        hit2 冻结发生在同拍稍后的更新里（P8.7-C 病理）；此处先记
        pending——若随后进入 hit2 冻结则由 _update_body 的分支消费，
        若未进入（纯快速点按=普攻）则动作结束时由既有 reset 清掉。
        """
        if not (self.frame_action.name in ("hit1", "hit2")
                and self.state in ("attack", "skill")
                and not self.frame_action.finished):
            return
        self._tang_release_pending = True

    def release_tang_charge(self, world=None) -> None:
        """同步入口（测试/工具）：置标记并当场执行"松手后的下一帧"。

        世界/竞技场的 KEYUP 走 :meth:`request_tang_release`（真·下一帧）。
        """
        self.request_tang_release()
        if self._tang_release_pending:
            self._advance_tang_release(world)

    def _advance_tang_release(self, world=None) -> None:
        if not self._tang_release_pending:
            return
        self._tang_release_pending = False
        self.frame_action.unfreeze()
        self.action_first_tick = False
        self.frame_action.advance()
        self.anim.time = 1.0 / 24.0
        self._drain_frame_events(self.frame_action.take_events(), world, {})

    def _tang_tick_charge(self, dt: float) -> None:
        """hit2 蓄力的逐帧推进：++hit2Count，封顶蓄满所需帧数。

        这里用整数帧计数，所以每 tick 直接 +1，
        不再用浮点累加（方案 G1-2）。
        """
        if not (self.frame_action.name == "hit2" and self.frame_action._frozen):
            return
        self.charge_frames = min(30, self.charge_frames + 1)
        self.vx = 0.0

    @property
    def charge_ratio(self) -> float:
        """蓄力槽的填充比例：min(hit2Count/30, 1)。"""
        return min(1.0, self.charge_frames / 30.0)

    def _charge_bar_active(self) -> bool:
        """hit2 动作播放期间（含松手后的 f2–f9）都要画蓄力条。"""
        return (self.frame_action.name == "hit2"
                and not self.frame_action.finished
                and self.state == "skill")

    def _tick_charge_bar(self) -> None:
        """hit2 期间每个 24Hz 逻辑步推进一次蓄力条的淡入/淡出。

        * 起手后 0.5 s 内 alpha 由 0 淡入到 1（相当于 12 个逻辑步）；
        * hit2 期间 ``hit2Count`` 不回零，所以松手后 f2–f9 仍是满/部分槽；
        * hit2 结束（``hit2Count = 0``）后用 0.5 s 淡出；
        * 满槽时填充色每个逻辑步在 0x112233 / 0xAABBCC 之间切换。
        """
        if self._charge_bar_active():
            self._charge_bar_alpha = min(1.0, self._charge_bar_alpha + 1.0 / 12.0)
            if self.charge_ratio >= 1.0:
                self._charge_bar_flicker += 1
            return
        if self._charge_bar_alpha > 0.0:
            self._charge_bar_alpha = max(0.0, self._charge_bar_alpha - 1.0 / 12.0)

    def _start_combo(self, combo: int) -> None:
        self.combo = combo if 1 <= combo <= 5 else 1
        self.state = "attack"
        self.attack_time = 0.0
        self.hit_stages.clear()
        self.queued_attack = False
        self.vx = 0
        self.attack_id += 1
        clip = self._clip(f"hit{self.combo}")
        self.anim.play(clip, loop=False, restart=True)
        self.combo_timer = self.anim.clip.duration + 0.35
        kb = {1: (0.5, -3), 2: (0.5, -3), 3: (0.5, -3),
              4: (0.5, -3), 5: (25, -4)}[self.combo]
        self.attack = Action(f"hit{self.combo}", clip, [
            Hit(0.05, 0.22, 1.0, kind="physics", kb=kb,
                interval=4 / 24, hit_max=1, stage=0),
        ])
        sound = "Role1_hit1AndHit2" if self.combo <= 2 else (
            "Role1_hit3AndHit4" if self.combo <= 4 else "Role1_hit5")
        self.assets.play(sound, 0.55)

    def add_gxp(self, damage: float, base_power: float, arena: bool = False) -> int:
        """增加无双值：按伤害与基础攻击力的比例折算。

        增量 = round(伤害 / 基础攻击力 × 2)；竞技场里系数为 8。
        若加上本次增量会超过 100，则整段增量都不生效（而不是截断到 100），
        所以槽值 99 挨一次 +2 的命中后仍然停在 99。
        """
        if self.is_gxp or base_power <= 0 or self.gxp >= 100:
            return 0
        inc = int(math.floor(float(damage) / float(base_power) *
                             (8.0 if arena else 2.0) + 0.5))
        if inc <= 0:
            return 0
        if self.gxp + inc <= 100:
            self.gxp += inc
            return inc
        return 0

    def activate_gxp(self) -> str | None:
        if self.dead or self.is_gxp or self.gxp < 100:
            return None
        self.is_gxp = True
        # 变身无双：冻结/定身由 World/Arena 自己处理。
        # 幻影数量与无双损失计数故意不重置。
        self.gxp_tick_acc = 0.0
        self.gxp_glow_blur = 15
        self.gxp_glow_alpha = 1.0
        self.gxp_glow_started = False
        self.gxp_visual_active = False
        self._gxp_glow_cache.clear()
        return "无双"

    def cast_active(self, index: int) -> str | None:
        """释放第 0..4 号技能。"""
        if self.dead or self.hurt_timer > 0 or self.grabbed or self.frozen:
            return None
        if index < 0 or index >= 5 or not self.learned(index):
            return None
        skill = self.assets_skills[index]
        # ---- 悟空帧动作（hit8/hit6/hit7/hit9） ----
        if self.hero == "wukong":
            if index == 0:                      # 升龙斩 hit8 (J+W)
                if self.state in ("attack", "skill"):
                    if not (self.frame_action.name in ("hit1", "hit2", "hit3", "hit4")
                            and self.frame_action.action is not None
                            and self.frame_action.frame / max(1, self.frame_action.action.frames) >= 0.7):
                        return None
                if self.mp < 10:
                    return None
                self.start_action("hit8", timer=21, attack_id=True,
                                  state="skill", mp=10)
                if self.jumps == 1:
                    self.jumps = 2
                return str(skill["name"])
            if self.state in ("attack", "skill"):
                return None
            if index == 1:                      # 火炎突击 hit6
                if (not self.on_ground or not self.running or self.mp < 20):
                    return None
                self.start_action("hit6", timer=0, attack_id=True,
                                  state="skill", mp=20)
                self.running = False
                self.double_count = 0
                self.can_next = False
                return str(skill["name"])
            if index == 2:                      # 烈焰闪 hit7
                if self.mp < 30:
                    return None
                self.start_action("hit7", timer=12, attack_id=True,
                                  state="skill", mp=30)
                return str(skill["name"])
            if index == 3:                      # 烈焰风暴 hit9
                if self.mp < 40:
                    return None
                # hit9 起手不分配新的攻击编号，沿用上一段的编号。
                self.start_action("hit9", timer=10, attack_id=False,
                                  state="skill", mp=40)
                if self.jumps == 1:
                    self.jumps = 2
                return str(skill["name"])
            if index == 4:                      # 火魔斩 hit10
                if self.mp < 50:
                    return None
                # hit10 起手同样不分配新的攻击编号；伤害由三个实例名不同的
                # 特效弹体分别结算，所以每段要有独立的去重身份。
                self.hit10_serial += 1
                self.start_action("hit10", timer=7, attack_id=False,
                                  state="skill", mp=50)
                self.immune = True
                return str(skill["name"])
        if self.hero == "tangseng":
            return self._cast_tang(index, skill)
        mp = 0 if self.hero == "tangseng" else int(skill.get("mp", 0))
        if self.mp < mp:
            return None
        if self.state in ("attack", "skill"):
            return None
        self.mp -= mp
        self.state = "skill"
        self.combo = 0
        self.combo_timer = 0.0
        self.attack_time = 0.0
        self.hit_stages.clear()
        self.queued_attack = False
        if self.hero != "tangseng":
            self.attack_id += 1
        self.attack = None
        self.vx = 0
        action = skill.get("action", "hit1")
        clip = self._clip(action)
        # ---- 悟空 ----
        if self.hero == "wukong":
            if index == 4:                      # 火魔斩 hit10
                self.anim.play(clip, loop=False, restart=True)
                self.attack = Action(action, clip, [
                    Hit(0.10, 0.70, 1.0, kind="physics", kb=(2, -3),
                        interval=999, hit_max=100, stage=0),
                    Hit(0.80, 1.50, 3.0, kind="magic", kb=(40, -15),
                        interval=999, hit_max=100, stage=1),
                    Hit(1.60, 2.60, 1.0, kind="magic", kb=(40, 25),
                        interval=999, hit_max=100, stage=2),
                ])
                self.assets.play("Role1_hit10_1", 0.8)
            return str(skill["name"])

    # ------------------------------------------------------------- 水幻影
    def _last_shadow(self) -> Shadow | None:
        return self.shadows[-1] if self.shadows else None

    @property
    def shadow_x(self) -> float | None:
        """幻影指针：只有指针指向的幻影才能换位。"""
        return self.shadow.x if self.shadow is not None else None

    @property
    def shadow_y(self) -> float:
        shadow = self._last_shadow()
        return shadow.y if shadow is not None else 0.0

    @property
    def shadow_facing(self) -> int:
        shadow = self._last_shadow()
        return shadow.facing if shadow is not None else 1

    @property
    def shadow_frames(self) -> int:
        shadow = self._last_shadow()
        return shadow.frames if shadow is not None else 0

    @property
    def shadow_anim(self) -> Animation | None:
        shadow = self._last_shadow()
        return shadow.anim if shadow is not None else None

    @property
    def shadow_action(self) -> str:
        shadow = self._last_shadow()
        return shadow.action if shadow is not None else ""

    @property
    def shadow_action_frames(self) -> int:
        shadow = self._last_shadow()
        return shadow.action_frames if shadow is not None else 0

    @property
    def shadow_clip_name(self) -> str:
        return tang.SHADOW_CLIPS.get(self.shadow_action, "shadow_walk")

    def _destroy_shadow(self, shadow: "Shadow | None" = None) -> None:
        """销毁幻影：移除实例；若它正是指针则置 null。

        其它旧实例不受影响（它们各自独立挂在场景里）。
        """
        targets = [shadow] if shadow is not None else list(self.shadows)
        for item in targets:
            item.dead = True
            if item in self.shadows:
                self.shadows.remove(item)
            if self.shadow is item:
                self.shadow = None

    # 旧名字保留（调用点多，语义一致）
    _clear_shadow = _destroy_shadow

    def _release_hit10_target(self) -> None:
        # 逻辑目标引用只用于后续段的伤害/特效定位，不改变目标位置或速度。
        self.hit10_target = None

    def _sync_hit10_target(self) -> None:
        target = self.hit10_target
        if target is not None and (target.dead or target.removed):
            self.hit10_target = None

    def _summon_shadow(self) -> Shadow:
        clip = self.assets.fx(tang.SHADOW_CLIPS[""])
        shadow = Shadow(x=self.x, y=self.y, facing=self.facing, source=self,
                        support_y=float(self.y),
                        collision_bottom=self.collision_bottom,
                        anim=Animation(clip, loop=True))
        # 幻影是独立的角色实体，拥有自己一份攻击实例命名空间。
        if self.world is not None and hasattr(self.world, "new_hit_ns"):
            shadow.hit_ns = self.world.new_hit_ns()
        self.shadows.append(shadow)
        self.shadow = shadow
        return shadow

    def _command_shadow(self, action: str) -> None:
        """指挥**指针指向的**幻影施放技能：之后 ``shadow = null``。"""
        shadow = self.shadow
        if shadow is None or action not in ("hit3", "hit5"):
            return
        clip = self.assets.fx(tang.SHADOW_CLIPS[action])
        shadow.action = action
        shadow.action_frames = 0
        shadow.anim = Animation(clip, loop=False)
        shadow.vx = 0.0
        shadow.vy = 0.0
        self.shadow = None

    def _update_shadow(self, dt: float, world) -> None:
        for shadow in list(self.shadows):
            self._step_shadow(shadow, dt, world)

    def _step_shadow(self, shadow: Shadow, dt: float, world) -> None:
        shadow.frames += 1
        if shadow.anim is not None:
            shadow.anim.update(dt)
        if not shadow.action:
            # 水平速度按 8 px/帧；walk 状态不禁止移动，
            # 但每帧的 ``speed.y += graity`` 会让幻影下落并落地。
            shadow.vx = shadow.facing * tang.SHADOW_SPEED * 24.0
            apply_physics(shadow, dt, world.player_walls, world.level.slopes)
        else:
            # 施法期间（hit3/hit4/hit5）把 speed.x / speed.y 清零：
            # 幻影在施法高度悬停。
            shadow.vx = 0.0
            shadow.vy = 0.0
            apply_physics(shadow, dt, world.player_walls, world.level.slopes,
                          gravity_scale=0.0)
        lo, hi = world.shadow_limits()
        shadow.x = max(lo, min(hi, shadow.x))
        if shadow.action:
            shadow.action_frames += 1
            beats = tang.shadow_beats()
            if (shadow.action == "hit3"
                    and shadow.action_frames == int(beats["hit3"]["attack_frame"])):
                # 幻影的 hit3 命中结算：不播音效；26/31 帧取的是
                # 幻影自身的 GXP 状态恒为 false → 只有 6/11/16/21 四段；
                # 但缩放用的是施法者本体（英雄）的 GXP 状态。
                tang.spawn_aoe_at(world, shadow.x, tang.shadow_root_y(shadow),
                                  shadow.attack_id, source=shadow,
                                  gxp=self.is_gxp)
            elif (shadow.action == "hit5"
                  and shadow.action_frames == _SHADOW_CURE_FRAME):
                # t23：幻影天降甘露缺的是**天使治疗特效**（幻影本体那段剪影
                # 动画本身是完整的）。在施法第 16 帧（治疗帧 50 减去特效 34 帧）
                # 先放一次治疗特效，34 帧播完正好是 f50 结算治疗的时机，
                # 与本体“天使播完→治疗”的语义一致。位置与本体同式（治疗特效
                # 内嵌天使特效的偏移，无双时随外层缩放放大 1.6 倍）；朝向跟幻影。
                scale_off = 1.6 if self.is_gxp else 1.0
                world.add_effect(
                    "cure",
                    shadow.x - 4.5 * scale_off,
                    tang.shadow_root_y(shadow) - 60.0 - 24.5 * scale_off,
                    shadow.facing,
                    ttl=34 / 24.0,
                    scale=(scale_off, scale_off) if self.is_gxp else 1.0)
            elif (shadow.action == "hit5"
                  and shadow.action_frames == int(beats["hit5"]["heal_frame"])):
                # 加血动作的 f50：结算治疗并销毁幻影。
                tang.heal_at(world, shadow.x, tang.shadow_root_y(shadow),
                             shadow.source or self)
                self._destroy_shadow(shadow)
                return
            elif (shadow.action == "hit3"
                  and shadow.action_frames >= int(beats["hit3"]["frames"])):
                self._destroy_shadow(shadow)
                return
        if shadow.frames >= int(tang.SHADOW_LIFE):
            self._destroy_shadow(shadow)

    def _interrupt_frame_action(self) -> None:
        """受击/打断：动作切换为 hurt，唐僧的帧动作与蓄力/法阵状态全部终止。"""
        if self.hero != "tangseng":
            return
        self.frame_action.finished = True
        self.frame_action.unfreeze()
        self.frame_action._pending = []
        self.charge_frames = 0
        self._tang_release_pending = False
        self.round_active = False
        self.hit4_detonate_requested = False
    def _cast_tang(self, index: int, skill: dict) -> str | None:
        # 水魔爆第二段：冲刺动作存续期间（第 10–41 帧）再按 L，只引爆水柱、不再扣 MP。
        # 空中状态不满足下面的判定条件，所以引爆同样要求站在地面上；
        # 受击后身体动作已换成受伤动作 → 不能再引爆，避免受击后隔空引爆残留的水柱。
        if (index == 4 and self.on_ground and self.round_active
                and self.state == "skill" and self.hurt_timer <= 0
                and self.frame_action.name == "hit4"
                and not self.frame_action.finished):
            # 施放第二段时同步生成水柱并切到引爆动作。
            if self.world is not None:
                tang.detonate_hit4(self.world, self)
            else:
                self.hit4_detonate_requested = True
            return "水魔爆·引爆"
        if index == 0:                          # 冰龙波是按住 J 的衍生效果，不是独立按键
            return None
        if self.state in ("attack", "skill"):
            return None
        if self.hurt_timer > 0:
            return None
        if index == 1:                          # 玄冰阵（范围冰冻技能）
            if self.mp < tang.AOE_MP:
                return None
            if self.shadow is not None:         # 有幻影时让幻影同步施放
                self._command_shadow("hit3")
            # 整段施法不生成新的攻击编号，避免同一动作被重复结算
            self.start_action("hit3", timer=0, attack_id=False,
                              state="skill", mp=tang.AOE_MP)
            return str(skill["name"])
        if index == 2:                          # 水幻影（召唤与换位）
            if self.shadow is not None:
                # 换位不消耗 MP、横纵坐标一起交换、不带无敌，并播放换位音效。
                shadow = self.shadow
                self.x, self.y = shadow.x, shadow.y
                self.vx = self.vy = 0.0
                self._destroy_shadow(shadow)
                self.state = "idle"
                self.anim.play(self._clip("wait"), loop=True, restart=True)
                self.assets.play("Role2_hit6", 0.6)
                return "水幻影·换位"
            if self.mp < tang.SHADOW_MP:
                return None
            self.mp -= tang.SHADOW_MP
            self._summon_shadow()
            self.state = "idle"
            self.anim.play(self._clip("wait"), loop=True, restart=True)
            self.assets.play("Role2_hit6", 0.6)
            return "水幻影"
        if index == 3:                          # 天降甘露（治疗）
            if self.mp < tang.HEAL_MP:
                return None
            # 起手就播放音效，不等身体动作进入第一帧。
            self.assets.play("Role2_hit5", 0.55)
            if self.shadow is not None:         # 有幻影时同步施放
                # 有幻影时同一帧再播一次回复音效，两个播放叠加，听感更厚。
                self.assets.play("Role2_hit5", 0.55)
                self._command_shadow("hit5")
            self.start_action("hit5", timer=0, attack_id=False,
                              state="skill", mp=tang.HEAL_MP)
            return str(skill["name"])
        if index == 4:                          # 水魔爆（对地爆发）
            if not self.on_ground or self.mp < tang.HIT4_MP:
                return None
            self.start_action("hit4", timer=0, attack_id=True,
                              state="skill", mp=tang.HIT4_MP)
            return str(skill["name"])
        return str(skill["name"])


    # ------------------------------------------------------------------ 更新
    def update(self, dt: float, keys, world) -> None:
        """更新身体与动作状态，并按 24 Hz 推进一次 GXP 计时。

        GXP 计数放在身体更新之后，这样同一帧的快照能看到本帧动画；
        世界层播放特定大招特效（无双特效）时会整体冻结本方法。
        """
        self._update_body(dt, keys, world)
        self._update_afterimages(dt)
        self._update_gxp(dt, keys)

    def _update_body(self, dt: float, keys, world) -> None:
        now = world.time
        self.clock = now
        self.camera_speed = 0.0
        self.skill_cd = max(0.0, self.skill_cd - dt)
        self.invuln = max(0.0, self.invuln - dt)
        self.flash = max(0.0, self.flash - dt)
        if self.father_frames > 0:
            # 霸体剩余帧数每帧递减，归零即解除霸体。
            self.father_frames -= 1
        self.miss_timer = max(0.0, self.miss_timer - dt)
        self.drop_timer = max(0.0, self.drop_timer - dt)
        self.combo_timer = max(0.0, self.combo_timer - dt)
        # timers 是按帧递减的攻击冷却，按 24 帧/秒折算成秒。
        self.timers = max(0.0, self.timers - dt * 24.0)
        self.running = self.double_count == 1
        self._update_shadow(dt, world)
        self._tick_charge_bar()
        if self.combo_timer <= 0 and self.state not in ("attack", "skill"):
            self.combo = 0
        self.immune = False
        self._update_effects(dt, world)
        if self.grabbed:
            # 被怪物抓取：英雄被隐藏且无法行动，速度和受击计时都清零。
            self.vx = self.vy = 0.0
            self.hurt_timer = 0.0
            return
        if not self.dead:
            # 生命/魔法回复每 24 帧（1 秒）结算一次整数值，而不是逐帧累加，
            # 这样长时间挂机也不会因为浮点误差多回或少回。
            self.regen_count += 1
            if self.regen_count >= 24:
                self.regen_count = 0
                if self.hp_regen:
                    self.hp = min(self.max_hp, self.hp + self.hp_regen)
                if self.mp_regen:
                    self.mp = min(self.max_mp, self.mp + self.mp_regen)
        else:
            self.regen_count = 0

        if self.dead:
            self.death_timer -= dt
            self.vx *= max(0.0, 1 - dt * 6)
            apply_physics(self, dt, world.player_walls, self.level.slopes)
            self.anim.update(dt)
            return

        if self.hurt_timer > 0:
            self.hurt_timer -= dt
            self.hurt_elapsed += dt
            # 受伤动作第 7 帧起停止水平位移，受伤计时归零后切回待机。
            if self.hurt_elapsed >= 7.0 / 24.0:
                self.vx = 0.0
            apply_physics(self, dt, world.player_walls, self.level.slopes,
                          gravity_scale=2.5 if self.is_gxp else 1.0)
            self.anim.update(dt)
            if self.hurt_timer <= 0:
                self.state = "idle"
                self.combo = 0
                self.hurt_elapsed = 0.0
            self._sync_camera_speed()
            return

        if self.using_frame_action:
            self._update_frame_action(dt, keys, world)
            return

        if self.state in ("attack", "skill") and self.attack is not None:
            self.attack_time += dt
            if self.attack.dash:
                self.vx = self.facing * self.attack.dash
            else:
                self.vx = 0
            if self.attack.invuln:
                self.invuln = max(self.invuln, self.attack.invuln)
                self.immune = True
            apply_physics(self, dt, world.player_walls, self.level.slopes,
                          gravity_scale=2.5 if self.is_gxp else 1.0)
            self.anim.update(dt)
            for hit in self.attack.hits:
                if hit.stage in self.hit_stages:
                    continue
                if hit.start <= self.attack_time <= hit.end:
                    self.hit_stages.add(hit.stage)
                    self._resolve_hit(world, hit)
            if self.attack.heal and 0.20 <= self.attack_time <= 0.30:
                if 0 not in self.hit_stages:
                    self.hit_stages.add(0)
                    amount = int(self.max_mp / 8 + 8)
                    self.hp = min(self.max_hp, self.hp + amount)
                    world.add_damage_number(self.x, self.y - self.h - 10, amount, "bunum")
                    world.add_message(f"回复 {amount} 生命", 0.8)
            if self.anim.finished:
                self.attack = None
                self.state = "idle"
                if self.queued_attack:
                    self.queued_attack = False
                    if self.hero == "tangseng":
                        self._start_tang_normal()
                    else:
                        self._start_combo(self.combo + 1)
                else:
                    self.anim.play(self._clip("wait"), loop=True, restart=True)
            self._sync_camera_speed()
            return

        left = keys[pygame.K_a] and not self.frozen
        right = keys[pygame.K_d] and not self.frozen
        moving = left ^ right
        if left:
            self.facing = -1
        elif right:
            self.facing = 1
        speed = (RUN_SPEED if self.running else WALK_SPEED) * (1.5 if self.is_gxp else 1.0)
        self.vx = (-speed if left else speed if right else 0)

        if self.on_ground:
            self.jumps = 0
            if moving:
                target = self._clip("run" if self.running else "walk")
                if self.anim.clip is not target:
                    self.anim.play(target, loop=True, restart=True)
            else:
                target = self._clip("wait")
                if self.anim.clip is not target:
                    self.anim.play(target, loop=True, restart=True)
        else:
            if self.air_walk_until_land:
                target = self._clip("run" if (self.running and moving) else
                                    "walk" if moving else "wait")
                if self.anim.clip is not target:
                    self.anim.play(target, loop=True, restart=True)
            elif self.hero == "wukong" and self.jumps == 1:
                target = self._clip("jump1")
            elif (self.jumps >= 2
                  and self.anim.clip is self._clip("jump2")
                  and not self.anim.finished):
                target = self._clip("jump2")
            elif self.jumps >= 2:
                # 第二段跳播完后必须停在第三段，不能再回到第二段：
                # 否则 10 帧的空翻会在第三段之后重新播放一遍，
                # 看上去像多翻了一次。
                target = self._clip("jump3")
            elif self.vy > 0:
                target = self._clip("jump3")
            else:
                target = self._clip("jump1")
            if self.anim.clip is not target:
                self.anim.play(target, loop=False, restart=True)

        apply_physics(self, dt, world.player_walls, self.level.slopes,
                      gravity_scale=2.5 if self.is_gxp else 1.0)
        self._sync_camera_speed()
        if self.on_ground:
            self.air_walk_until_land = False
            if self.state == "jump":
                self.state = "idle"
        self.anim.update(dt)

    # ------------------------------------------------------------ GXP 帧推进
    def _gxp_is_static(self, keys) -> bool:
        """判断角色是否静止：只看左右移动键是否按下。"""
        return not (self._key_down(keys, pygame.K_a)
                    or self._key_down(keys, pygame.K_d))

    def _gxp_cur_action(self) -> str:
        if getattr(self.frame_action, "name", ""):
            return str(self.frame_action.name)
        clip = getattr(self.anim, "clip", None)
        return clip.name.rsplit("/", 1)[-1] if clip is not None else ""

    def _advance_gxp_glow(self) -> None:
        # GXP 光晕：模糊半径在 15 与 7 之间往返，
        # 两端不透明度为 1、半径为 7 时为 0.8；半径到 6 的那一帧会先减后加，看起来像在 7 处停了一拍。
        if self.gxp_glow_blur > 6 and self.gxp_glow_alpha == 1.0:
            self.gxp_glow_blur -= 1
            if self.gxp_glow_blur == 6:
                self.gxp_glow_alpha = 0.8
        if self.gxp_glow_blur < 15 and self.gxp_glow_alpha == 0.8:
            self.gxp_glow_blur += 1
            if self.gxp_glow_blur == 15:
                self.gxp_glow_alpha = 1.0

    def _update_gxp(self, dt: float, keys) -> None:
        """GXP 强化状态的衰减与特效推进，固定按 24 Hz 结算。

        自然衰减先于每 4 帧一次的 GXP 结算执行：先掉点，再判定是否还有强化。
        残影与燃烧计时跨多次开启持续累加，不会因为重新进入强化而清零。
        """
        self.gxp_tick_acc += float(dt) * 24.0
        frames = int(self.gxp_tick_acc)
        if frames <= 0:
            return
        self.gxp_tick_acc -= frames
        # 单次渲染卡顿不能一口气掉 100 点，最多按 5 帧结算。
        if frames > 5:
            frames = 5
            self.gxp_tick_acc = 0.0
        for _ in range(frames):
            # 自然衰减：每秒 1 点，只在低于 100 时生效；计数到 24 才扣 1 点并清零，
            # 因此第一次扣点发生在第 25 次调用，之后每 24 次调用扣一点。
            if self.gxp < 100:
                if self.gxp_natural_count >= 24:
                    self.gxp = max(0, self.gxp - 1)
                    self.gxp_natural_count = 0
                self.gxp_natural_count += 1
            if not self.is_gxp:
                continue
            self.gxp_shadow_count += 1
            if not self.gxp_glow_started:
                # 首次进入强化时先建立发光滤镜（半径 15），
                # 脉动从下一帧才开始，所以第一帧亮度是满的。
                self.gxp_glow_started = True
                self.gxp_visual_active = True
            else:
                self._advance_gxp_glow()
            if self.gxp_shadow_count % 4 != 0:
                continue
            # 先取当前动作快照再扣减或结束，保证残影用的是本帧姿势。
            action = self._gxp_cur_action()
            if not (self.hero == "tangseng" and action in ("hit4", "hit5")):
                self._spawn_gxp_afterimage(self._gxp_is_static(keys))
            if self.gxp > 0:
                self.gxp -= 1
            else:
                self.gxp = 0
                self.is_gxp = False
                self.gxp_visual_active = False
                self._gxp_glow_cache.clear()

    def _update_afterimages(self, dt: float) -> None:
        if not self.gxp_afterimages:
            return
        for trail in self.gxp_afterimages:
            trail.age += dt
        self.gxp_afterimages = [t for t in self.gxp_afterimages
                                if t.age < 1.0 - 1e-9]

    def _spawn_gxp_afterimage(self, static: bool) -> None:
        blend = self._blend_snapshot()
        snap = blend.coverage() if blend else self._snapshot_body()
        if snap is None:
            return
        x = self.x
        if static:
            x += (random.random() - 0.5) * 5.0
        y = self.y + self.draw_offset
        self.gxp_afterimages.append(GxpAfterimage(snap, x, y, blend_snapshot=blend))
        if len(self.gxp_afterimages) > 8:
            del self.gxp_afterimages[0]

    def _resolve_hit(self, world, hit: Hit) -> None:
        if self.attack is not None and self.attack.heal:
            return
        # 基准伤害的估算：取本次命中的平均期望值，不含随机浮动、
        # 暴击与 GXP 倍率；结算时用实际伤害除以该值来累计强化点数，
        # 因此暴击一次给 4 点、普通命中给 2 点，
        # 随机浮动不会让累计点数忽高忽低。
        expected = (float(hit.fixed) if hit.fixed else
                    (self.atk_min + self.atk_max) / 2.0 * hit.mult)
        base = 0
        if hit.fixed:
            base = int(hit.fixed)
        else:
            base = random.randint(self.atk_min, self.atk_max) * hit.mult
        if self.is_gxp:
            base *= 1.5
        if random.random() < self.crit:
            base *= 2.0
            world.add_message("暴击！", 0.5)
        base = int(base)
        if self.hero == "tangseng" and (self.attack and self.attack.projectile):
            world.spawn_player_bullet(self, base, hit.kind, self.attack_id, hit.stage,
                                      self.attack.name, base_power=expected)
            return
        world.player_attack_hit(self, base, hit, self.attack_id,
                                self.attack.aoe if self.attack else 0.0,
                                base_power=expected)
        if (self.hero == "wukong" and self.attack is not None
                and self.attack.name == "hit10" and hit.stage in (1, 2)):
            self.assets.play("Role1_hit10_2" if hit.stage == 1 else "Role1_hit10_3", 0.7)

    # ------------------------------------------------------------------ 战斗
    def kill(self) -> None:
        """直接致死：用于中毒跳伤害或被抓取处决，绕过受击判定。"""
        if self.dead:
            return
        self.hp = 0
        self.dead = True
        self.death_timer = 1.2
        self.state = "dead"
        self.attack = None
        self.hit_stages.clear()
        self.vx = self.vy = 0.0
        self.assets.stop_music()
        self.assets.play("over", 0.7)

    def add_effect(self, effect: dict | None) -> None:
        """添加状态效果：从怪物攻击配置里读取中毒、结冰等效果。"""
        if not effect:
            return
        name = str(effect.get("name", ""))
        frames = int(effect.get("frames", 0) or 0)
        if not name or frames <= 0:
            return
        self.effects = [e for e in self.effects if e["name"] != name]
        self.effects.append({
            "name": name,
            "frames": frames,
            "timer": frames / 24.0,
            "power": float(effect.get("power", 0) or 0),
            "poison_acc": 0.0,
        })
        # 效果加入时立即生效：结冰当场禁止操作，不用等下一次状态更新。
        self.frozen = any(e["name"] == "ice" for e in self.effects)

    def _ice_frame_index(self) -> int | None:
        """结冰特效的帧序号：共 35 帧，第 35 帧停止且不循环播放。

        返回当前应显示的帧下标（从 0 开始）；没有结冰效果时返回 None。
        """
        for effect in self.effects:
            if effect["name"] != "ice":
                continue
            total = float(effect["frames"]) / 24.0
            elapsed = total - float(effect["timer"])
            return min(max(int(elapsed * 24.0), 0), 34)
        return None

    def _update_effects(self, dt: float, world) -> None:
        alive = []
        for effect in self.effects:
            effect["timer"] -= dt
            if effect["name"] == "poison":
                effect["poison_acc"] += dt
                while effect["poison_acc"] >= 1.0 and not self.dead:
                    effect["poison_acc"] -= 1.0
                    self.hp = max(0, self.hp - effect["power"])
                    world.add_damage_number(self.x, self.y - self.h - 8,
                                            int(effect["power"]), "pnum")
                    if self.hp <= 0:
                        self.kill()
            if effect["timer"] > 0:
                alive.append(effect)
        self.effects = alive
        self.frozen = any(e["name"] == "ice" for e in self.effects)

    def take_damage(self, raw: float, source_x: float, kind: str = "physics",
                    attack_id: int = 0, kb: tuple[float, float] = (0, 0),
                    stage: int = 0, src_ns: int = 0,
                    register: bool = True) -> int:
        """英雄受击结算：处理近距离攻击与法术攻击的伤害与命中登记。

        判定顺序：命中身份去重 → 霸体免伤 → 闪避（**闪避不登记命中**）→
        伤害计算 → 登记命中编号 → 播放受击表现（连带落地重力重置与
        连续受击计数刷新）。顺序不能调换，否则会出现闪避后仍被登记、
        或霸体期间白白消耗命中编号的问题。

        ``src_ns`` 是攻击者实例命名空间，与 ``attack_id``、``stage`` 一起
        构成一次命中的唯一身份；``src_ns=0 && attack_id=0`` 视为"无身份"
        （历史直接调用），既不去重也不登记。

        ``register=False`` 表示**强制溅射**语义：跳过去重检查、也不登记
        命中编号（远程溅射只对主目标登记，避免一次溅射把同一目标的其他
        伤害段吞掉），但霸体/无敌/闪避/伤害照常结算。

        每次调用都会写 ``self.hit_block`` 暴露拦截原因（返回值语义不变，
        0 表示未造成伤害）：``""`` = 真实结算，``"dead"`` / ``"immune"`` /
        ``"grabbed"`` / ``"dedupe"`` / ``"father"`` / ``"miss"``。子弹据此区分
        "霸体/无敌挡下（不消耗）"与"闪避（消耗并登记）"。
        """
        self.hit_block = ""
        if self.dead or self.immune or self.grabbed:
            self.hit_block = ("dead" if self.dead
                              else "immune" if self.immune else "grabbed")
            return 0
        record = register and bool(src_ns or attack_id)
        key: HitKey = (int(src_ns), int(attack_id), int(stage))
        if record and key in self.hit_ids:      # 同一攻击编号只结算一次，防止重复命中
            self.hit_block = "dedupe"
            return 0
        if self.father_frames > 0:              # 霸体期间免伤
            self.hit_block = "father"
            return 0
        if random.random() < self.miss:         # 闪避判定
            # 闪避直接返回：近战路径不登记命中编号；远程路径由子弹侧登记，
            # 这样同一发子弹的后续帧不会再次判定。
            self.hit_block = "miss"
            self.invuln = 0.2
            self.miss_timer = 0.6
            return 0
        dmg = physical_damage(raw, self.defense) if kind == "physics" else max(1, int(raw))
        self.hp = max(0, self.hp - dmg)
        # 英雄没有受击无敌帧（只有命中登记）；invuln 只驱动闪白效果。
        self.invuln = 0.08
        self.flash = 0.18
        if record:
            self.hit_ids.add(key)               # 只有成功结算才登记命中编号
        self._be_attack_doing(source_x, kb)     # 播放受击表现（内含重力重置与霸体刷新）
        if self.hp <= 0:
            self.dead = True
            self.death_timer = 1.2
            self.state = "dead"
            self.assets.stop_music()
            self.assets.play("over", 0.7)
        return dmg

    def _be_attack_doing(self, source_x: float, kb: tuple[float, float]) -> None:
        """受击表现：进入受伤动作、施加击退，并刷新重力与霸体计数。"""
        # 强化状态下的孙悟空不会被击退，也不会中断当前技能或动作；
        # 唐僧没有这层保护，受击必定进入受伤动作。
        armored = self.hero == "wukong" and self.is_gxp
        if armored:
            self.vx = self.vy = 0.0
        else:
            # 受击时当前动作切到受伤，唐僧的帧动作（蓄力冻结 / 水魔爆引导）
            # 也随之终止，避免受伤后仍在施法。
            self._interrupt_frame_action()
            self.hurt_timer = 15.0 / 24.0
            self.hurt_elapsed = 0.0
            self.state = "hurt"
            self.combo = 0
            self.attack = None
            self.hit_stages.clear()
            self.anim.play(self._clip("hurt"), loop=False, restart=True)
            direction = 1 if self.x >= source_x else -1
            if kb != (0, 0):
                self.vx = float(kb[0]) * 24.0 * direction
                self.vy = float(kb[1]) * 24.0
            else:
                self.vx = self.vy = 0.0
        self.assets.play("Role1_beAttack" if self.hero == "wukong" else "Role2_beAttack", 0.6)
        self.father_frames = 0                  # 受击瞬间清空剩余霸体帧
        self._update_father()                   # 刷新连续受击计数

    def _update_father(self) -> None:
        """刷新连续受击计数与霸体时长。

        连续 5 次受击触发 48 帧霸体；相邻两次受击间隔达到 1000 ms 时
        计数清零，重新从第 1 次开始累积。
        """
        if not self.has_father_effect:          # 只有带霸体效果的角色才统计连续受击
            return
        now = int(round(float(getattr(self.world, "time", 0.0) or 0.0) * 1000.0))
        if now - self.last_be_hit_ms >= FATHER_INTERVAL_MS:
            self.father_hits = 0
        if self.father_hits < FATHER_TOTAL:
            self.father_hits += 1
            if self.father_hits >= FATHER_TOTAL:
                self.father_frames = FATHER_FRAMES   # 第 5 次连续受击触发 48 帧霸体
                self.father_hits = 0                 # 连击计数从头累积
        self.last_be_hit_ms = now                    # 记录本次受击时间

    def recalc_stats(self) -> None:
        """重新汇总装备与被动加成，刷新各项属性。"""
        stats = hero_stats(self.hero, self.level_no)
        self.equip_bonus = bonuses(self.equipment)
        pb = passive_bonus(self.hero, self.skills)
        old_hp, old_mp = self.max_hp, self.max_mp
        self.max_hp = int(stats["max_hp"]) + pb["hp"] + self.equip_bonus["hp"]
        self.max_mp = int(stats["max_mp"]) + pb["mp"] + self.equip_bonus["mp"]
        # 装备加成变动时，当前值与上限会一起加减（换装后上限可能变小），
        # 所以这里按上限的差值同步调整当前值，
        # 而不是只把当前生命往上加。
        self.hp = max(0, min(self.max_hp, self.hp + (self.max_hp - old_hp)))
        self.mp = max(0, min(self.max_mp, self.mp + (self.max_mp - old_mp)))
        self.defense = int(stats["defense"]) + self.equip_bonus["def"]
        self.atk_min = int(stats["atk_min"]) + self.equip_bonus["atk"]
        self.atk_max = int(stats["atk_max"]) + self.equip_bonus["atk"]
        self.crit = max(0.0, min(1.0, float(self.equip_bonus.get("crit", 0)) + pb["crit"]))
        self.miss = max(0.0, min(0.6, float(self.equip_bonus.get("miss", 0))))
        self.hp_regen = int(self.equip_bonus.get("hp_regen", 0)) + pb["hp_regen"]
        self.mp_regen = int(self.equip_bonus.get("mp_regen", 0)) + pb["mp_regen"]
        self.cloth_id = appearance_id(self.equipment.get("zbfj"))
        self.weapon_id = appearance_id(self.equipment.get("zbwq"))

    def gain_exp(self, amount: int) -> bool:
        if self.dead:
            return False
        self.exp += amount
        leveled = False
        while self.exp >= self.exp_need:
            self.exp -= self.exp_need
            self.level_no += 1
            leveled = True
            self.exp_need = hero_stats(self.hero, self.level_no)["exp_need"]
        if leveled:
            self.recalc_stats()
            self.hp = self.max_hp
            self.mp = self.max_mp
        if self.on_exp_change is not None:
            self.on_exp_change(self)
        return leveled

    # ------------------------------------------------------------------ 绘制
    def draw_shadow(self, surface: pygame.Surface, camera_x: float) -> None:
        """绘制所有存活幻影的纯黑剪影。

        * 不透明度 204/205 已经烘焙进 PNG，再调 ``set_alpha(204)`` 会二次
          相乘（0.8×0.8=0.64），所以这里按原样绘制；
        * 身体部件在幻影根时间轴里各有偏移（行走 -17.6/11.65、玄冰阵
          13.2/7.75、天降甘露 -4.95/0.75），绘制原点 = 根部坐标 + 身体偏移
          （朝向翻转时取镜像），具体数值见 data/tang_fx.json 的 ``shadow.bodies``。
        """
        for shadow in self.shadows:
            if shadow.anim is None:
                continue
            clip = shadow.anim.clip
            img = shadow.anim.frame
            off_x, off_y = tang.shadow_body_offset(shadow.action)
            if shadow.action in ("", "hit3", "hit5"):
                from .shadow_effect import draw_shadow_clip
                if draw_shadow_clip(surface, shadow.clip_name,
                                    shadow.anim.frame_index + 1,
                                    shadow.facing > 0,
                                    shadow.x - shadow.facing * off_x,
                                    tang.shadow_root_y(shadow) + off_y,
                                    camera_x):
                    continue
            ax = clip.anchor_x
            if shadow.facing > 0:
                img = pygame.transform.flip(img, True, False)
                ax = clip.width - ax
            x = shadow.x - shadow.facing * off_x
            y = tang.shadow_root_y(shadow) + off_y
            surface.blit(img, (round(x - camera_x - ax),
                               round(y - clip.anchor_y)))

    def round_mc_pose(self) -> tuple[float, float, int] | None:
        """水魔爆第一段的法阵姿态：返回 (x, y, 帧序号)；超出播放窗口或受击时返回 None。"""
        if self.frame_action.name != "hit4" or not self.round_active:
            return None
        if self.state != "skill" or self.frame_action.finished:
            return None                     # 受击后已切换到受伤动作，法阵不再跟随
        if self.hurt_timer > 0 or self.dead:
            return None
        frame = self.frame_action.frame
        offset = tang.round_mc_offset(frame)
        if offset is None:
            return None
        return offset[0], offset[1], tang.round_mc_frame_index(frame)

    def round_mc_draw_origin(self) -> tuple[float, float] | None:
        """法阵的绘制原点（世界坐标）：角色根位置 + 受击第四帧的身体偏移 + 法阵自身偏移。"""
        pose = self.round_mc_pose()
        if pose is None:
            return None
        body_x, body_y = tang.round_mc_body_offset()
        return (self.x + self.facing * (abs(pose[0]) - body_x),
                tang.root_y(self) + body_y + pose[1])

    def draw_round_mc(self, surface: pygame.Surface, camera_x: float) -> None:
        """地面蓝色法阵（随身体帧滑出的贴图，纵向缩放 0.18756）。

        素材帧本身是白光片，直接贴会偏白；因此按「地面蓝色法阵 + 轻微发光」
        的思路处理：等比压扁后做蓝色乘算，并把结果缓存起来。
        """
        pose = self.round_mc_pose()
        if pose is None:
            return
        if not hasattr(self, "_round_effect"):
            from .round_effect import load_round_effect
            self._round_effect = load_round_effect()
        if self._round_effect.draw(surface, self.frame_action.frame,
                                   self.round_mc_draw_origin(), pose, self.facing, camera_x):
            return
        clip = self.assets.fx("round_mc")
        if clip is None:
            return
        offset_x, offset_y, index = pose
        index = min(index, len(clip.frames) - 1)
        key = (id(clip), index, self.facing < 0)
        cached = self._round_mc_cache.get(key)
        if cached is None:
            scale_y = tang.round_mc_scale_y()
            img = clip.frames[index]
            nw = max(1, round(img.get_width()))
            nh = max(1, round(img.get_height() * scale_y))
            img = pygame.transform.smoothscale(img, (nw, nh)).copy()
            img.fill((150, 205, 255), special_flags=pygame.BLEND_RGB_MULT)
            if self.facing >= 0:               # 朝右：水平镜像（素材默认朝左）
                img = pygame.transform.flip(img, True, False)
                ax = nw - clip.anchor_x
            else:
                ax = clip.anchor_x
            cached = (img, ax, clip.anchor_y * scale_y)
            if len(self._round_mc_cache) > 32:
                self._round_mc_cache.clear()
            self._round_mc_cache[key] = cached
        img, ax, ay = cached
        # 法阵跟随身体：绘制位置 = 角色根位置 + 身体偏移 + 法阵偏移；
        # 而引爆判定点只叠加法阵偏移，与绘制位置不同。
        origin = self.round_mc_draw_origin()
        if origin is None:
            return
        x, y = origin
        surface.blit(img, (round(x - camera_x - ax), round(y - ay)))

    def charge_bar_rect(self, camera_x: float = 0.0) -> pygame.Rect:
        """蓄力条在屏幕上的矩形：以角色 x 为中心、位于角色根位置上方 30 像素。"""
        geo = tang.charge_bar_geometry()
        width = geo["width"]
        left = self.x - width / 2.0 - camera_x
        top = tang.root_y(self) - geo["height"] / 2.0 - 30.0
        return pygame.Rect(round(left), round(top), round(width),
                           round(geo["bar_height"]))

    def draw_charge_bar(self, surface: pygame.Surface, camera_x: float) -> None:
        """头顶蓄力条：宽度取自角色根帧的包围盒，条高固定为 9。

        包围盒尺寸为 67.2 × 92.05，位置由 ``(x - w/2, y - h/2 - 30)``
        算出（根坐标）；填充**屏幕始终从左到右**：
        角色镜像时父级翻转与 ``param2 = matrix.a`` 相互抵消，
        两个朝向的填充区间因此相同；出现时用 0.5 s（12 帧）淡入，
        满槽后填充色在两色之间交替闪烁。
        """
        alpha = self._charge_bar_alpha
        if alpha <= 0.0:
            return
        active = self._charge_bar_active()
        ratio = self.charge_ratio if active else 0.0
        frame = self.charge_bar_rect(camera_x)
        layer = pygame.Surface(frame.size, pygame.SRCALPHA)
        pygame.draw.rect(layer, (255, 0, 0, round(255 * alpha)),
                         layer.get_rect(), 1)
        fill_w = max(0, round((frame.width - 2) * ratio))
        if fill_w > 0:
            if ratio >= 1.0:
                # 满槽后每一步交替一次填充色：两色分别为 0x112233 与
                # 0xAABBCC；首次满槽取 0x112233，与不满槽时的绿色不同。
                color = ((0x11, 0x22, 0x33) if self._charge_bar_flicker % 2 == 0
                         else (0xAA, 0xBB, 0xCC))
            else:
                color = (0, 255, 0)
            # 无论朝向都从左边第 1 像素开始填充：角色镜像时父级翻转与
            # 纹理矩阵的横向缩放相互抵消，两个朝向的填充区间保持一致。
            bar = pygame.Rect(1, 1, fill_w, max(0, frame.height - 2))
            pygame.draw.rect(layer, (*color, round(255 * alpha)), bar)
        surface.blit(layer, frame.topleft)

    def _draw_actor(self, surface: pygame.Surface, sx: float, sy: float,
                    alpha: int, flash: tuple[int, int, int] | None) -> None:
        pilot = getattr(self.assets, "skeletal_pilot", None)
        if pilot is not None and pilot.draw(surface, self.anim, sx, sy, self.facing,
                                            self.weapon_id, alpha, flash):
            return
        action = self.anim.clip.name.rsplit("/", 1)[-1] if self.anim.clip else ""
        # P2.2 英雄骨骼路径：提名动作（P2 仅 wait）由注册表整动作接管；
        # 成功即不叠纸娃娃/嵌套特效（特效已烘焙进母带合成图），
        # 返回 False（未提名/未发布/缺件）时整体落回旧路径。
        hero = getattr(self.assets, "skeletal_hero", None)
        entry = self.assets.hero_entry(f"{self.hero}/{action}") if hero is not None else None
        if entry is not None:
            # 仅转换绘制方向。移动、打击框、子弹和残影的逻辑朝向保持不变。
            facing = -self.facing if getattr(entry, "legacy_left_art", False) else self.facing
            if hero.draw(f"{self.hero}/{action}", self.anim.frame_index + 1,
                         self.cloth_id, self.weapon_id, surface, sx, sy,
                         facing, alpha, flash=flash):
                return
        paper = getattr(self.assets, "paperdoll", None)
        jump2 = action == "jump2"
        # 受击第 1 段的第 3 帧与受击第 2 段的第 2 帧会覆盖装备层帧：
        # 让装备外观切到第 2 套（共 6 种变体），具体映射见
        # game/paperdoll.py 中的层级覆盖表。
        override = None
        if paper is not None and paper.ready:
            override = action_layer_overrides(action, self.anim.frame_index,
                                              self.cloth_id)
        if jump2 and paper is not None and paper.ready:
            # 二段跳时装备被放进旋转的容器里：武器位于第 3 层、在身体部件
            # （第 6 层及更深）之后，所以先画武器再画身体；衣服则盖在身体
            # 上方。
            paper.draw(surface, self.hero, action, self.anim.frame_index,
                       sx, sy, self.facing, self.cloth_id, self.weapon_id,
                       alpha=alpha, flash=flash, phase="behind", override=override)
        # 嵌套特效（受击第 3 段的玄冰阵金环）在第 1 层，位于身体之下。
        if paper is not None and paper.ready:
            paper.draw_effects(surface, self.hero, action, self.anim.frame_index,
                               sx, sy, self.facing, alpha=alpha, flash=flash)
        self.anim.draw(surface, sx, sy, self.facing, alpha=alpha, flash=flash)
        # 装备层：按逐帧的层级与矩阵叠加在身体之上（见 game/paperdoll.py）
        if paper is not None and paper.ready:
            paper.draw(surface, self.hero, action, self.anim.frame_index,
                       sx, sy, self.facing, self.cloth_id, self.weapon_id,
                       alpha=alpha, flash=flash,
                       phase="front" if jump2 else None, override=override)

    def _blend_snapshot(self):
        pilot = getattr(self.assets, "skeletal_pilot", None)
        if getattr(pilot, "additive", False) and self.anim.clip.name == pilot.clip_name:
            return pilot.snapshot(self.anim, self.facing, self.weapon_id)
        return None

    def _snapshot_body(self) -> pygame.Surface | None:
        """截取当前帧的角色与装备画面（不含 HUD、辉光与残影）。"""
        try:
            snap = pygame.Surface((360, 360), pygame.SRCALPHA)
            blend = self._blend_snapshot()
            if blend:
                snap.blit(blend.coverage(), (116, 68))
                return snap
            self._draw_actor(snap, 180.0, 180.0, 255, None)
        except (pygame.error, ValueError):
            return None
        return snap

    def _draw_gxp_afterimages(self, surface: pygame.Surface,
                              camera_x: float) -> None:
        for trail in self.gxp_afterimages:
            alpha = trail.alpha
            if alpha <= 0:
                continue
            if trail.blend_snapshot:
                trail.blend_snapshot.draw(surface, (round(trail.x - camera_x - 64),
                                                    round(trail.y - 112)), alpha)
                continue
            trail.surface.set_alpha(alpha)
            surface.blit(trail.surface, (
                round(trail.x - camera_x - trail.surface.get_width() / 2),
                round(trail.y - trail.surface.get_height() / 2),
            ))

    def _draw_gxp_glow(self, surface: pygame.Surface, sx: float,
                       sy: float) -> None:
        clip = getattr(self.anim, "clip", None)
        key = (
            clip.name if clip is not None else "",
            self.anim.frame_index,
            self.facing,
            self.cloth_id,
            self.weapon_id,
            self.gxp_glow_blur,
        )
        glow = self._gxp_glow_cache.get(key)
        if glow is None:
            snap = self._snapshot_body()
            if snap is None:
                return
            sil = snap.copy()
            # 保留透明度，同时把颜色整体推到白色。
            sil.fill((255, 255, 255, 0), special_flags=pygame.BLEND_RGB_MAX)
            radius = max(1, int(round(self.gxp_glow_blur * 0.75)))
            glow = pygame.transform.gaussian_blur(sil, radius)
            if len(self._gxp_glow_cache) > 24:
                self._gxp_glow_cache.clear()
            self._gxp_glow_cache[key] = glow
        glow.set_alpha(int(255 * self.gxp_glow_alpha))
        surface.blit(glow, (
            round(sx - glow.get_width() / 2),
            round(sy - glow.get_height() / 2),
        ))

    def _draw_father_glow(self, surface: pygame.Surface, sx: float,
                          sy: float) -> None:
        """霸体辉光：沿角色轮廓向外扩散的彩色柔光。

        悟空红 / 唐僧蓝；进入 GXP 状态时转白，且优先于角色颜色。
        模糊半径在 6↔15 之间呼吸（每帧 ±1，透明度在 0.8 与 1.0 间切换），
        这里按 24 Hz 时钟取整数帧做同样的三角波。
        """
        color = ((255, 255, 255) if self.is_gxp
                 else (255, 0, 0) if self.hero == "wukong" else (0, 0, 255))
        phase = int(self.clock * 24.0) % 18
        blur = 6 + (phase if phase <= 9 else 18 - phase)
        clip = getattr(self.anim, "clip", None)
        key = (color, blur,
               clip.name if clip is not None else "",
               self.anim.frame_index, self.facing,
               self.cloth_id, self.weapon_id)
        glow = self._father_glow_cache.get(key)
        if glow is None:
            snap = self._snapshot_body()
            if snap is None:
                return
            sil = snap.copy()
            sil.fill((*color, 0), special_flags=pygame.BLEND_RGB_MAX)
            glow = pygame.transform.gaussian_blur(sil, max(1, int(round(blur * 0.75))))
            if len(self._father_glow_cache) > 24:
                self._father_glow_cache.clear()
            self._father_glow_cache[key] = glow
        glow.set_alpha(200)
        surface.blit(glow, (
            round(sx - glow.get_width() / 2),
            round(sy - glow.get_height() / 2),
        ))

    def draw(self, surface: pygame.Surface, camera_x: float) -> None:
        if self.grabbed or self.hidden or self.hidden_in_grab:
            return
        sx = self.x - camera_x
        sy = self.y + self.draw_offset
        alpha = 255
        if self.dead:
            alpha = max(0, int(255 * (self.death_timer / 1.2)))
        flash = (255, 60, 40) if self.flash > 0 else None
        self._draw_gxp_afterimages(surface, camera_x)
        if self.father_frames > 0 and not self.dead:
            self._draw_father_glow(surface, sx, sy)
        if self.is_gxp and self.gxp_visual_active and not self.dead:
            self._draw_gxp_glow(surface, sx, sy)
        # 水魔爆第一段的地面法阵属于地面层，先于人物绘制。
        self.draw_round_mc(surface, camera_x)
        self._draw_actor(surface, sx, sy, alpha, flash)
        # 幻影在英雄之后挂载到场景，因此要画在英雄之上。
        self.draw_shadow(surface, camera_x)
        self.draw_charge_bar(surface, camera_x)
        # 附加状态特效：冰冻覆盖层与中毒气泡。
        if self.frozen:
            ice = self.assets.fx("ice")
            idx = self._ice_frame_index()
            if ice is not None and idx is not None:
                # 冰冻贴图挂在**角色根位置**的 (x=-90, y=-115)，而不是纸娃娃
                # 锚点（根位置再偏移 +45）；图内原点取遮罩单元左上角 (2,2)，
                # 并随角色根矩阵的横向缩放做水平镜像：朝右时贴图翻转、
                # 本地 x=-90 映射为世界 +90，朝左时方向与偏移保持不变。
                # 这样两个朝向的冰冻区域都贴合角色实际画面。
                img = ice.frames[min(idx, len(ice.frames) - 1)]
                root_y = self.root_y
                ax, ay = ice.anchor_x, ice.anchor_y
                dx = -90.0
                if self.facing > 0:
                    img = pygame.transform.flip(img, True, False)
                    ax = ice.width - ax
                    dx = 90.0
                surface.blit(img, (round(sx + dx - ax),
                                   round(root_y - 115 - ay)))
            else:
                overlay = pygame.Surface((self.w + 16, self.h + 16), pygame.SRCALPHA)
                pygame.draw.rect(overlay, (140, 220, 255, 90),
                                 overlay.get_rect(), border_radius=8)
                surface.blit(overlay, (round(sx - self.w / 2 - 8),
                                       round(sy - self.h - 8)))
        if any(e["name"] == "poison" for e in self.effects):
            for i in range(3):
                by = sy - self.h - 14 - ((pygame.time.get_ticks() / 6 + i * 14) % 26)
                pygame.draw.circle(surface, (90, 210, 90),
                                   (round(sx - 10 + i * 10), round(by)), 4)
                pygame.draw.circle(surface, (190, 255, 160),
                                   (round(sx - 10 + i * 10), round(by)), 2)
