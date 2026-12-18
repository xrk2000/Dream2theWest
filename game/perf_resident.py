# -*- coding: utf-8 -*-
"""P6.2.1 四态驻留剖析：冷启动 → 单动作循环 → 遍历 17 动作 → 反复换装。

窗口模式进程内执行（与窗口矩阵同渲染条件）。每阶段快照：当前/峰值工作集
+ 英雄双缓存条目与字节 + compose 命中/未命中/淘汰/重建耗时累计。与
--perf-dress 的口径一致（复用其 _mem/_cache_stats）。输入节奏固定
（J 链 ×10 间隔 54 帧、K 跳跃），两包对称可比。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pygame

from game.constants import FPS
from game.perf_dress import _cache_stats, _mem


def _drive(app, frames: int, press_at=None) -> None:
    """按 run() 同构驱动帧循环；press_at = {帧号: [键码]} 注入按键。"""
    press_at = press_at or {}
    step = 1.0 / FPS
    for i in range(frames):
        app.clock.tick(FPS)
        for key in press_at.get(i, ()):
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=key))
        evs = pygame.event.get()
        keys = pygame.key.get_pressed()
        app.update(step, keys, evs)
        app.draw()
        pygame.display.flip()


def run(app, out_path: Path) -> dict:
    from game import backpack as BP

    phases = []
    peak = 0

    def snap(name: str) -> None:
        nonlocal peak
        rig = getattr(app.assets, "skeletal_hero", None)
        ws, pk = _mem()
        peak = max(peak, pk)
        phases.append({"phase": name, "working_set": ws,
                       "peak_working_set": pk, **_cache_stats(rig)})

    snap("cold")                    # 初始化 + 816 组合启动守卫后
    app.start_battle()
    _drive(app, 300)                # 单动作循环：战斗待机 5s
    snap("idle_loop")
    chain = {60 + 54 * k: (pygame.K_j,) for k in range(10)}  # 非循环链
    chain[420] = (pygame.K_k,)      # 跳跃（与 chain 表同型）
    _drive(app, 700, chain)         # 遍历动作：链攻击 + 跳跃 + 待机
    snap("traverse")
    for _ in range(3):              # 反复换装：48 组合 × 3 遍
        for cloth in range(1, 7):
            for weapon in range(1, 9):
                BP.build_preview_surface(app.assets, "wukong", 10, cloth,
                                         weapon)
    snap("redress")

    out = {"phases": phases, "peak_working_set": peak,
           "rig": getattr(app.assets, "skeletal_hero", None) is not None,
           "scene": getattr(app, "state", "")}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(out_path) + ".tmp")
    tmp.write_text(json.dumps(out), encoding="utf8")
    os.replace(tmp, out_path)
    return out
