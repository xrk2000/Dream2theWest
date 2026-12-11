"""Exercise the monster/6 hit2 skeletal switch from each frozen probe package.

Baseline package keeps the old hit2 PNGs; pilot package excludes them and draws
the boss action through the vendored rig. Both spawn the boss directly so the
measured scene actually contains the migrated action.
"""

import ctypes as ct
import json
import math
import os
from pathlib import Path
import sys
from time import perf_counter_ns

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

from game.app import GameApp
from game.save import default_player


class MemoryCounters(ct.Structure):
    _fields_ = [("size", ct.c_uint32), ("faults", ct.c_uint32)] + [
        (name, ct.c_size_t) for name in (
            "peak_working_set", "working_set", "peak_paged", "paged",
            "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile")
    ]


def peak_memory():
    counters = MemoryCounters()
    counters.size = ct.sizeof(counters)
    query = ct.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    query.argtypes = [ct.c_void_p, ct.POINTER(MemoryCounters), ct.c_uint32]
    query.restype = ct.c_int
    if not query(ct.c_void_p(-1), ct.byref(counters), counters.size):
        raise ct.WinError(ct.get_last_error())
    return counters.peak_working_set


def main():
    root = Path(sys._MEIPASS)
    config = root / "pilot" / "monster-pilot.json"
    pilot = config if config.is_file() else None
    # 场景怪物经环境变量传入（两变体一致）；pilot 配置只决定 rig 是否启用。
    enemy_type = int(os.environ.get("PROBE_MONSTER", "6"))
    action = os.environ.get("PROBE_ACTION", "hit2")
    clip_name = f"monster/{enemy_type}/{action}"
    app = GameApp(headless=True, audio=False, level_id="1-1",
                  skeletal_monster_path=pilot)
    samples = []
    active_frames = 0
    for run in range(12):
        app.start_battle(saved_player=default_player())
        world = getattr(app.battle, "world", app.battle)
        player = app.battle.player
        # 近距 tier：AI 自身会用 hit2 技能，不会用 follow 抢走动作。
        m = world.spawn_minion(enemy_type, player.x + 120, None)
        assert m is not None and m.type == enemy_type
        # 冻结 AI：两变体场景对称，只测绘制成本。
        m._think = lambda: None
        m._play(action)
        clip = app.assets.clips[clip_name]
        assert bool(clip.frames) != bool(pilot)
        keys = dict.fromkeys(range(512), False)
        for _ in range(24):
            start = perf_counter_ns()
            app.update(1 / 60, keys, [])
            app.draw()
            pygame.display.flip()
            if run >= 2:
                samples.append((perf_counter_ns() - start) / 1e6)
            if m.action == action:
                active_frames += 1
    ordered = sorted(samples)
    print(json.dumps({"variant": "pilot" if pilot else "baseline",
                      "monster": enemy_type,
                      "frames": len(samples),
                      "active_frames": active_frames,
                      "p95_frame_ms": ordered[math.ceil(0.95 * len(ordered)) - 1],
                      "peak_working_set_bytes": peak_memory()}))


if __name__ == "__main__":
    main()