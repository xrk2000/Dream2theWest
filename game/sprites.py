"""战斗场景中的飘字、掉落物、关卡提示与地形物件。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import pygame

from .assets import Assets
from .level import SpawnSpec

if TYPE_CHECKING:
    from .player import Player
    from .world import World


# ------------------------------------------------ 关卡出口素材
# 出口动画：关卡停点销毁时会把一段 67 帧动画加到 HUD 的 (860,300) 处，
# 缩放 0.7；该动画素材各元素合并后的包围盒为
# (-106.2,-45.85)-(106.2,45.85) 像素（213x92）。
GOGO_X, GOGO_Y, GOGO_SCALE = 860.0, 300.0, 0.7
GOGO_MIN_X, GOGO_MIN_Y = -106.2, -45.85
GOGO_W, GOGO_H = 213.0, 92.0
GOGO_FRAMES = 67
GOGO_FPS = 24.0


class FloatingText:
    def __init__(self, x: float, y: float, text: str, color=(255, 230, 120), ttl: float = 0.85):
        self.x, self.y = x, y
        self.text = text
        self.color = color
        self.ttl = ttl
        self.max_ttl = ttl

    def update(self, dt: float) -> None:
        self.ttl -= dt
        self.y -= 64 * dt

    @property
    def alive(self) -> bool:
        return self.ttl > 0


@dataclass
class DamageNumber:
    x: float
    y: float
    value: int
    kind: str = "hurtnum"
    ttl: float = 0.9
    vy: float = -150.0

    def update(self, dt: float) -> None:
        self.ttl -= dt
        self.y += self.vy * dt
        self.vy += 240 * dt


@dataclass
class Drop:
    x: float
    y: float
    item: dict
    # 掉落物沿用 4 像素/帧的下坠速度，按 24 fps 折算即 96 像素/秒。
    # 不要给它加向上初速度：向上弹出可能让掉落物从下方
    # 穿过单向平台。
    vy: float = 96.0
    ttl: float = 22.0
    on_ground: bool = False
    medicine: str = ""       # 药品掉落时使用的 MEDICINE 键

    def update(self, dt: float, ground_y: float, surface_fn=None) -> None:
        self.ttl -= dt
        if not self.on_ground:
            prev_y = self.y
            self.vy += 900 * dt
            self.y += self.vy * dt
            surface = surface_fn(self.x, self.y, prev_y) if surface_fn else ground_y
            if surface is not None and self.y >= surface:
                self.y = surface
                self.on_ground = True
                self.vy = 0


class GogoHud:
    """关卡出口计分动画。

    非最后一个停点在运行时 ``idx < 4`` 时会向 HUD 添加这段 67 帧、213x92
    的动画，位置 (860,300)，缩放 0.7；播放到第 67 帧后从容器移除。
    它由固定的 24 Hz 世界时钟驱动，使 24 fps 时间线与设计完全一致
    （T5 §7.2）；动画固定在屏幕上，不随摄像机移动。
    """

    def __init__(self, world: "World | None" = None):
        self.world = world
        self.x = GOGO_X
        self.y = GOGO_Y
        self.scale = GOGO_SCALE
        self.frame = 1
        # 严格整数 24 Hz 时间线：每个逻辑 tick 恰好推进一帧
        # （不用浮点累计时长，避免出现跳过第 8/29 帧、
        # 重复第 6/14/59 帧的问题）。
        self.ticks = 0
        self.alive = True

    def update(self, dt: float) -> None:
        if not self.alive:
            return
        self.ticks += 1
        self.frame = 1 + self.ticks
        if self.frame >= GOGO_FRAMES:
            # 第 67 帧：从父容器移除自身并停止播放。
            self.frame = GOGO_FRAMES
            self.alive = False
            if self.world is not None:
                try:
                    self.world.gogos.remove(self)
                except ValueError:
                    pass

    def draw(self, surface: pygame.Surface, assets: Assets) -> None:
        if not self.alive:
            return
        clip = assets.fx("gogo")
        if clip is None:
            return
        idx = min(len(clip.frames) - 1, max(0, self.frame - 1))
        size = (round(GOGO_W * self.scale), round(GOGO_H * self.scale))
        img = pygame.transform.smoothscale(clip.frames[idx], size)
        surface.blit(img, (round(self.x + GOGO_MIN_X * self.scale),
                           round(self.y + GOGO_MIN_Y * self.scale)))


class Spawner:
    def __init__(self, spec: SpawnSpec):
        self.spec = spec
        self.delay = spec.delay
        self.timer = 0.0
        self.spawned = 0
        self.done = False

    def update(self, dt: float, world: "World") -> None:
        if self.done:
            return
        if self.delay > 0:
            self.delay -= dt
            return
        if self.spawned >= self.spec.total:
            self.done = True
            return
        if world.alive_count() >= getattr(world, "max_monsters", 6):
            return
        if self.timer <= 0:
            world.spawn_monster(self.spec)
            self.spawned += 1
            self.timer = max(0.05, self.spec.interval)
        else:
            self.timer -= dt
        if self.spawned >= self.spec.total:
            self.done = True


class Thorn:
    """第 2 大关的尖刺陷阱。

    静止尖刺（2-1，``is_up=False``）每 5 帧检测一次，且从不移动。
    下落尖刺（2-2/2-3，``is_up=True``）每帧检测，然后按三阶段时间线运行
    （v2 #5）：

    * 待机：第 1 帧（从 0 起算的 0），不移动；
    * 抖动：从第 2 帧播放到第 19 帧（从 0 起算的 1..18），按 24 fps 计
      18 帧共 0.75 秒，y 坐标不变；
    * 下落：停在第 20 帧（从 0 起算的 19），同时 ``++gravity; y += gravity``
      （每帧 +1、+2……的积分，等效 576 像素/秒²）。

    y >= 500 时隐藏尖刺；y >= 1000 时复位到初始位置并让攻击序号 +1。
    """

    ACCEL = 24.0 * 24.0
    #: 20 帧时间线中的第 2..19 帧（从 0 起算为 1..18）。
    SHAKE_FRAMES = 18
    FALL_FRAME = 19

    def __init__(self, rec: dict, clip, uid: int):
        self.x = float(rec["x"]) + float(rec["w"]) / 2.0
        self.y = float(rec["y"]) + float(rec["h"]) / 2.0
        self.w = float(rec["w"])
        self.h = float(rec["h"])
        self.is_up = bool(rec.get("is_up", False))
        # T15 A-3/A-6：地面尖刺在数据里是纵向缩放 -1 的镜像实例（is_up=False），
        # 绘制要上下翻转；旧数据没有该字段 → 按 False 处理（向后兼容）。
        self.flip = bool(rec.get("flip", False))
        self.depth = int(rec.get("depth", 0))
        self.clip = clip
        self.frame = 0
        self.anim_t = 0.0
        self.vy = 0.0
        # idle -> shake -> fall（对应动画标签与是否下落的状态机）
        self.state = "idle"
        self.visible = True
        self.check_t = 0.0
        self.arm_t = 0.0
        # 命中身份由实例名和攻击序号组成：uid 充当实例名，
        # attack_id 是攻击序号（静止型每 24 帧 +1，下落型落地回收 +1）。
        self.uid = int(uid)
        self.attack_id = 900000 + uid
        self.base_x, self.base_y = self.x, self.y

    @property
    def falling(self) -> bool:
        """以只读属性兼容旧的“下落中”判断（现在不再是独立标志位）。"""
        return self.state == "fall"

    @property
    def rect(self) -> pygame.Rect:
        return pygame.Rect(round(self.x - self.w / 2), round(self.y - self.h / 2),
                           round(self.w), round(self.h))

    def _overlaps_x(self, p: Player, slack: float = 5.0) -> bool:
        return (self.x - self.w / 2 <= p.x + p.w / 2 - slack
                and self.x + self.w / 2 >= p.x - p.w / 2 + slack)

    def _try_hit(self, world: "World", p: Player) -> None:
        if p.dead or not self.visible:
            return
        if abs(self.y - p.y) >= 90:
            return
        if not self.rect.colliderect(pygame.Rect(round(p.x - p.w / 2),
                                                 round(p.y - p.h),
                                                 round(p.w), round(p.h))):
            return
        dmg = p.take_damage(30, self.x, kind="magic",
                            attack_id=self.attack_id, kb=(10, 10),
                            src_ns=self.uid)
        if dmg:
            world.add_damage_number(p.x, p.y - p.h - 8, dmg, "pnum")
            world.add_effect("hero_hurt", p.x, p.y - p.h / 2)
            world.assets.play("BeattackByRole1", 0.4)

    def update(self, dt: float, world: "World") -> None:
        p = world.player
        if self.is_up:
            if self.state == "idle" and self.visible:
                if abs(self.x - p.x) < 80 and self._overlaps_x(p):
                    # 触发后从第 2 帧开始播放：18 帧抖动启动，
                    # 此时 y 还不移动。
                    self.state = "shake"
                    self.frame = 1
                    self.anim_t = 0.0
            elif self.state == "shake":
                self.anim_t += dt
                elapsed = int(self.anim_t * self.clip.fps + 1e-6)
                if elapsed >= self.SHAKE_FRAMES:
                    # 进入第 20 帧：标记为下落，本体停在第 20 帧，
                    # 由重力逐帧累加 y（+1、+2、+3... 像素）。
                    self.state = "fall"
                    self.frame = self.FALL_FRAME
                    self.vy = 0.0
                else:
                    self.frame = 1 + elapsed
            elif self.state == "fall":
                self.vy += self.ACCEL * dt
                self.y += self.vy * dt
                self.frame = self.FALL_FRAME
                if self.y >= 500:
                    self.visible = False
                if self.y >= 1000:
                    self.x, self.y = self.base_x, self.base_y
                    self.visible = True
                    self.state = "idle"
                    self.vy = 0.0
                    self.frame = 0
                    self.anim_t = 0.0
                    self.attack_id += 1
            if self.visible and abs(self.x - p.x) < 80:
                self._try_hit(world, p)
        else:
            self.check_t += dt
            if self.check_t >= 5.0 / 24.0:
                self.check_t = 0.0
                if abs(self.x - p.x) < 80:
                    self._try_hit(world, p)
            self.arm_t += dt
            if self.arm_t >= 1.0:
                self.arm_t = 0.0
                self.attack_id += 1

    def draw(self, surface: pygame.Surface, camera_x: float) -> None:
        if not self.visible or not self.clip.frames:
            return
        img = self.clip.frames[min(self.frame, len(self.clip.frames) - 1)]
        if self.flip:
            # T15 A-3/A-6：地面尖刺数据使用纵向缩放 -1 的镜像实例，只有垂直镜像。
            img = pygame.transform.flip(img, False, True)
        surface.blit(img, (round(self.x - self.w / 2 - camera_x),
                           round(self.y - self.h / 2)))


class WaterStrip:
    """第 1-2 关水面：上层图层用遮罩形状裁剪下层滚动水纹。

    层级数据：depth 1 的遮罩形状覆盖到裁剪深度 5；depth 2 是同一遮罩形状
    （可见水体）；depth 3 是 325 帧的滚动图，每帧向左移动 3.15 像素。
    因此滚动位图是被遮罩形状的 alpha 通道裁剪的，不会铺满整条 1600 像素。
    """

    def __init__(self, rec: dict, assets: Assets):
        self.x = float(rec["x"])
        self.y = float(rec["y"])
        self.w = float(rec["w"])
        self.h = float(rec["h"])
        self.depth = int(rec.get("depth", 0))
        self.surface = assets.image(rec["surface"])
        self.static = assets.image(rec["static"])
        # 白色 RGB 与原图的 alpha 相乘：把水体图层乘上这份遮罩，
        # 就能保留水体颜色并套用位图遮罩。
        self.mask = self.static.copy()
        self.mask.fill((255, 255, 255, 255), special_flags=pygame.BLEND_RGB_MAX)
        self.t = 0.0

    def update(self, dt: float) -> None:
        self.t += dt

    def draw(self, surface: pygame.Surface, camera_x: float) -> None:
        sx = round(self.x - camera_x)
        sy = round(self.y)
        # 遮罩形状在显示对象内位于原点；它的 PNG 原点取形状包围盒最小值，
        # 即世界坐标的素材框左上角再加 (29.8,0.5)。
        mx, my = sx + 30, sy + 1
        surface.blit(self.static, (mx, my))
        scroll = -((int(self.t * 24.0) % 325) * 3.15)
        layer = pygame.Surface(self.mask.get_size(), pygame.SRCALPHA)
        # 滚动水纹的世界左边缘对应素材框左边界；遮罩左边缘则再向右 29.8 像素。
        layer.blit(self.surface, (round(scroll - 29.8), 0))
        layer.blit(self.mask, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
        surface.blit(layer, (mx, my))
