"""关卡敌人、首领部件、敌方弹体与行为数据。"""
from __future__ import annotations

import json
import logging
import math
import random

import pygame

from .assets import Animation, Assets
from .combat import physical_damage
from .constants import DATA_DIR, HitKey, LOGIC_DT, next_hit_ns
from .level import Level
from .physics import apply_physics, body_rect

log = logging.getLogger(__name__)


def _stick_has_geometry(win: dict) -> bool:
    """判断该 stick 窗口是否带矩形范围或逐帧表（而不只是 from/to 端点）。"""
    return bool(win.get("per_frame") or "ox" in win)


def _load_monster_defs() -> dict:
    path = DATA_DIR / "monsters.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return {int(k): v for k, v in raw.items()}
    except (OSError, ValueError):
        return {}


MONSTER_DEFS: dict[int, dict] = _load_monster_defs()
# 兼容旧接口的别名（v2 之前这里是扁平的属性字典，测试与工具仍按旧名访问）。
MONSTER_STATS = MONSTER_DEFS


def _level_ids(level) -> tuple[int, int]:
    lid = getattr(level, "id", "") or ""
    try:
        stage, sub = lid.split("-")
        return int(stage), int(sub)
    except (ValueError, AttributeError):
        return 1, 1


def _apply_effect_patch(attacks: dict, patch: dict) -> None:
    for action, changes in (patch or {}).items():
        base = attacks.setdefault(action, {"power": 0.0, "kind": "physics",
                                           "kb": [2.0, -5.0], "hit_max": 1,
                                           "interval": 4})
        for key, value in changes.items():
            if key == "effect":
                base["effect"] = dict(value)
            else:
                base[key] = value


class BossHand:
    """Boss 的一只可独立移动、下砸的手。"""

    def __init__(self, boss: "Monster", side: int):
        self.boss = boss
        self.side = side
        self.offset = side * 300.0
        self._direct = 0 if side > 0 else 1      # 朝向索引：0=向左、1=向右、2=静止
        self.direction = (-1, 1, 0)[self._direct]
        self.direct_timer = 24 * random.randint(2, 5)
        self.move_timer = 24 * random.randint(2, 5)
        self.down = False
        self.down_y = 0.0
        self.down_speed = 3.0
        self.down_wait = 0
        self.y = 0.0

    def hand_rect(self) -> pygame.Rect:
        """手自身的判定框：用角色碰撞椭圆与手的像素轮廓做相交测试。

        手的贴图内容范围为 (-140,-76.5)–(140,76.5)，原点位于手心。
        """
        boss = self.boss
        hx = boss.x + self.offset
        hy = boss._root_y() + 18 + self.y
        return pygame.Rect(round(hx - 140), round(hy - 76.5), 280, 153)

    def step(self, world) -> None:
        boss = self.boss
        if self.down_wait > 0:
            self.down_wait -= 1
            if self.down_wait == 0:
                # 举起保持 24 帧后重置攻击编号，并清空本轮的接触命中记录。
                boss.attack_id += 1
                boss.contact_hits.clear()
                self.y = 0.0
                self.down_y = 0.0
                self.down_speed = 2.0
                self.move_timer = 24 * random.randint(3, 6)
            return
        if self.down:
            self.down_y += self.down_speed
            self.down_speed += 0.5
            if self.down_y >= 126:
                world.shake = max(world.shake, 0.2)
                # 落点在 y=126（手心到 root+18+126），判定用落点位置而不是上一帧
                self.y = 126.0
                player = world.player
                if not player.dead and self.hand_rect().colliderect(player.hit_rect):
                    dmg = player.take_damage(
                        400, boss.x + self.offset, "magic",
                        attack_id=boss.attack_id,
                        kb=(6 * (1 if self.offset >= 0 else -1), -8),
                        src_ns=boss.hit_ns)
                    if dmg:
                        world.add_damage_number(player.x, player.y - player.h - 8,
                                                dmg, "pnum")
                        world.add_effect("hero_hurt", player.x,
                                         player.y - player.h / 2)
                self.down = False
                self.down_y = 126.0
                self.y = 126.0
                self.down_wait = 24
            else:
                self.y = self.down_y
            return
        # 横移规则：向左每帧 -3 px、向右每帧 +3 px、静止不动；横向偏移夹在 ±400 内，越界即翻转方向。
        self.offset += self.direction * 3.0
        if self.offset < -400:
            self.offset, self.direction = -400.0, 1
            self._direct = 1
        elif self.offset > 400:
            self.offset, self.direction = 400.0, -1
            self._direct = 0
        self.direct_timer -= 1
        if self.direct_timer <= 0:
            # 朝向计时到期：索引按 0→1→2→0 循环，并重新随机 2~5 秒的间隔。
            self._direct = (self._direct + 1) % 3
            self.direction = (-1, 1, 0)[self._direct]
            self.direct_timer = 24 * random.randint(2, 5)
        self.move_timer -= 1
        if self.move_timer <= 0:
            self.down = True
            self.down_y = 0.0
            self.down_speed = 3.0


