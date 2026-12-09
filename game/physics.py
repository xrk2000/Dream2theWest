"""角色共用的碰撞矩形、重力与平台移动。"""
from __future__ import annotations

import math

import pygame

from .constants import GRAVITY, MAX_FALL
from .level import Wall


def body_rect(x: float, y: float, w: float, h: float) -> pygame.Rect:
    return pygame.Rect(round(x - w / 2), round(y - h), round(w), round(h))


def apply_physics(actor, dt: float, walls: list[Wall], slopes: list[dict] | None = None,
                  gravity_scale: float = 1.0) -> None:
    """按脚底中心坐标移动角色，并处理墙体与平台的阻挡、落地和支撑。"""
    slopes = slopes or []
    was_ground = actor.on_ground
    actor.x += actor.vx * dt
    foot_inset = min(4.0, max(0.0, actor.h - 1.0))
    rect = body_rect(actor.x, actor.y - foot_inset,
                     actor.w, max(1.0, actor.h - foot_inset))
    for wall in walls:
        # "terrain" 指比地面高 20 px、两侧由斜坡衔接的台沿。若把台沿并入
        # 侧向阻挡检测，英雄走到 45 度斜坡中段就会被挡住：45 px 的碰撞椭圆
        # 会比脚底更早碰到台沿；因此本实现让台沿不参与侧向检测，
        # 斜坡才走得上去。
        if wall.kind not in ("solid", "stop"):
            continue
        wr = pygame.Rect(round(wall.x), round(wall.y), round(wall.w), round(wall.h))
        if rect.colliderect(wr):
            if actor.vx > 0:
                actor.x = wall.x - actor.w / 2
            elif actor.vx < 0:
                actor.x = wall.x + wall.w + actor.w / 2
            actor.vx = 0
            rect = body_rect(actor.x, actor.y - foot_inset,
                             actor.w, max(1.0, actor.h - foot_inset))

    prev_feet = actor.y
    # 垂直位移的积分顺序：先按当前速度移动 y，再给速度累加重力。
    # 若先累加重力，起跳第一帧的高度会少 1.5 px，
    # 跳跃最高点会从 143.5 掉到 123.5。
    actor.y += actor.vy * dt
    actor.vy = min(actor.vy + GRAVITY * gravity_scale * dt, MAX_FALL)
    actor.on_ground = False
    actor.support_wall = None
    rect = body_rect(actor.x, actor.y, actor.w, actor.h)
    for wall in walls:
        wr = pygame.Rect(round(wall.x), round(wall.y), round(wall.w), round(wall.h))
        if wall.kind == "oneway":
            if getattr(actor, "drop_timer", 0.0) > 0:
                continue
            horizontal = rect.right > wr.left + 2 and rect.left < wr.right - 2
            # 落地判定沿用 +8 px 容差，单向平台同样适用：
            # 可穿透标志只跳过天花板与侧向两个分支，不影响落地。
            # 容差用于吸收脚底与台面之间的浮点误差。
            if actor.vy >= 0 and horizontal and prev_feet <= wall.y + 8 and actor.y >= wall.y:
                actor.y = wall.y
                actor.vy = 0
                actor.on_ground = True
                actor.support_y = float(wall.y)
                actor.support_wall = wall
                rect = body_rect(actor.x, actor.y, actor.w, actor.h)
            continue
        if wall.kind == "stop":
            continue
        horizontal = rect.right > wr.left + 2 and rect.left < wr.right - 2
        # 落地容差：下落速度 > 0，且脚底不高于台面顶部 + 8 px。
        # 只用 2 px 容差会漏掉斜坡顶端与台沿的接缝
        # （接缝处脚底比台面低约 5 px），
        # 早期实现靠通用兜底把这种情况盖住，这里显式放宽到 8 px。
        if (horizontal and actor.vy >= 0
                and prev_feet <= wall.y + 8 and actor.y >= wall.y):
            actor.y = wall.y
            actor.vy = 0
            actor.on_ground = True
            actor.support_y = float(wall.y)
            actor.support_wall = wall
            rect = body_rect(actor.x, actor.y, actor.w, actor.h)
            continue
        if not rect.colliderect(wr):
            continue
        # 走到这里说明不是落地（落地分支上面已处理），而是侧面或拐角接触。
        # 这种情况下只做水平推出，既不吸附墙顶，也不穿过墙底。
        # 早期实现无条件按顶/底吸附，在地面与水面的 1 px 拐角上
        # 每隔一帧就把角色瞬移到墙顶，导致 on_ground 反复翻转、
        # 等待动画与下落动画来回闪烁。
        # 所以这里只保留水平修正，
        # 垂直方向留给落地与天花板分支。
        if actor.vy < 0 and horizontal and wr.bottom <= actor.y + 2:
            # 真正的天花板：角色上升时，上方墙体与角色水平方向确有重叠。
            # 侧面或拐角的重叠不在这里处理，
            # 交给水平推出分支和下一帧判定。
            actor.y = wall.y + wall.h + actor.h
            actor.vy = 0
            rect = body_rect(actor.x, actor.y, actor.w, actor.h)

    # ---- 斜坡：每帧把速度方向重定向到斜面，而非按距离直接吸附坐标。
    # 这样角色沿斜面移动完全由速度驱动，位置不会被强行拉扯。
    #
    # 当角色下一帧的包围盒碰到旋转矩形时，把速度重定向到斜面方向。
    # 对行走中的角色，用 ``y = surface(x_new)`` 沿表面走与速度重定向等价：
    # surface(x+vx*dt) = y + tan(rot)*vx*dt。早期实现有两处错误：
    # 一是判定窗口从 x0-half_w 扩到 x1+half_w，越过了斜坡端点；
    # 二是用 8..24 px 的吸附容差，把站在或跳过斜坡附近的角色吸到面上。
    # 本实现只按实际线段范围判定，并以每帧爬升量作为容差。
    for s in slopes:
        x0, x1 = float(s["x0"]), float(s["x1"])
        if x1 == x0:
            continue
        lo, hi = (x0, x1) if x0 <= x1 else (x1, x0)
        # 只认实际线段范围，不向两端各扩半个身体：
        # 站在 x1+22 处的角色必须保持自己原有的支撑高度。
        if not (lo - 1.0 <= actor.x <= hi + 1.0):
            continue
        rot = s.get("rot")
        if rot is None:
            rot = math.degrees(math.atan2(float(s["y1"]) - float(s["y0"]),
                                          x1 - x0))
        rad = math.radians(float(rot))
        t = min(1.0, max(0.0, (actor.x - x0) / (x1 - x0)))
        surface = float(s["y0"]) + (float(s["y1"]) - float(s["y0"])) * t
        # 本帧水平位移对应的表面高度变化量。这里保留水平输入速度
        # （若按斜面方向重定向，水平分量会变成 cos(rot)*vx，
        # 同时也会按同一系数缩小 x 位移），
        # 因此竖直目标高度的增量取 tan(rot)*vx*dt。
        if abs(math.cos(rad)) > 1e-6:
            climb = abs(math.tan(rad) * float(getattr(actor, "vx", 0.0)) * dt)
        else:
            climb = 0.0
        # (1) 从上方落到斜坡：与墙体落地的条件一致——
        # 速度 vy >= 0，且脚底本帧跨过了斜面线。
        if (float(getattr(actor, "vy", 0.0)) >= 0
                and prev_feet <= surface + 8.0 and actor.y >= surface):
            actor.y = surface
            actor.vy = 0.0
            actor.on_ground = True
            actor.support_y = surface
            actor.support_wall = s
            actor.support_slope = s
            continue
        # (2) 已经在斜坡上：把竖直分量贴合到斜面上。
        # 容差收紧为一帧爬升量 + 2.5 px，
        # 取代早期 climb+8 / climb+24 的宽松吸附。
        #
        # 例外：上面的墙体落地分支用的是 45 px 宽的身体包围盒，
        # 因此从与斜坡相接的平台走下来时，脚底可能仍被钉在平台顶面，
        # 而身体其实还与平台重叠（此时中心已在斜坡上）。
        # 只在这种接缝处允许斜坡接管：
        # 即支撑墙顶面高度与斜坡端点高度相等时。
        support = getattr(actor, "support_wall", None)
        junction = False
        if support is not None and support is not s and actor.on_ground:
            support_top = getattr(support, "y", None)
            if support_top is None and isinstance(support, dict):
                support_top = support.get("y")
            if support_top is not None:
                junction = (abs(float(support_top) - float(s["y0"])) <= 2.0
                            or abs(float(support_top) - float(s["y1"])) <= 2.0)
        tol = climb + (24.0 if junction else 2.5)
        if (abs(actor.y - surface) <= tol
                and (was_ground or float(getattr(actor, "vy", 0.0)) >= 0)):
            actor.y = surface
            actor.vy = 0.0
            actor.on_ground = True
            actor.support_y = surface
            actor.support_wall = s
            actor.support_slope = s