class MonsterBullet:
    """怪物发射的弹丸，也用于生成带特效的飞行物。"""

    def __init__(self, monster: "Monster", spec: dict, x: float, y: float,
                 facing: int = 1, hit_ns: int | None = None):
        self.monster = monster
        self.spec = dict(spec)
        self.x, self.y = float(x), float(y)
        self.facing = facing
        self.vx = float(spec.get("vx", 0.0)) * (facing if spec.get("facing_mul", True) else 1)
        self.vy = float(spec.get("vy", 0.0))
        self.accelerate = float(spec.get("accelerate", 0.0))
        self.max_speed = float(spec.get("max_speed", 0.0))
        self.radius = int(spec.get("radius", 18))
        life = spec.get("life", 2.0)
        # ``life=None`` 表示这种弹丸没有销毁帧事件（例如只有 1 帧、
        # 永不 destroy 的弹丸）：不做倒计时，只靠 hit_max/出屏/父对象回收。
        self.life: float | None = None if life is None else float(life)
        # 直线弹丸飞满 1000 px 后自动销毁，
        # 此时 life 只是兜底的上限。
        dist = spec.get("distance")
        self.distance: float | None = None if dist is None else float(dist)
        self.travelled = 0.0
        self.age = 0.0
        # 弹丸内的子图元（3 团火焰）使用独立时间轴：
        # 时间 = max(0, age - fade_in)，淡入期间冻结在第 1 帧。
        self.child_time = 0.0
        self.arm_delay = float(spec.get("arm_delay", 0.0))
        self.can_be_hit = bool(spec.get("can_be_hit", False))
        # 被击落后进入禁用状态，用 1 秒 alpha 淡出到透明再销毁。
        self.disabled = False
        self.fade = 1.0
        self.pre = bool(spec.get("pre", False))
        self.pre_timer = (float(self.life) if self.life is not None
                          else float(spec.get("pre_life", 0.4)))
        # 出场时 alpha 从 0 在 0.6 秒内过渡到 1：
        # 这里只影响视觉，伤害判定仍按每帧照常进行，停掉子动画
        # 只会冻结子时间轴，不会停止命中检测。
        self.fade_in = float(spec.get("fade_in", 0.0) or 0.0)
        self.fade_t = 0.0
        # 预警用的弹丸是普通动画对象而非伤害弹丸：预警阶段不结算伤害。
        self.no_hit = bool(spec.get("no_hit", False))
        self.dead = False
        attack = monster.attacks.get(spec.get("damage") or monster.action) or {}
        self.power = float(attack.get("power", 0.0))
        self.kind = attack.get("kind", "physics")
        self.kb = tuple(attack.get("kb") or (2, -5))
        self.effect = attack.get("effect")
        self.hit_max = int(spec.get("hit_max", attack.get("hit_max", 1)) or 1)
        self.interval = float(spec.get("interval", attack.get("interval", 4))) / 24.0
        self.hit_cd = 0.0
        self.hit_serial = 0
        monster._bullet_serial = int(getattr(monster, "_bullet_serial", 0)) + 1
        # 命中身份 = (hit_ns, attack_id, stage)，相当于给每颗弹丸一份实例名加攻击编号。
        # 普通子弹是独立实例，因此每颗拥有自己的命名空间；
        # Boss 的持续火焰复用本体攻击号，因此同一轮火共用一个号。
        if spec.get("shared_attack_id"):
            self.hit_ns = monster.hit_ns
            self.base_id = monster.attack_id - 1
        else:
            self.hit_ns = int(hit_ns) if hit_ns is not None else next_hit_ns()
            self.base_id = monster.attack_id
        self.clip_name = spec.get("clip", "")
        self.anim: Animation | None = None
        self._warned_missing_clip = False

    def _ensure_anim(self, assets: Assets) -> None:
        if self.anim is not None or not self.clip_name:
            return
        clip = assets.fx(self.clip_name)
        if clip is not None:
            self.anim = Animation(clip, loop=True)

    def _child_anim(self, child: dict) -> "Animation | None":
        """子图元动画（T15 C-7.1）：由 ``update()`` 写入独立的 ``child_time``。"""
        key = str(child.get("clip") or "")
        if not key:
            return None
        cache = getattr(self, "_child_anims", None)
        if cache is None:
            cache = {}
            self._child_anims = cache
        anim = cache.get(key)
        if anim is None:
            clip = self.monster.assets.fx(key)
            if clip is None:
                cache[key] = False
                return None
            anim = Animation(clip, loop=False)
            cache[key] = anim
        if anim is False:
            return None
        anim.time = min(self.child_time, 15.0 / 24.0)
        return anim

    def rect(self) -> pygame.Rect:
        """当前帧的命中/可见矩形（世界坐标）。

        ``spec["rect_frames"]`` 是逐帧表（第 n 项 = 动画第 n 帧，缺项 null 表示该帧
        没有可见内容、不判定），由探针脚本逐帧解析素材中的贴图坐标得出
        （贴图局部坐标 = 贴图原点坐标系）；没有逐帧表时退回半径为
        ``radius`` 的方形，保持其它怪物子弹的判定行为。
        """
        frames = self.spec.get("rect_frames")
        if frames:
            idx = (self.anim.frame_index + 1) if self.anim is not None else 1
            rec = frames[idx - 1] if 0 < idx <= len(frames) else None
            if not rec:
                return pygame.Rect(0, 0, 0, 0)
            ox, oy, w, h = (float(rec[0]), float(rec[1]),
                            float(rec[2]), float(rec[3]))
            if self.facing > 0:
                # 素材贴图默认朝左；朝右时以 x=0 为轴水平镜像。
                ox = -(ox + w)
            return pygame.Rect(round(self.x + ox), round(self.y + oy),
                               max(1, round(w)), max(1, round(h)))
        r = float(self.radius)
        return pygame.Rect(round(self.x - r), round(self.y - r),
                           max(1, round(2 * r)), max(1, round(2 * r)))

    def shot_down(self) -> bool:
        """把可击落的弹丸打成禁用状态。

        进入禁用状态后用 1 秒 alpha 淡出，淡出结束才销毁。返回本次是否
        首次命中（避免同一颗子弹被同一帧的两条判定重复加特效）。
        """
        if self.disabled or self.dead:
            return False
        self.disabled = True
        self.fade = 1.0
        return True

    def update(self, dt: float, world) -> None:
        if self.dead:
            return
        # ``pre`` 分支也必须加载贴图（预警动画共 24 帧），
        # 不能只在普通子弹路径加载，否则 draw() 会退化成自绘圆。
        self._ensure_anim(world.assets)
        if self.disabled:
            # 进入禁用状态后不再推进移动和命中（更新逻辑直接返回），
            # 只用 1 秒把 alpha 过渡到 0 再销毁。
            # 淡出期间不结算伤害、不移动。
            self.fade -= dt
            if self.fade <= 0:
                self.fade = 0.0
                self.dead = True
            return
        if self.pre:
            self.pre_timer -= dt
            if self.pre_timer <= 0:
                # 预警动画播到末帧时把自己移除，并触发一次范围命中；
                # 爆炸效果由 ``next`` 描述，交给新的弹丸对象继续播放。
                nxt = dict(self.spec.get("next") or {})
                child = dict(self.spec)
                child.update(nxt)
                child["pre"] = False
                child.pop("next", None)
                # 预警阶段专用的键不能继承给爆炸（pre 不结算伤害）。
                child.pop("no_hit", None)
                if "life" not in nxt:
                    child["life"] = max(0.35, float(self.spec.get("pre_life", 0.4)))
                world.spawn_monster_bullet(self.monster, child, x=self.x, y=self.y)
                self.dead = True
            return
        self._ensure_anim(world.assets)
        self.age += dt
        if self.fade_in > 0.0 and self.fade_t < self.fade_in:
            self.fade_t = min(self.fade_in, self.fade_t + dt)
        if self.life is not None:
            self.life -= dt
            if self.life <= 0:
                self.dead = True
                return
        if self.accelerate:
            sign = 1 if self.vx >= 0 else -1
            self.vx += sign * self.accelerate * dt
            if self.max_speed and abs(self.vx) > self.max_speed:
                self.vx = sign * self.max_speed
        self.x += self.vx * dt
        self.y += self.vy * dt
        if self.distance is not None:
            self.travelled += abs(self.vx) * dt
            if self.travelled >= self.distance:
                self.dead = True
                return
        if self.anim:
            self.anim.update(dt)
        # 三团子图元有**自己的**时间轴。
        # 宿主动画只有 1 帧（循环回绕），不能拿它的时间做同步；
        # 子时间轴从淡入结束（子图元开始播放）起算 15 帧，
        # 满 15 帧后由父弹丸销毁整个对象。
        children = self.spec.get("children")
        if children:
            self.child_time = max(0.0, self.age - self.fade_in)
            for child in children:
                anim = self._child_anim(child)
                if anim is not None:
                    anim.time = self.child_time
                    anim.update(0.0)
            if self.child_time >= 15.0 / 24.0:
                self.dead = True
                return
        self.hit_cd = max(0.0, self.hit_cd - dt)
        player = world.player
        if (self.age >= self.arm_delay and self.hit_cd <= 0 and not self.no_hit
                and self.hit_max > 0 and not player.dead):
            if self.rect().colliderect(player.body):
                bullet_attack_id = self.base_id + self.hit_serial + 1
                dmg = player.take_damage(
                    self.power, self.x, self.kind,
                    attack_id=bullet_attack_id, kb=self.kb,
                    src_ns=self.hit_ns)
                block = getattr(player, "hit_block", "")
                if dmg:
                    self.hit_serial += 1
                    world.add_damage_number(player.x, player.y - player.h - 8,
                                            dmg, "pnum")
                    world.add_effect("hero_hurt", player.x,
                                     player.y - player.h / 2)
                    world.assets.play("BeattackByRole1", 0.35)
                    if self.effect:
                        player.add_effect(self.effect)
                elif block == "miss":
                    # 魔法护盾格挡时只弹出 MISS 并返回命中成功，
                    # 由**子弹**侧记录命中 → miss 同样消耗一次命中次数。
                    self.hit_serial += 1
                    player.hit_ids.add((int(self.hit_ns),
                                        int(bullet_attack_id), 0))
                else:
                    # 霸体/技能无敌/该命中身份已结算：受击判定返回未命中，
                    # 因此不记录命中、不扣 hit_max、弹丸也不销毁；
                    # 持续火焰只是跳过伤害，本体继续飞行。这里同样不消耗次数，
                    # 下一帧继续判定（霸体结束后仍可命中）。
                    return
                self.hit_cd = max(self.interval, 0.05)
                self.hit_max -= 1
                if self.hit_max <= 0:
                    self.dead = True

    def draw(self, surface: pygame.Surface, camera_x: float) -> None:
        sx = round(self.x - camera_x)
        sy = round(self.y)
        # 兜底：调用方没走 update()（工具/首帧预览）时也要先尝试加载贴图，
        # 只有在 clip 真的不存在时才落回圆（B19-F1）。
        self._ensure_anim(self.monster.assets)
        alpha = 1.0
        if self.disabled:
            alpha = max(0.0, self.fade)
        elif self.fade_in > 0.0:
            # 出场淡入：alpha 从 0 在 0.6 秒内渐变到完全不透明。
            alpha = min(1.0, self.fade_t / self.fade_in)
        children = self.spec.get("children")
        if children and self.anim is not None:
            # 宿主弹丸内含 3 个火焰子图元（各自的 ox/oy/scale/rot 不同），
            # 三份共用同一帧计数（同时开始播放）。
            # 其中两个子图元带固定旋转角（+23.44°/-25.20°），
            # 因此三团火呈"三方向散开"的效果，而不是平行平移。
            for child in children:
                child_anim = self._child_anim(child)
                if child_anim is None:
                    continue
                img = child_anim.frame
                sc = float(child.get("scale", 1.0) or 1.0)
                rot = float(child.get("rot", 0.0) or 0.0)
                base_w = max(1, int(round(img.get_width() * sc)))
                base_h = max(1, int(round(img.get_height() * sc)))
                if sc != 1.0:
                    img = pygame.transform.smoothscale(img, (base_w, base_h))
                ax = child_anim.clip.anchor_x * sc
                ay = child_anim.clip.anchor_y * sc
                ox = float(child.get("ox", 0.0))
                if self.facing > 0:
                    # 翻转朝向时整个弹丸容器一起镜像：图像、旋转角
                    # 以及子图元偏移都以 x=0 为轴对称翻转。
                    img = pygame.transform.flip(img, True, False)
                    ax = base_w - ax
                    ox = -ox
                    rot = -rot
                if abs(rot) > 1e-6:
                    # 素材中旋转角为正表示顺时针，而 pygame.rotate 以逆时针为正，故取负值。
                    img = pygame.transform.rotate(img, -rot)
                    # pygame 旋转围绕图像中心进行，因此先把子图元原点（锚点）
                    # 相对中心的偏移一起做同样的旋转，再把图贴回子图元
                    # 的目标位置。
                    dx = ax - base_w / 2.0
                    dy = ay - base_h / 2.0
                    phi = math.radians(-rot)
                    rx = dx * math.cos(phi) + dy * math.sin(phi)
                    ry = -dx * math.sin(phi) + dy * math.cos(phi)
                    ax = img.get_width() / 2.0 + rx
                    ay = img.get_height() / 2.0 + ry
                if alpha < 1.0:
                    img = img.copy()
                    img.set_alpha(max(0, min(255, int(255 * alpha))))
                surface.blit(img, (round(sx + ox - ax),
                                   round(sy + float(child.get("oy", 0.0)) - ay)))
            return
        if self.anim is not None:
            img = self.anim.frame
            ax = self.anim.clip.anchor_x
            # 朝向翻转规则：只有整体水平镜像（朝右）时才翻转图像；
            # 本实现用 facing>0 表示朝右，与这一条件等价。
            # 不能用 vx 判断方向：
            # vx==0 的定点特效会永远不镜像，而朝左时反而画在右边。
            if self.facing > 0:
                img = pygame.transform.flip(img, True, False)
                ax = self.anim.clip.width - ax
            if alpha < 1.0:
                img = img.copy()
                img.set_alpha(max(0, min(255, int(255 * alpha))))
            surface.blit(img, (round(sx - ax),
                               round(sy - self.anim.clip.anchor_y)))
            return
        if self._warned_missing_clip is False:
            self._warned_missing_clip = True
            log.warning("monster bullet clip %r missing; fallback circle drawn",
                        self.clip_name)
        pygame.draw.circle(surface, (210, 160, 60), (sx, sy), self.radius)
        pygame.draw.circle(surface, (255, 240, 180), (sx, sy), max(2, self.radius // 3))


class Monster:
    """数据驱动的怪物实现。

    根时间轴上的动画片段充当状态选择器：``action`` 指定当前片段，片段以
    24 帧/秒播放，片段内的帧事件（``actions[name]["events"]``）驱动具体
    逻辑。AI 模板由通用的智能逻辑和各个首领的专用覆盖组合而成。
    """

    # 界面基准点的横向世界坐标：画面原点固定在 (0,0)，只有场景层随镜头滚动，
    # 基准点本身被放在横向 约 470 像素处。首领的屏幕内判定需要
    # 先做本地坐标到全局坐标的换算，再减去这个偏移才是屏幕横坐标；若漏减，
    # 所有首领的入场与出场边界都会整体偏移 470 像素。
    POINTMC_X = 470.0

    def __init__(self, enemy_type: int, x: float, ground_y: float, assets: Assets,
                 level: Level | None = None, stop_idx: int = -1,
                 player_level: int | None = None):
        self.assets = assets
        self.type = int(enemy_type)
        self.level = level
        self.stop_idx = stop_idx
        base = MONSTER_DEFS.get(self.type) or MONSTER_DEFS.get(1) or {}
        self.data = json.loads(json.dumps(base)) if base else {}
        if not self.data:
            self.data = {"id": self.type, "name": f"怪物{self.type}", "hp": 50,
                         "def": 0, "exp": 5, "gxp": 1, "speed": 72.0, "see": 300.0,
                         "range": 150.0, "attback": 0.5, "is_boss": False,
                         "probability": 0.15, "fallList": [], "attacks": {},
                         "actions": {"wait": {"frames": 1, "loop": True,
                                              "events": [], "sticks": []}},
                         "ai": {"type": "melee"}, "bullets": {}, "specials": []}
        self.stats = self.data          # 兼容旧接口约定：掉落表、掉落概率等字段直接挂在 stats 上
        self.name = self.data.get("name") or f"怪物{self.type}"
        self.attacks: dict = self.data.get("attacks") or {}
        self.actions: dict = self.data.get("actions") or {
            "wait": {"frames": 1, "loop": True, "events": [], "sticks": []}}
        self.behavior: dict = self.data.get("ai") or {"type": "melee"}
        self.specials = set(self.data.get("specials") or [])
        self.bullet_specs: dict = self.data.get("bullets") or {}
        self.hitbox = self.data.get("hitbox") or {"w": 40, "h": 60, "ox": 0, "oy": 0}

        hp = int(self.data.get("hp", 50))
        defense = int(self.data.get("def", 0))
        exp = int(self.data.get("exp", 0))
        gxp = int(self.data.get("gxp", 0))
        is_boss = bool(self.data.get("is_boss"))
        attback = float(self.data.get("attback", 0.5))
        fall_list = list(self.data.get("fallList") or [])
        probability = float(self.data.get("probability", 0.15))
        scale = self.data.get("level_scale")
        if scale:
            kind = scale.get("kind")
            if kind == "level_is":
                same = (level is not None and
                        getattr(level, "id", "") == scale.get("level"))
                variant = scale.get("true" if same else "false") or {}
                hp = int(variant.get("hp", hp))
                exp = int(variant.get("exp", exp))
                gxp = int(variant.get("gxp", gxp))
                is_boss = bool(variant.get("is_boss", is_boss))
                if not variant.get("falls", True):
                    fall_list = []
            elif kind == "team_level":
                high = int(player_level or 1) > int(scale.get("threshold", 20))
                variant = scale.get("true" if high else "false") or {}
                hp = int(variant.get("hp", hp))
                defense = int(variant.get("def", defense))
                exp = int(variant.get("exp", exp))
                gxp = int(variant.get("gxp", gxp))
                attback = float(variant.get("attback", attback))
                _apply_effect_patch(self.attacks, variant.get("attacks") or {})
            elif kind == "total_stage":
                stage, sub = _level_ids(level)
                total = (stage - 1) * 3 + sub if stage < 4 else 10
                try:
                    hp = int(eval(scale.get("hp", "100"),
                                  {"__builtins__": {}}, {"T": total}))
                except Exception:
                    hp = int(self.data.get("hp", 100))

        self.is_boss = is_boss
        self.level_boss = bool(level is not None and
                               getattr(level, "boss_enemy_type", None) == self.type)
        self.chain_spawned = False
        # 召唤者被销毁时，先销毁它召唤出来的从属怪物。
        self.summoner: "Monster | None" = None
        self.max_hp = self.hp = max(1, hp)
        self.defense = defense
        self.exp = exp
        self.gxp = gxp
        self.probability = probability
        self.fallList = fall_list
        self.speed = float(self.data.get("speed", 0.0))
        self.see = float(self.data.get("see", 300.0))
        self.range = float(self.data.get("range", 150.0))
        self.attback = attback
        self.is_fly = bool(self.data.get("is_fly")) or self.behavior.get("type") in (
            "flying", "flying_dive")

        self.colipse_bottom = float(self.data.get("colipse_bottom", 0.0) or 0.0)
        self.x, self.y = float(x), float(ground_y)
        self.support_y = float(ground_y)
        self.support_wall = None
        self.vx = self.vy = 0.0
        self.on_ground = False
        self.facing = -1
        self.w = max(24, int(self.hitbox.get("w", 40)))
        self.h = max(24, int(self.hitbox.get("h", 60)))
        self.drop_timer = 0.0
        self.state = "idle"
        self.action = "wait"
        self.action_spec = self.actions.get("wait")
        self.frame = 1
        self.tick = 0
        # 巡逻计时：一个 0~240 的帧计数器配合 72/96 帧的行走窗口。``walk_dir``
        # 记录当前行走方向（0 表示停下），必须跨帧保留，因为每一帧的横向速度
        # 都是从这个方向重算出来的。若每帧都重新随机方向，怪物就会在原地左右
        # 抖动，走不出一个完整的 72/96 帧窗口。
        self.count = 0
        # 行走窗口长度默认 72 帧；随机到 96 帧时走得更远，形成步幅差异。
        self.stop_num = 72
        self.walk_dir = 0
        self.attack_id = 1
        self.contact_hits: set[int] = set()
        # 命中身份命名空间：World 在生成怪物时会用 ``world.new_hit_ns()``
        # 覆盖；直接构造（测试/工具）时则退回全局兜底计数器。
        self.hit_ns: int = next_hit_ns()
        self.hit_ids: set[HitKey] = set()
        self.cd = {1: 0, 2: 0, 3: 0, 4: 0}
        self.target = None
        self.bcount = 0
        self.was_hit = False
        self.back_time = 0
        self.invuln_frames = 0
        self.skip_frame = False
        self.hurt_frames = 0
        self.dead = False
        self.death_timer = 0.0
        self.death_duration = 1.2
        self.death_notified = False
        self._death_dropped = False
        self._death_destroyed = False
        self._boss_dead_fired = False
        self.removed = False
        self.hp_slip = 0.0
        self.lifetime = 0.0
        self.pending_death = False
        self.acc = 0.0
        self._world = None
        self._bullet_serial = 0
        self.frozen = False
        self.grabbed = False
        self._idle_variant = "wait"
        self._walk_variant = "walk"
        self._last_idle = ""

        self.patrol_dir = -1
        self.patrol_timer = random.randint(36, 90)
        self.patrol_stop = 0
        # 飞行相关状态
        self.hover = 90.0
        # 凤凰形态（9 号怪物）
        self.floor_timer = 24 * random.randint(10, 20)
        self.fly_timer = 0
        self.egg = False
        self.egg_timer = 0
        self.egg_hits = 0
        self.used_egg = False
        # 19 号怪物的阶段切换
        self.summoned = False
        # 22 号怪物的冲锋
        self.charge_dir = -1
        self.charge_timer = 0
        self.charge_invuln = False
        self.charge_run = 0
        self.charge_returning = False
        self._charge_last_x = self.x
        # 23 号怪物的抓取
        self.grab_target = None
        self.grab_ticks = 0
        # 24 号怪物
        self.heart_alpha = 0.0
        self.heart_phase = "hide"
        self.heart_timer = random.randint(120, 216)
        # 24 号怪物的心脏：预先画进身体图里的心脏在绘制时要裁掉，改用独立的
        # 23 帧心脏特效层（相对根节点偏移 (17.5,116.1)，帧号 = tick % 23）。
        self._heart_clip = None
        if self.type == 24:
            self._heart_clip = self.assets.fx("boss24_heart")
        self.fire_timer = 24 * random.randint(2, 6)
        self.fire_count = 2
        self.hands: list[BossHand] = []
        if "hands" in self.specials:
            self.hands = [BossHand(self, -1), BossHand(self, 1)]
        # 18 号怪物的俯冲
        self.invisible = False
        self.dive_timer = 0
        self.dive_target = (0.0, 0.0)
        self.lunge_sign = 1

        self._select_idle_variant()
        self._play(self._idle_variant)

    # ------------------------------------------------------------------ 动作片段
    def _attack_actions(self) -> list[str]:
        """返回既有攻击数据又有对应动作片段的攻击动作名（供关卡检查工具使用）。"""
        return [name for name in self.attacks if name in self.actions]

    def _clip(self, action: str):
        clip = self.assets.clips.get(f"monster/{self.type}/{action}")
        if clip is None:
            clip = self.assets.clips.get(f"monster/{self.type}/wait")
        if clip is None:
            clip = self.assets.clips.get("monster/1/wait")
        return clip

    def _select_idle_variant(self) -> None:
        if self.type == 19:
            low = self._low_hp()
            self._idle_variant = "wait2" if low else "wait1"
            self._walk_variant = "walk2" if low else "walk1"
        elif self.type == 9:
            self._idle_variant = "fly" if self.is_fly else "wait"
            self._walk_variant = "fly" if self.is_fly else "walk"
        else:
            self._idle_variant = "wait"
            self._walk_variant = "walk"

    def _play(self, action: str) -> None:
        if action not in self.actions:
            action = self._idle_variant if self._idle_variant in self.actions else "wait"
        if action not in self.actions:
            return
        self.action = action
        self.action_spec = self.actions[action]
        self.frame = 1
        self._fire_events(1)

    def _fire_events(self, frame: int) -> None:
        # 同一帧内的 ``end``（切换动作）要排在生成类操作之后执行：怪物身体
        # 的帧事件（例如命中特效、命中三段的前置动作）先跑，根时间轴最后才
        # 切动作。动作数据里两者落在同一帧，并固定按 [end, spawn] 导出；若照
        # 这个顺序直接执行，生成操作会落在已经切换的动作上，导致某些怪物的
        # 毒雾等弹幕一颗都生成不出来。
        pending_end: list[dict] = []
        for ev in self.action_spec.get("events") or []:
            if int(ev.get("frame", -1)) != frame:
                continue
            for op in ev.get("ops") or []:
                if op.get("op") == "end":
                    pending_end.append(op)
                else:
                    self._do_op(op)
        for op in pending_end:
            self._do_op(op)

    def _advance_clip(self) -> None:
        spec = self.action_spec
        if not spec:
            return
        frames = max(1, int(spec.get("frames", 1)))
        if self.frame < frames:
            self.frame += 1
            self._fire_events(self.frame)
            return
        if spec.get("loop"):
            self.frame = 1
            self._fire_events(1)
            return
        self._on_clip_end()

    def _on_clip_end(self) -> None:
        if self.state == "attack":
            if self.grab_target is not None:
                return
            self._set_idle()
        elif self.state == "hurt":
            self._set_idle()
        elif self.state == "dead":
            pass
        elif self.state != "egg":
            self._set_idle()

    def _set_idle(self) -> None:
        self.state = "idle"
        self.vx = 0
        self._select_idle_variant()
        if self.action != self._idle_variant:
            self._play(self._idle_variant)

    def _set_walk(self) -> None:
        self.state = "walk"
        if self.action != self._walk_variant:
            self._play(self._walk_variant)

    # ------------------------------------------------------------------ 操作指令
    def _do_op(self, op: dict) -> None:
        kind = op.get("op")
        if kind == "end":
            self._op_end(str(op.get("state", "wait")))
        elif kind == "new_attack":
            self.attack_id += 1
            self.contact_hits.clear()
        elif kind == "spawn":
            self._op_spawn(str(op.get("fn", "")))
        elif kind == "shake":
            if self._world is not None:
                self._world.shake = max(self._world.shake,
                                        int(op.get("value", 5)) / 24.0)
        elif kind == "lunge":
            speed = {(9, "hit2"): 600.0, (23, "hit2"): 360.0,
                     (18, "hit1"): 480.0}.get((self.type, self.action), 300.0)
            if (self.type, self.action) == (18, "hit1"):
                # 18 号怪物连续突进时在第 34/37/40/43/46 帧左右交替，速度方向逐次反号。
                self.lunge_sign = -self.lunge_sign
                self.vx = self.lunge_sign * speed
            else:
                self.vx = self.facing * speed
        elif kind == "stop":
            self.vx = 0
        elif kind == "grab":
            self._try_grab()
        elif kind == "grab_tick":
            self._grab_tick()
        elif kind == "drop":
            # 尸体播到死亡动作的最后一帧时才结算掉落，避免怪物刚倒下就弹出物品。
            if self._world is not None:
                self._world.drop_on_death(self)
        elif kind == "destroy":
            # 通用销毁：移除怪物实体。27 号怪物（宝箱）被击杀时还要补一次
            # 掉落结算，因为它的死亡流程不会经过常规的掉落帧。
            self._death_destroyed = True
            if (self._world is not None and self.type == 27
                    and self.hp <= 0):
                self._world.drop_on_death(self)
        elif kind == "boss_dead":
            if self._world is not None and not self._boss_dead_fired:
                self._boss_dead_fired = True
                # 首领死亡动画播放中途就会隐藏身体；这里只标记不可见，并让实体
                # 至少保留到第 13 帧的结算点，避免死亡特效到场前尸体先被移除。
                self.invisible = True
                self.death_timer = max(self.death_timer, 13 * LOGIC_DT)
                self._world.spawn_boss_dead(self)

    def _op_end(self, state: str) -> None:
        if self.action == "hit5":
            if self.frame <= 28 and self.grab_target is None:
                self._try_grab()
            if self.grab_target is not None and self.frame < 130:
                return
            if self.frame >= 130:
                self._release_grab()
                self.cd[4] = 360
        if state == "fly" and not self.is_fly:
            state = "wait"
        if self.is_fly and state == "wait" and "fly" in self.actions:
            state = "fly"
        self.vx = 0
        if state in self.actions:
            self._play(state)
            self.state = ("walk" if state in ("walk", "walk1", "walk2", "fly")
                          else "idle")
        else:
            self._set_idle()

    def _op_spawn(self, fn: str) -> None:
        world = self._world
        if world is None:
            return
        low = fn.lower()
        if low == "dohit2pre":
            self._start_dive()
            return
        if low == "showhit1":
            self._show_hit1()
            return
        self._spawn_action_bullet(self.action)

    def _spawn_action_bullet(self, action: str) -> None:
        world = self._world
        spec = self.bullet_specs.get(action)
        if world is None or not spec:
            return
        world.spawn_monster_bullet(self, spec)

    # ------------------------------------------------------------- 目标选择
    def _low_hp(self) -> bool:
        return self.max_hp > 0 and self.hp / self.max_hp < 0.7

    def _acquire(self, player) -> None:
        if self.target is not None:
            if self.target.dead:
                self.target = None
            return
        if "passive_until_hit" in self.specials and not self.was_hit:
            return
        if player.dead:
            return
        # 当前锁定关卡段刷出的怪物始终把英雄当作目标：即使距离超过 300 的
        # 常规视野，也直接锁定，保证锁定区域内的怪物一定会主动应战。
        stop = getattr(self._world, "active_stop", None)
        if stop is not None and self.stop_idx == getattr(stop, "idx", None):
            self.target = player
            return
        if (abs(player.y - self.y) <= self.range
                and abs(player.x - self.x) < max(self.see, 40.0)):
            self.target = player

    def _check_can_pass(self, world) -> bool:
        """处理“禁止继续前进”与“掉头”两类关卡标记。

        怪物横坐标距“禁止继续前进”标记 30 像素以内时，取消“攻击中的怪物
        忽略掉头标记”这一豁免；当掉头标记的纵向范围覆盖怪物中心点
        （y - 高度/2）且横向距离在 30 像素以内时，让怪物掉头；若在 20 像素
        以内，则放行并延迟 AI 24 帧。

        这里只写 ``bcount``、翻转朝向并清空目标，速度由后续每帧的移动逻辑
        按新方向重算，怪物因此能立刻走出 20~30 像素的夹缝。此处绝不能把
        ``vx`` 归零或调用 ``_set_idle()``：位置一旦被钉住，标记每帧都会
        刷新 ``bcount``，AI 再也没有机会执行，朝向还会逐帧反复翻转，表现为
        贴墙原地抽搐。具体推导见“怪物空气墙抽搐修复方案”第 4、6.2 节。
        """
        level = getattr(world, "level", None)
        if level is None:
            return True
        can = True
        for m in getattr(level, "no_continue", []):
            if abs(self.x - float(m["x"])) <= 30.0:
                can = False
        my = self.y - self.h / 2.0
        for m in getattr(level, "turnbacks", []):
            if self.state == "attack" and can:
                continue
            top = float(m["y"]) - float(m["h"]) / 2.0
            bottom = float(m["y"]) + float(m["h"]) / 2.0
            if not (top < my < bottom):
                continue
            dx = float(m["x"]) - self.x            # 标记位置减去怪物位置
            if abs(dx) > 30.0:
                continue
            self.bcount = 24                       # 只延迟 AI，不限制移动
            if abs(dx) <= 20.0:
                # 标记命中后先延迟 AI，再放行：不转向，保持前进。这里还必须
                # 把正在发呆的怪物推走：只要停留在 20 像素窗口内，``bcount``
                # 每帧都会被刷新，发呆的怪物将永远等不到下一次 AI 计算，只能
                # 原地卡死。
                if self.state == "idle" and self.speed > 0:
                    self.facing = -1 if dx > 0 else 1
                    self.vx = self.facing * float(self.speed)
                    self._set_walk()
                return True
            # 迟滞处理：已经在远离标记的怪物不再翻转方向，否则它会在
            # 20~30 像素的夹层里每帧来回掉头，形成抖动循环。
            if self.state == "walk" and self.vx != 0 and self.vx * dx < 0:
                return False
            # 掉头处理：只翻转朝向并继续移动，不打断正在攻击、受击或静止的
            # 怪物，也不清空它们的动作片段和击退状态。
            if self.state in ("idle", "walk") and self.speed > 0:
                self.facing = -1 if dx > 0 else 1
                self.vx = self.facing * float(self.speed)
                if self.state != "walk" or self.action != self._walk_variant:
                    self._set_walk()
                self.target = None                 # 掉头后清空当前目标
                return False
            return False
        return True

    # ------------------------------------------------------------------- 决策
    def _think(self) -> None:
        world = self._world
        if world is None:
            return
        player = world.player
        self._acquire(player)
        kind = self.behavior.get("type", "melee")
        if kind == "static":
            self.vx = 0
            if self.state != "idle":
                self._set_idle()
            return
        if kind == "charge":
            self._think_charge(world)
            return
        if kind == "boss24":
            self.vx = 0
            return
        if kind == "phoenix":
            self._think_phoenix(world)
            return
        if kind == "boss23":
            self._think_boss23(world)
            return
        if kind == "boss26":
            self._think_boss26(world)
            return
        if kind == "flying_dive":
            self._think_dive(world)
            return
        if kind == "flying":
            self._think_flying(world)
            return
        if self.target is None:
            self._patrol()
            return
        if kind == "kiter":
            self._think_kiter(world)
            return
        if kind == "tiered":
            self._think_tiered(world)
            return
        self._think_melee(world)

    def _patrol(self) -> None:
        self.patrol_timer -= 1
        if self.patrol_timer <= 0:
            self.patrol_timer = random.randint(72, 126)
            direction = random.choice((-1, 1))
            if self._world is not None:
                screen_x = self.x - self._world.camera_x
                if screen_x < 120:
                    direction = 1
                elif screen_x > 820:
                    direction = -1
            self.patrol_dir = direction
            self.patrol_stop = 0 if random.random() < 0.5 else random.randint(12, 36)
        if self.patrol_stop > 0:
            self.patrol_stop -= 1
            self.vx = 0
            if self.state != "idle":
                self._set_idle()
            return
        self.facing = self.patrol_dir
        self.vx = self.facing * self.speed
        if self.state != "walk":
            self._set_walk()

    def _chase(self, target) -> None:
        self.facing = 1 if target.x > self.x else -1
        self.vx = self.facing * self.speed
        if self.state != "walk":
            self._set_walk()

    def _screen_x(self) -> float:
        """屏幕横坐标：把本地横坐标换算到全局后，再减去界面基准点的偏移。"""
        cam = self._world.camera_x if self._world is not None else 0.0
        return self.x - cam - self.POINTMC_X

    def _normal_walk(self) -> None:
        """普通巡逻行走：每个 241 帧周期重新选一次方向。

        周期走到 ``count == 12`` 时根据屏幕边缘挑方向，然后连续行走
        72 或 96 帧，结束时有一半概率停下，再等 ``rand*30`` 帧才把计数器
        归零。与追目标不同，这里的方向一旦选定就不会每帧从目标位置重算。
        """
        if self.count == 12:
            pct = 50
            screen_x = self._screen_x()
            if screen_x < -400.0:
                pct = 0
            elif screen_x > 400.0:
                pct = 100
            # 按百分比随机选向：随机数小于 pct 就向左，否则向右。
            self.walk_dir = -1 if random.uniform(0, 100) < pct else 1
            self.stop_num = 72 if random.uniform(0, 100) < 50 else 96
        if self.count >= self.stop_num:
            if random.uniform(0, 100) < 50:        # 50% 概率停下
                self.walk_dir = 0
            if self.count >= self.stop_num + random.random() * 30:
                self.count = 0                     # 等待结束，计数器归零
        if self.walk_dir:
            self.facing = self.walk_dir
            self.vx = self.facing * self.speed
            if self.state != "walk":
                self._set_walk()
        else:
            self.vx = 0
            if self.state != "idle":
                self._set_idle()

    def _stop(self) -> None:
        self.vx = 0
        if self.state not in ("attack", "hurt", "dead"):
            self._set_idle()

    def _try_attack(self, action: str, father: int = 0) -> bool:
        if action not in self.actions:
            return False
        if self.target is not None:
            self.facing = 1 if self.target.x > self.x else -1
        self.state = "attack"
        self.vx = 0
        self.attack_id += 1
        self.contact_hits.clear()
        if father:
            self.invuln_frames = max(self.invuln_frames, father)
        self._play(action)
        spec = self.bullet_specs.get(action)
        if spec and int(spec.get("frame", 0)) == 0:
            self._spawn_action_bullet(action)
        return True

    def _think_flying(self, world) -> None:
        target = self.target
        if target is None:
            self.vx = self.facing * self.speed * 0.6
            if self.state != "walk":
                self._set_walk()
            return
        dx = target.x - self.x
        adx, ady = abs(dx), abs(target.y - self.y)
        self.facing = 1 if dx > 0 else -1
        if self.back_time > 0:
            self.vx = -self.facing * self.speed
            self.vy = -80.0 if self.y > 150 else 0.0
            if self.state != "walk":
                self._set_walk()
            return
        if ady > self.range * 2:
            self._hover(target)
            return
        if adx > self.range:
            self._chase(target)
            self._hover(target)
            return
        self.vx = 0
        if self.y < target.y - self.hover:
            self.vy = min(self.vy + 12, 4 * 24)
        elif self.y > target.y - self.hover + 20:
            self.vy = max(self.vy - 12, -4 * 24)
        else:
            self.vy *= 0.8
        if self.state != "idle":
            self._set_idle()
        if self.tick % 36 == 0 and random.random() < self.attback:
            if self._try_attack("hit1"):
                self.back_time = int(self.behavior.get("back_time", 72))

    def _think_melee(self, world) -> None:
        target = self.target
        dx = target.x - self.x
        adx, ady = abs(dx), abs(target.y - self.y)
        if ady > self.range * 2:
            self._patrol()
            return
        if adx > self.range:
            self._chase(target)
            return
        self.facing = 1 if dx > 0 else -1
        self.vx = 0
        if self.tick % 36 == 0:
            if random.random() < self.attback:
                self._try_attack("hit1")
            else:
                self._stop()
        elif self.state != "idle":
            self._stop()

    def _think_tiered(self, world) -> None:
        target = self.target
        dx = target.x - self.x
        adx, ady = abs(dx), abs(target.y - self.y)
        if ady > self.range * 2:
            self._patrol()
            return
        self.facing = 1 if dx > 0 else -1
        matched = None
        for tier in self.behavior.get("tiers") or []:
            lo = float(tier.get("min_dx", 0))
            hi = float(tier.get("max_dx", 1e9))
            if lo <= adx <= hi:
                matched = tier
                break
        if matched is None or matched.get("follow"):
            self._chase(target)
            return
        skill = matched.get("skill") or {}
        slot = int(skill.get("slot", 1))
        mod = matched.get("mod")
        ready = self.cd.get(slot, 0) <= 0
        if ready and (mod is None or self.tick % int(mod) == 0):
            action = skill.get("action", "hit1")
            if skill.get("low_action") and self._low_hp():
                action = skill["low_action"]
            if self._try_attack(action, father=int(skill.get("father", 0))):
                self.cd[slot] = int(skill.get("cd", 120))
            return
        if adx > self.range:
            self._chase(target)
            return
        self.vx = 0
        mod_fb = int(matched.get("mod") or 36)
        if self.tick % mod_fb == 0 and random.random() < self.attback:
            fallback = self.behavior.get("fallback", "hit1")
            if self._low_hp() and f"{fallback}-2" in self.actions:
                fallback = f"{fallback}-2"
            self._try_attack(fallback)
        elif self.state != "idle":
            self._stop()

    def _think_kiter(self, world) -> None:
        target = self.target
        dx = target.x - self.x
        adx = abs(dx)
        self.facing = 1 if dx > 0 else -1
        retreat = float(self.behavior.get("retreat_dx", 200))
        approach = float(self.behavior.get("approach_dx", 350))
        # 攻击目标判定：每 24 帧先掷一次攻击判定，
        # 其余帧维持与英雄的距离。
        if self.tick % int(self.behavior.get("mod", 24)) == 0:
            if random.random() < self.attback:
                if self._try_attack(self.behavior.get("attack_action", "hit1")):
                    return
        if adx <= retreat:
            self.facing = -1 if dx > 0 else 1
            self.vx = self.facing * self.speed
            if self.state != "walk":
                self._set_walk()
            return
        if adx >= approach:
            self._chase(target)
            return
        self.vx = 0
        if self.state != "idle":
            self._set_idle()

    def _think_charge(self, world) -> None:
        """冲锋技的移动决策。

        判定量取角色屏幕坐标相对画面参考点（本实现固定在 x=470）的偏移；
        偏移小于 -360 或大于 400 即到达边界，分别对应屏幕 x=110 与 x=870；
        冲锋期间每帧据此判断是否该停下或掉头。
        """
        if self.charge_invuln:
            self.charge_run += 1
            self.facing = self.charge_dir
            self.vx = self.charge_dir * self.speed
            if self.state != "walk":
                self._set_walk()
            rel_x = self.x - world.camera_x - self.POINTMC_X
            outside = rel_x < -360 or rel_x > 400
            # 贴墙兜底：位移被关卡夹取后 x 不再变化，
            # 此时屏幕坐标可能永远到不了阈值 ⇒ 按“被挡的那一侧”当作边界停冲。
            if (self.charge_run > 2 and self.speed > 0
                    and abs(self.x - self._charge_last_x) < 0.5):
                self._stop_charge(-400.0 if self.charge_dir < 0 else 400.0)
                return
            self._charge_last_x = self.x
            if self.charge_returning:
                # 从边界掉头回来时先跑回场内，再允许再次触发停冲（否则会在
                # 阈值线上被反复停下，等于卡死）。
                if not outside:
                    self.charge_returning = False
            elif outside:
                self._stop_charge(rel_x)
            return
        self.vx = 0
        if self.state != "idle":
            self._set_idle()
        self.charge_timer -= 1
        if self.charge_timer <= 0:
            self._start_charge(world)

    def _start_charge(self, world) -> None:
        # 起手换新的攻击编号、进入霸体并开启冲锋位移。
        last = int(self.behavior.get("last_charge_dir", 0) or 0)
        if last:
            # 上次停在边界后按上次的边界方向反向起跑（不再朝玩家，避免贴墙打转）
            self.charge_dir = -last
        else:
            self.charge_dir = 1 if self.x < world.player.x else -1
        rel_x = self.x - world.camera_x - self.POINTMC_X
        self.charge_invuln = True
        self.charge_run = 0
        # 从停冲状态、或本身就在界外起步时，先朝场内跑；回场后本标志清除，
        # 之后再遇到边界就能正常停冲（不会因为出生在界外而永久免停）。
        self.charge_returning = bool(last) or rel_x > 400 or rel_x < -360
        self.attack_id += 1
        self.contact_hits.clear()

    def _stop_charge(self, rel_x: float) -> None:
        # 停冲：关闭霸体与冲锋位移，速度清零。
        self.charge_invuln = False
        self.charge_run = 0
        self.vx = 0
        # 这里记录的是**边界侧**（左/右），不是移动方向：
        # 出生在屏幕外时下一次冲锋才会朝场内。贴墙兜底传入 ±400 时也要
        # 落到正确一侧，故用 >=（正常流程只传 rel_x，恰好 400 不会触发）。
        self.behavior["last_charge_dir"] = 1 if rel_x >= 400 else -1
        self.charge_timer = int(self.behavior.get("stop_frames", 72))
        self._set_idle()

    def _think_phoenix(self, world) -> None:
        if self.egg:
            return
        if self.is_fly:
            self.fly_timer -= 1
            if self.fly_timer <= 0:
                self.is_fly = False
                self.y = 150.0
                self.vy = 0
                self.floor_timer = 24 * random.randint(10, 20)
                self._select_idle_variant()
                self._set_idle()
        else:
            self.floor_timer -= 1
            if self.floor_timer <= 0:
                self.is_fly = True
                self.vy = -10 * 24
                self.invuln_frames = max(self.invuln_frames, 72)
                self.fly_timer = 24 * random.randint(10, 20)
                self._select_idle_variant()
                self._set_idle()
        target = self.target
        if target is None:
            self._patrol()
            return
        dx = target.x - self.x
        adx, ady = abs(dx), abs(target.y - self.y)
        self.facing = 1 if dx > 0 else -1
        if ady > self.range * 2:
            self._patrol()
            return
        if self.tick % 24 != 0:
            if self.is_fly:
                self._hover(target)
            elif adx > self.range:
                self._chase(target)
            elif self.state != "idle":
                self._stop()
            return
        if self.is_fly:
            # 空中阶段出手判定：
            #   距离 > 攻击距离   → 50% 概率放技能 1（空中即 hit1）并继续贴近
            #   距离 <= 150       → 只清速度，不起手
            #   150 < 距离 <= 400 → 30% 概率放技能 2（hit2），否则技能 1
            if adx > self.range:
                self._hover(target)
                if random.random() < 0.5 and self.cd[1] <= 0:
                    self._try_attack("hit1")
                    self.cd[1] = 48
            elif adx > 150:
                if self.cd[2] <= 0 and random.random() < 0.3:
                    self._try_attack("hit2")
                    self.cd[2] = 130
                elif self.cd[1] <= 0:
                    self._try_attack("hit1")
                    self.cd[1] = 48
                else:
                    self._hover(target)
            else:
                self._hover(target)
        else:
            # 地面阶段：距离 <= 150 → 直接放 hit4；
            # 150 < 距离 <= 攻击距离 → 30% 概率放 hit2；
            # 否则放 hit3；再远则继续贴近。
            if adx > self.range:
                self._chase(target)
            elif adx <= 150:
                self._try_attack("hit4")
            elif self.cd[2] <= 0 and random.random() < 0.3:
                self._try_attack("hit2")
                self.cd[2] = 130
            elif self.cd[1] <= 0:
                self._try_attack("hit3")
                self.cd[1] = 48
            elif self.state != "idle":
                self._stop()

    def _hover(self, target) -> None:
        if self.y < target.y - self.hover:
            self.vy = min(self.vy + 0.5 * 24, 4 * 24)
        elif self.y > target.y - self.hover + 20:
            self.vy = max(self.vy - 0.5 * 24, -4 * 24)
        else:
            self.vy *= 0.8
        self.vx = self.facing * self.speed

    def _think_boss23(self, world) -> None:
        target = self.target
        if target is None:
            self._patrol()
            return
        dx = target.x - self.x
        adx = abs(dx)
        self.facing = 1 if dx > 0 else -1
        if adx <= 80:
            if self.cd[4] <= 0 and self._try_attack("hit5"):
                self.cd[4] = 360
            else:
                self._stop()
            return
        if adx <= 100:
            if self.cd[3] <= 0 and self._try_attack("hit4", father=54):
                self.cd[3] = 360
            elif random.random() < 0.8:
                self._try_attack("hit1")
            else:
                self._patrol()
            return
        if adx <= 200:
            if self.cd[1] <= 0 and self.cd[2] <= 0:
                if random.random() < 0.5:
                    self._try_attack("hit2", father=60)
                    self.cd[1] = 360
                else:
                    self._try_attack("hit3", father=67)
                    self.cd[2] = 360
            elif self.cd[1] <= 0:
                self._try_attack("hit2", father=60)
                self.cd[1] = 360
            elif self.cd[2] <= 0:
                self._try_attack("hit3", father=67)
                self.cd[2] = 360
            elif random.random() < 0.8:
                self._try_attack("hit1")
            else:
                self._patrol()
            return
        self._chase(target)

    def _think_boss26(self, world) -> None:
        target = self.target
        if target is None:
            self._patrol()
            return
        dx = target.x - self.x
        adx = abs(dx)
        high = self.max_hp > 20000
        if adx <= 100:
            # 近距离：能放技能 3 就放 hit4，否则按概率放 hit1，再否则随机漫步。
            # 随机漫步会自己选方向，这里不要先按目标预置 ``facing``，
            # 否则漫步方向会被覆盖。
            if self.cd[3] <= 0 and self._try_attack("hit4", father=24):
                self.cd[3] = 300 if high else 400
            elif self.count % 36 == 0 and random.random() < self.attback:
                self._try_attack("hit1")
            else:
                self._normal_walk()
            return
        if adx <= 450:
            if self.cd[1] <= 0 and self.cd[2] <= 0:
                if random.random() < 0.5:
                    self._try_attack("hit2", father=90)
                    self.cd[1] = 550 if high else 700
                else:
                    self._try_attack("hit3", father=85)
                    self.cd[2] = 400 if high else 500
            elif self.cd[1] <= 0:
                self._try_attack("hit2", father=90)
                self.cd[1] = 550 if high else 700
            elif self.cd[2] <= 0:
                self._try_attack("hit3", father=85)
                self.cd[2] = 400 if high else 500
            elif self.count % 24 == 0 and random.random() < self.attback:
                self._try_attack("hit1")
            else:
                # 原先这里只做原地停步，现改为向目标贴近。
                self._chase(target)
            return
        self._chase(target)

    def _think_dive(self, world) -> None:
        if self.invisible:
            return
        target = self.target
        if target is None:
            self._patrol()
            return
        dx = target.x - self.x
        adx = abs(dx)
        self.facing = 1 if dx > 0 else -1
        if adx > self.range:
            self._chase(target)
            self._hover(target)
            return
        self.vx = 0
        if self.tick % 24 == 0:
            if random.random() < 0.5:
                self._try_attack("hit1")
            elif self.cd[1] <= 0:
                self._try_attack("hit2")
                self.cd[1] = 120

    # ----------------------------------------------------------- 帧操作
    def _start_dive(self) -> None:
        world = self._world
        if world is None:
            return
        self.invisible = True
        self.dive_timer = 25
        self.dive_target = (world.player.x, world.level.ground_y)
        # 先在英雄脚下放一个持续 25 帧的预警标记；
        # 标记到期后才生成真正的下落攻击弹体。
        spec = {"clip": "bullet_m18", "pre": True, "life": 25.0 / 24.0,
                "pre_life": 0.6, "radius": 30, "damage": "hit2",
                "vx": 0, "vy": 0}
        world.spawn_monster_bullet(self, spec, x=self.dive_target[0],
                                   y=self.dive_target[1] - 6)

    def _show_hit1(self) -> None:
        world = self._world
        if world is None:
            return
        player = world.player
        spec = {"clip": "bullet_m18", "life": 0.5, "radius": 60,
                "damage": "hit1-1", "vx": 0, "vy": 0}
        world.spawn_monster_bullet(self, spec, x=player.x - 100,
                                   y=player.y - 100)
        self._set_idle()

    def _grab_candidates(self) -> list:
        """抓取判定的候选英雄列表（遍历当前场景内的所有英雄）。"""
        world = self._world
        if world is None:
            return []
        players = getattr(world, "players", None)
        if not players:
            players = [getattr(world, "player", None)]
        return [p for p in players if p is not None]

    def _try_grab(self) -> None:
        """抓取判定：锁定第一个满足条件的英雄（只锁一次）。

        目标必须在 hit5 起手时锁定，整段技能内不得在两名英雄之间重选，
        否则被抓的角色会在悟空/唐僧之间横跳。
        """
        if self.grab_target is not None:
            return
        world = self._world
        if world is None:
            return
        if self.frame > 28:                       # 只在起手窗口判定
            return
        for player in self._grab_candidates():
            if player.dead or player.immune:      # 跳过死亡或处于无敌状态的英雄
                continue
            if abs(player.x - self.x) > 200:
                continue
            self.grab_target = player
            player.grabbed = True
            # hit5 是“抓住英雄”：把英雄定住并隐藏，
            # 之后每帧不再把它拖到 Boss 身上（否则玩家贴图会在两个动作间横跳）。
            player.hidden_in_grab = True
            player.vx = player.vy = 0
            player.x = self.x
            player.y = self.y - 10
            self.grab_ticks = 0
            return

    def _grab_tick(self) -> None:
        world = self._world
        if world is None or self.grab_target is None:
            return
        player = self.grab_target
        self.grab_ticks += 1
        player.hp = max(0, player.hp - 50)
        self.hp = min(self.max_hp, self.hp + 500)
        world.add_damage_number(player.x, player.y - player.h - 8, 50, "pnum")
        world.add_damage_number(self.x, self.y - self.h - 8, 500, "bunum")
        world.add_effect("hero_hurt", player.x, player.y - player.h / 2)
        if player.hp <= 0:
            player.kill()

    def _release_grab(self) -> None:
        if self.grab_target is not None:
            self.grab_target.grabbed = False
            self.grab_target.hidden_in_grab = False
            self.grab_target = None

    # ------------------------------------------------------------- 每帧更新
    def update(self, dt: float, player, world) -> None:
        self._world = world
        self.player_ref = player
        if self.removed:
            return
        if self.pending_death and not self.dead:
            self.pending_death = False
            self.die(world)
            return
        self.acc += dt
        guard = 0
        while self.acc >= LOGIC_DT and guard < 12:
            self.acc -= LOGIC_DT
            self._tick(world)
            guard += 1

    def _tick(self, world) -> None:
        if self.removed:
            return
        self.tick += 1
        # 所有怪物共用这个 0..240 的 AI 帧计数器；
        # 远距离的随机漫步会按该计数器分支。
        self.count += 1
        if self.count > 240:
            self.count = 0
        self.hp_slip = max(0.0, self.hp_slip - LOGIC_DT)
        if self.lifetime > 0:
            self.lifetime -= LOGIC_DT
            if self.lifetime <= 0:
                self.die(world)
                self.removed = True
                return
        if self.dead:
            self._advance_clip()
            self.death_timer -= LOGIC_DT
            if self.death_timer <= 0:
                self.removed = True
            return
        if self.pending_death:
            self.die(world)
            return
        if self.egg:
            self._tick_egg(world)
            self._advance_clip()
            # 蛋期同样要走物理步进：蛋按重力 1.5 下落并落地
            # （进入蛋形态时已把 is_fly 置为 False）。
            self._physics(world)
            return
        # 抓取期间不再每帧把英雄拖到 Boss 身上：定身只清速度并隐藏角色，
        # 位置在抓住那一刻就定了；逐帧吸附会让角色贴图在两个动作之间
        # 反复横跳（表现为一条“横条”）。
        self._advance_clip()
        if self.skip_frame:
            self.skip_frame = False
            return
        self._adjust_speed()
        self.invuln_frames = max(0, self.invuln_frames - 1)
        for slot in self.cd:
            self.cd[slot] = max(0, self.cd[slot] - 1)
        if self.back_time > 0:
            self.back_time -= 1
        if self.type == 24:
            self._tick_boss24(world)
        if self.type == 19:
            self._tick_phase(world)
        if self.type == 18 and self.invisible:
            self.dive_timer -= 1
            if self.dive_timer <= 0:
                self.invisible = False
        self._select_idle_variant()
        self.bcount = max(0, self.bcount - 1)
        can_pass = self._check_can_pass(world)
        if self.state in ("idle", "walk"):
            if can_pass and self.bcount <= 0:
                self._think()
        elif self.state == "attack":
            if self.type == 18 and self.action == "hit1":
                self._check_dive_hit1(world)
        self._contact_damage(world)
        self._physics(world)
        if self.type == 24:
            for hand in self.hands:
                hand.step(world)

    def _tick_phase(self, world) -> None:
        if not self.summoned and self._low_hp():
            self.summoned = True
            # 低血量时召唤一只 18 号小怪，生成位置与本 Boss 相同。
            world.spawn_minion(18, self.x, self._root_y(), summoner=self)

    def _tick_egg(self, world) -> None:
        self.egg_timer -= 1
        # 蛋期计时每帧 +1：每 24 帧喷一次火，计满 168 帧时
        # 这一帧既放最后一团火，也立刻孵化复活。
        if self.egg_timer % 24 == 0:
            spec = self.bullet_specs.get("egg")
            if spec:
                world.spawn_monster_bullet(self, spec)
        if self.egg_timer <= 0:
            self.egg = False
            # 复活：血量回满，并复位蛋期受击计数。
            self.egg_hits = 0
            self.hp = self.max_hp
            self.state = "idle"
            self._play("reBurn" if "reBurn" in self.actions else self._idle_variant)
            self._select_idle_variant()

    # ------------------------------------------------------------- 战斗
    def _stick_active(self) -> bool:
        spec = self.action_spec or {}
        for win in spec.get("sticks") or []:
            if int(win.get("from", 0)) <= self.frame <= int(win.get("to", 0)):
                return True
        return False

    def _reach(self) -> float:
        # 飞行类怪物的攻击距离数据里是 450，地面近战为 100-200；
        # 因此把最终触及距离夹在 460 以内，让数值由数据决定。
        return min(max(self.range * 0.9, 46.0), 460.0)

    def _stick_window(self) -> dict | None:
        for win in (self.action_spec or {}).get("sticks") or []:
            if int(win.get("from", 0)) <= self.frame <= int(win.get("to", 0)):
                return win
        return None

    def _root_y(self) -> float:
        """根原点纵坐标：``self.y`` 记录的是脚底线，减去脚底偏移即得根原点。"""
        clip = self._clip(self.action)
        bottom = float(getattr(clip, "colipse_bottom", 0.0) or 0.0)
        if not bottom:
            bottom = float(self.colipse_bottom)
        return self.y - bottom

    def _data_stick_rect(self, win: dict) -> pygame.Rect | None:
        """R4：stick 命中框 = body 里 ``stick`` 子对象当帧的真实矩形。

        数据来自 ``data/monsters.json`` 的 ``actions[action].sticks[*]``：
        ``{from,to,ox,oy,w,h}`` 或 ``{from,to,per_frame:[{ox,oy,w,h}, …]}``，
        坐标是 body 局部坐标（这些 body 在 root 里都放在 (0,0)，故等于 root 坐标）。
        """
        frames = win.get("per_frame")
        if frames:
            idx = self.frame - 1
            rec = frames[idx] if 0 <= idx < len(frames) else None
            if not rec:
                return None
            ox, oy = float(rec[0]), float(rec[1])
            w, h = float(rec[2]), float(rec[3])
        elif "ox" in win and "w" in win:
            ox, oy = float(win["ox"]), float(win["oy"])
            w, h = float(win["w"]), float(win["h"])
        else:
            return None
        root_x, root_y = self.x, self._root_y()
        if win.get("space") == "body":
            # C-22-1：stick 是 body 的子对象，body 在根节点里有自己的放置矩阵
            # （22 号怪物行走时 body 偏移约为 (0.35,-19.75)）。
            root_x += float(win.get("body_tx", 0.0))
            root_y += float(win.get("body_ty", 0.0))
        if self.facing > 0:
            # 素材默认朝向为左；转为朝右（matrix.a==-1）时以 x=0 为轴做镜像。
            x0 = root_x - (ox + w)
        else:
            x0 = root_x + ox
        return pygame.Rect(round(x0), round(root_y + oy),
                           max(1, round(w)), max(1, round(h)))

    def stick_rect(self) -> pygame.Rect | None:
        """近战命中框：``body.stick`` 子对象在当前帧的实际包围盒。

        带 ``ox/oy/w/h`` 或 ``per_frame`` 的数据窗口按数据给出；当前帧没有
        stick 内容时返回 ``None``（该帧不存在 stick ⇒ 不做判定）。只有
        from/to 的窗口继续沿用按 range 估算的做法，保证 CSV 标记"无问题"的
        怪物行为不变；一旦该动作有几何数据，就完全不再用 range 近似。
        """
        wins = (self.action_spec or {}).get("sticks") or []
        win = self._stick_window()
        if win is not None:
            rect = self._data_stick_rect(win)
            if rect is not None:
                return rect
            if _stick_has_geometry(win):
                return None
        if any(_stick_has_geometry(w) for w in wins):
            return None
        return self._legacy_stick_rect()

    def _legacy_stick_rect(self) -> pygame.Rect:
        reach = self._reach()
        if self.is_fly:
            # 飞行怪物悬停在英雄上方，再俯冲下来攻击。
            # 俯冲动画本身已包含爪击贴图，因此这里把判定框
            # 向下延伸到目标脚底。
            bottom = self.y + self.h * 0.5
            if self.target is not None and self.target.y > bottom:
                bottom = float(self.target.y)
            top = min(self.y - self.h * 0.5, bottom - 60.0)
            height = bottom - top
        else:
            height = max(40.0, self.h * 0.9)
            bottom = self.y
            top = bottom - height
        if self.facing > 0:
            return pygame.Rect(round(self.x - 6), round(top),
                               round(reach), round(height))
        return pygame.Rect(round(self.x + 6 - reach), round(top),
                           round(reach), round(height))

    def _contact_damage(self, world) -> None:
        if self.state not in ("attack", "walk") or not self._stick_active():
            return
        if self.attack_id in self.contact_hits:
            return
        spec = self.attacks.get(self.action)
        if not spec:
            return
        player = world.player
        if player.dead or player.immune or player.grabbed:
            return
        rect = self.stick_rect()
        if rect is None or not rect.colliderect(player.body):
            return
        dmg = player.take_damage(float(spec.get("power", 0)), self.x,
                                 spec.get("kind", "physics"),
                                 attack_id=self.attack_id,
                                 kb=tuple(spec.get("kb") or (2, -5)),
                                 src_ns=self.hit_ns)
        if dmg:
            self.contact_hits.add(self.attack_id)
            world.add_damage_number(player.x, player.y - player.h - 8, dmg, "pnum")
            world.add_effect("hero_hurt", player.x, player.y - player.h / 2)
            world.assets.play("BeattackByRole1", 0.35)
            if spec.get("effect"):
                player.add_effect(spec["effect"])

    def _check_dive_hit1(self, world) -> None:
        if not self._stick_active():
            return
        player = world.player
        if player.dead or player.immune:
            return
        if abs(player.x - self.x) <= 120 and abs(player.y - self.y) <= 150:
            self._show_hit1()

    def take_damage(self, damage: float, kind: str = "physics", attack_id: int = 0,
                    interval: float = 0.1, hit_max: int = 1,
                    kbx: float = 0, kby: float = 0, stage: int = 0,
                    source_facing: int | None = None,
                    source_x: float | None = None,
                    src_ns: int = 0,
                    register: bool = True) -> int | None:
        """怪物受击处理。

        本实现不提供"受击后 N 帧免疫"：怪物**没有连击保护**（按需求约定）。
        唯一能挡住伤害的是数据与状态条件：蛋阶段、Boss 技能的无敌帧
        （``invuln_frames``）、22 号怪物的冲锋、24 号怪物的心脏。

        命中身份 = ``(src_ns, attack_id, stage)``，等价于"技能名 + 攻击序号"；
        去重表只记录**真的结算了**的攻击（``attack_id==0`` 也照常登记），
        同一次攻击不会重复扣血。

        ``register=False`` 表示**强制溅射**：不查重、不登记到受击去重表
        （只有主目标会压栈记录攻击序号），
        照常结算伤害并走蛋/无敌等数据门。

        ``interval`` / ``hit_max`` 仅为兼容旧签名而保留：近战结算不使用
        ``hit_max``（该字段只用于子弹的逐帧判定表）。
        """
        if self.dead or self.removed:
            return None
        if self.invuln_frames > 0:
            return None
        if self.type == 22 and self.charge_invuln:
            return None
        if self.type == 24 and self.heart_alpha < 0.999 and damage < self.max_hp:
            return None
        record = register and bool(src_ns or attack_id)
        key: HitKey = (int(src_ns), int(attack_id), int(stage))
        if record and key in self.hit_ids:       # 同一命中身份只结算一次
            return None
        if self.egg:
            # 蛋阶段的受击分支：**先**查命中去重表，**后**扣蛋的剩余受击次数
            # 再把该次攻击登记进表；同一次攻击只扣 1 点，
            # 多帧连击不会瞬间打碎。
            if record:
                self.hit_ids.add(key)
            self.egg_hits -= 1
            if self.egg_hits <= 0:
                self.egg = False
                self.die(self._world)
            return None
        if self.type == 10 and source_facing is not None and source_facing == self.facing:
            dmg = 1
        elif kind == "physics":
            dmg = physical_damage(float(damage), self.defense)
        else:
            dmg = max(1, int(damage))
        self.hp -= dmg
        self.hp_slip = 2.0
        if record:
            # 命中去重表在怪物存活期内不清空、也没有容量上限（B5-③）。
            self.hit_ids.add(key)
        self.was_hit = True
        if self.target is None and self._world is not None:
            self.target = self._world.player
        if self.grab_target is not None:
            self._release_grab()
        if self.hp <= 0:
            self.hp = 0
            self._on_lethal()
        else:
            self._enter_hurt(kbx, kby)
        return dmg

    def _enter_hurt(self, kbx: float = 0, kby: float = 0) -> None:
        if "hurt" not in self.actions:
            # 22/24 号怪物没有受击动作，因此不能把状态机卡在受击上
            # （否则 22 号怪物再也不会进入冲锋）。
            return
        self.state = "hurt"
        self.hurt_frames = int((self.actions.get("hurt") or {}).get("frames", 8))
        if kbx or kby:
            # 击退速度在数据里按"像素/帧"给出（如 6 号受击 35、9 号受击 20），
            # 而本实现的速度单位是"像素/秒"，所以要乘 24 换算。
            # 不能按数值大小猜测单位："大就是像素/秒"是错的，
            # 包括 35/40 在内，全部击退值都是每帧速度。
            self.vx = kbx * 24.0
            self.vy = kby * 24.0
            if kbx and self.behavior.get("type") != "static":
                # 击退也会同时翻转朝向标记。没有 AI 的怪物（21 号的石像）
                # 从不主动转向，其素材也就始终保持一个朝向；
                # 若每次受击都强制翻转，石像会来回抖动（v2 #6），
                # 因此这里只对会行走/会转向的怪物翻转朝向。
                self.facing = 1 if kbx > 0 else -1
        self._play("hurt" if "hurt" in self.actions else self._idle_variant)
        self.skip_frame = True

    def _on_lethal(self) -> None:
        # 每次判定为致命伤都会先转入蛋形态，复活后可以再次变蛋，
        # 因此这里没有"只变一次"的开关（B9-F5）。
        # 重复的致命伤由 ``dead`` 提前返回、攻击序号去重、
        # 以及蛋分支（egg=True 时不再回到这里）挡住。
        if "phoenix_egg" in self.specials:
            self.egg = True
            self.egg_timer = 168                 # 蛋形态持续帧数
            # 蛋形态的受击次数上限：单人 5 次、双人 10 次；
            # 这里以双人/竞技场模式作为人数判据。
            self.egg_hits = 10 if getattr(self._world, "mode3", False) else 5
            self.hp = 0
            self.state = "egg"
            self.vx = self.vy = 0
            # T15 C-8：转入蛋形态时关闭飞行、改为受重力下落，
            # 并切换为静止状态 ⇒ 蛋会按重力落到地面。
            self.is_fly = False
            self.on_ground = False
            self._play("turnToEgg" if "turnToEgg" in self.actions else self._idle_variant)
            return
        if self._world is not None:
            self.die(self._world)
        else:
            self.hp = 0
            self.pending_death = True

    def die(self, world=None) -> None:
        if self.dead:
            return
        self.dead = True
        self.state = "dead"
        self.hp = 0
        self.vx = self.vy = 0
        # 尸体必须存活到死亡动画的最后一帧，否则尾部的 ``drop`` / ``destroy`` /
        # ``boss_dead`` 指令永远不会触发：18 号怪物有 40 帧死亡动画（1.67 s），
        # 15/20 号则有 30 帧（1.25 s）。
        self.death_duration = self._dead_duration()
        self.death_timer = self.death_duration
        self._release_grab()
        self._play("dead" if "dead" in self.actions else self._idle_variant)
        world = world or self._world
        if world is not None and not self.death_notified:
            self.death_notified = True
            world.on_monster_death(self)

    def despawn(self) -> None:
        """1 秒 alpha 淡出后从场景移除。

        与 :meth:`die` 的区别：**不**走 on_monster_death（不计经验、不掉落、
        不播死亡动画）。19 号怪物用它回收自己召唤出来的鲨鱼，
        回收时只做淡出，不触发死亡回调。
        """
        if self.removed or self.dead:
            return
        self.dead = True
        self.death_notified = True
        self.hp = 0
        self.state = "dead"
        self.vx = self.vy = 0
        self.death_duration = 1.0
        self.death_timer = 1.0

    def _dead_duration(self) -> float:
        if self.type == 24:
            # 24 号怪物的死亡演出：整体透明度在 2 秒内渐隐到 0，随后进入结算。
            return 2.0
        spec = self.actions.get("dead") if isinstance(self.actions, dict) else None
        if not spec:
            return 1.2
        frames = max(1, int(spec.get("frames", 1) or 1))
        return max(LOGIC_DT, frames * LOGIC_DT)

    # -------------------------------------------------------------- 物理
    def _adjust_speed(self) -> None:
        """受击后的水平速度修正：水平击退按每帧 20% 衰减。

        只处理水平速度，并把衰减后的速度夹到怪物的行走速度；
        垂直速度交给重力处理。22 号的 hit1 与 23 号的 hit2 会覆盖
        移动锁，因此这两种动作保留水平速度。
        """
        if self.type == 22 and self.action == "hit1":
            return
        if self.type == 23 and self.action == "hit2":
            return
        walk = max(1.0, float(self.speed))
        if abs(self.vx) > walk:
            self.vx *= 0.8
            if abs(self.vx) < walk:
                self.vx = walk if self.vx > 0 else -walk

    def _physics(self, world) -> None:
        if self.grabbed:
            return
        if self.behavior.get("type") == "static":
            # 21 号怪物没有移动逻辑：石像零重力、零位移；
            # 27 号属于同类。刷新时按 root 坐标直接落位（见 World.spawn_monster）。
            return
        if self.behavior.get("type") == "boss24":
            # 24 号怪物的移动是空实现：不受重力，固定停在 y=300。
            return
        if self.is_fly and not (self.behavior.get("fly_attack_gravity")
                                and self.state == "attack"):
            # 飞行状态下重力系数为 0（8/15 号怪物始终保持飞行）；
            # 9 号的 hit2 是"贴地冲刺"（只有 hit2 允许边攻击边移动），
            # 空中 hit2 也要落回地面 ⇒ 只有不死鸟的攻击动作走重力分支。
            self.x += self.vx * LOGIC_DT
            self.y += self.vy * LOGIC_DT
            self.on_ground = False
            self.x = max(world.camera_x + 20, min(world.camera_x + 920, self.x))
            self.y = max(80.0, min(world.level.ground_y - 20, self.y))
            return
        apply_physics(self, LOGIC_DT, world.level.walls, world.level.slopes)
        # D-13：水平坐标恒被夹在 [100, 场景宽度-150]；
        # "跑到屏幕外"是相机效果，不是位移越界。
        # 22 号的可达性由 _stop_charge 的屏幕坐标阈值 + 贴墙兜底保证。
        self.x = max(100.0, min(world.level.width - 150.0, self.x))

    @property
    def body(self) -> pygame.Rect:
        return body_rect(self.x, self.y, self.w, self.h)

    @property
    def hit_rect(self) -> pygame.Rect:
        if self.type == 24:
            return pygame.Rect(round(self.x - 90), round(self.y - 300), 180, 260)
        hb = self.hitbox
        cx = self.x + float(hb.get("ox", 0))
        cy = self.y + float(hb.get("oy", 0))
        w = max(12.0, float(hb.get("w", self.w)))
        h = max(12.0, float(hb.get("h", self.h)))
        return pygame.Rect(round(cx - w / 2), round(cy - h / 2), round(w), round(h))

    # ------------------------------------------------------------- 24 号首领
    def _tick_boss24(self, world) -> None:
        if self.heart_phase == "hide":
            self.heart_alpha = 0.0
            self.heart_timer -= 1
            if self.heart_timer <= 0:
                self.heart_phase = "in"
                self.heart_timer = 48
        elif self.heart_phase == "in":
            self.heart_alpha = 1.0 - max(0, self.heart_timer) / 48.0
            self.heart_timer -= 1
            if self.heart_timer <= 0:
                self.heart_phase = "show"
                self.heart_alpha = 1.0
                self.heart_timer = random.randint(48, 120)
        elif self.heart_phase == "show":
            self.heart_alpha = 1.0
            self.heart_timer -= 1
            if self.heart_timer <= 0:
                self.heart_phase = "out"
                self.heart_timer = 48
        else:
            self.heart_alpha = max(0.0, self.heart_timer / 48.0)
            self.heart_timer -= 1
            if self.heart_timer <= 0:
                self.heart_phase = "hide"
                self.heart_alpha = 0.0
                self.heart_timer = random.randint(120, 216)
        self.fire_timer -= 1
        if self.fire_timer <= 0:
            self.fire_timer = 24 * random.randint(2, 6)
            count = self.fire_count
            self.fire_count = 2 if count >= 6 else count + 2
            spec = {"clip": "boss24_fire", "life": 1.5, "radius": 60,
                    "damage": "hit2", "vx": 0, "vy": 0, "hit_max": 1,
                    "arm_delay": 1.0, "shared_attack_id": True}
            for _ in range(count):
                # 火焰生成点：x 在 [900, 1700] 内随机（绝对坐标），y 取 520；
                # 换算到本实现的地面高度后等效于 ground_y + 13.4。
                fx = random.uniform(900, 1700)
                fx = max(world.camera_x + 50, min(world.camera_x + 890, fx))
                fire_y = float(world.level.ground_y) + 13.4
                world.spawn_monster_bullet(self, spec, x=fx, y=fire_y)

    # -------------------------------------------------------------- 绘制
    def _frame_variant_hero(self) -> str:
        """被抓英雄的类型，用于 hit5 按角色选择画稿（v2 #11）。

        该动作的画稿在运行时按被抓角色的类型固定选择，
        双人模式下以被抓的那个英雄为准，否则退回主角。
        """
        target = getattr(self, "grab_target", None)
        hero = getattr(target, "hero", None) if target is not None else None
        if hero:
            return str(hero)
        world = getattr(self, "_world", None)
        player = getattr(world, "player", None) if world is not None else None
        return str(getattr(player, "hero", "wukong") or "wukong")

    def _display_frame_index(self, clip) -> int:
        """逻辑帧号 → 导出帧下标（frame_variants 存在时按角色重映射）。"""
        count = clip.frame_count if hasattr(clip, "frame_count") else len(clip.frames)
        idx = min(max(self.frame - 1, 0), count - 1)
        variants = (self.action_spec or {}).get("frame_variants")
        if variants:
            table = variants.get(self._frame_variant_hero()) or variants.get("wukong")
            if table:
                logical = min(max(self.frame - 1, 0), len(table) - 1)
                idx = min(max(int(table[logical]) - 1, 0), count - 1)
        return idx

    def draw(self, surface: pygame.Surface, camera_x: float) -> None:
        if self.removed:
            return
        sx = self.x - camera_x
        clip = self._clip(self.action)
        if clip is None:
            return
        # 怪物贴图的锚点指向根原点，而不是裁切后图片的底边。
        # 根原点 = 脚底线 - colipse_bottom；这里不要再叠加
        # ground_art_delta（原因见 Player.draw_offset）。
        colipse_bottom = float(getattr(clip, "colipse_bottom", 0.0)
                               or getattr(self, "colipse_bottom", 0.0))
        sy = self.y - colipse_bottom
        rig = getattr(self.assets, "skeletal_monster", None)
        # type 24 走下方的心脏分层绘制路径，必须使用 PNG 帧；骨骼 rig
        # 不处理该分支，若被配到 24 号会因 img 未赋值而崩溃，这里显式排除。
        skeletal = (rig is not None and rig.will_draw(self)
                    and self.type != 24)
        if not skeletal:
            idx = self._display_frame_index(clip)
            img = clip.frames[idx]
            ax = clip.anchor_x
            if self.facing > 0:
                img = pygame.transform.flip(img, True, False)
                ax = clip.width - ax
        alpha = 255
        if self.dead:
            alpha = max(0, int(255 * (self.death_timer
                                      / max(LOGIC_DT, self.death_duration))))
        if self.invisible:
            alpha = 0
        if self.type == 24:
            # v2 #12 / v1 C-24-3 方案 2，H1（零导出风险）：
            # - 存活时：身体图只画心脏上沿以上（rows 0..split，即 heart_top_ratio），
            #   不画烘焙进身体的半边心脏；再单独画 23 帧的心脏特效。
            # - 死亡时：整体透明度渐隐到 0；死亡动作的图已含眼睛和心脏，
            #   直接整帧绘制，**不**再叠画独立心脏（避免双绘/空图），资源与
            #   manifest 条目保持不动（md5 守卫见 tests）。
            px, py = round(sx - ax), round(sy - clip.anchor_y)
            if self.dead:
                if alpha < 255:
                    img = img.copy()
                    img.set_alpha(alpha)
                surface.blit(img, (px, py))
            else:
                # 绘制层次：心脏(1) → 身体眼睛(4/6)
                self._draw_boss24_heart(surface, sx, sy, alpha)
                ratio = float(self.data.get("heart_split_ratio", 0.559) or 0.559)
                split = max(1, min(img.get_height(),
                                   int(round(img.get_height() * ratio))))
                top = img.subsurface((0, 0, img.get_width(), split))
                if alpha < 255:
                    top = top.copy()
                    top.set_alpha(alpha)
                surface.blit(top, (px, py))
            self._draw_boss24(surface, sx, sy, alpha)
        else:
            if skeletal:
                rig.draw(self, surface, sx, sy, alpha)
            else:
                if alpha < 255:
                    img = img.copy()
                    img.set_alpha(alpha)
                surface.blit(img, (round(sx - ax), round(sy - clip.anchor_y)))
        if self.egg:
            self._draw_egg(surface, sx, sy)
        # T15 C-5：血条是挂在 **根节点上的固定子对象**（x=-23, y=-66），
        # 与当前动作的 clip.anchor 无关。
        self._draw_hp_slip(surface, sx, sy)

    def _draw_hp_slip(self, surface: pygame.Surface, sx: float,
                      root_y: float) -> None:
        """受击后显示 2 秒的 50x5 红色血条。

        ``root_y`` 是角色根节点（不是当前动作图的 top）——血条挂在根节点上，
        固定偏移 (-23, -66)，所以换动作不会让血条飞出去（T15 C-5）。
        """
        if (self.dead or self.is_boss or self.invisible
                or self.hp_slip <= 0 or self.hp <= 0):
            return
        ratio = max(0.0, min(1.0, self.hp / max(1, self.max_hp)))
        bar = pygame.Surface((50, 5), pygame.SRCALPHA)
        pygame.draw.rect(bar, (0, 0, 0), (0, 0, 50, 5), 1)
        width = int(48 * ratio)
        if width > 0:
            fx = 1 if self.facing > 0 else 49 - width
            pygame.draw.rect(bar, (255, 0, 0), (fx, 1, width, 3))
        bar.set_alpha(int(255 * min(1.0, self.hp_slip / 2.0)))
        surface.blit(bar, (round(sx - 23), round(root_y - 66)))

    def _draw_boss24_heart(self, surface: pygame.Surface, sx: float, sy: float,
                           alpha: int) -> None:
        """24 号怪物独立的心脏图层（v2 #12 H1）。

        位置 = root + (17.5,116.1)，锚点 (48.1,53.0)，alpha = heart_alpha；
        帧号由 ``self.tick % 23`` 驱动（该图层自己循环播放，不能被
        ``Animation(loop=False)`` 停在末帧）。
        """
        clip = getattr(self, "_heart_clip", None)
        if clip is None or not clip.frames or self.heart_alpha <= 0.01:
            return
        off = self.data.get("heart_offset") or [17.5, 116.1]
        img = clip.frames[self.tick % len(clip.frames)]
        a = int(max(0, min(255, alpha * float(self.heart_alpha))))
        if a < 255:
            img = img.copy()
            img.set_alpha(a)
        surface.blit(img, (round(sx + float(off[0]) - clip.anchor_x),
                           round(sy + float(off[1]) - clip.anchor_y)))

    def _draw_boss24(self, surface: pygame.Surface, sx: float, sy: float,
                     alpha: int) -> None:
        hands = self.assets.fx("boss24_hands")
        if hands is not None:
            base = hands.frames[0]
            for hand in self.hands:
                # 初始化时 h2.transform.matrix.a = -1 ⇒ offset>0 的那只手做镜像
                img = base if hand.side < 0 else pygame.transform.flip(base, True, False)
                if alpha < 255:
                    img = img.copy()
                    img.set_alpha(alpha)
                hx = sx + hand.offset
                # 挂点 y = 18（手部容器在根坐标下的位置）；手的原点在手心
                hy = sy + 18 + hand.y
                surface.blit(img, img.get_rect(center=(round(hx), round(hy))))

    def _draw_egg(self, surface: pygame.Surface, sx: float, sy: float) -> None:
        pulse = 0.5 + 0.5 * math.sin(self.tick / 3.0)
        radius = 34
        ring = pygame.Surface((radius * 2 + 8, radius * 2 + 8), pygame.SRCALPHA)
        pygame.draw.circle(ring, (255, 200, 80, int(60 + 100 * pulse)),
                           (radius + 4, radius + 4), radius, 3)
        surface.blit(ring, (round(sx - radius - 4), round(sy - 90 - radius)))
