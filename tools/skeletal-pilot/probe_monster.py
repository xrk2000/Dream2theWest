"""Exercise a monster action's skeletal switch from each frozen probe package.

The monster/action come from the probe package's scene.json (defaults to the
monster/6 hit2 pilot). Baseline package keeps the old action PNGs; pilot
package excludes them and draws the boss action through the vendored rig. Both
spawn the boss directly so the measured scene actually contains the migrated
action.
"""

import ctypes as ct
import json
import math
import os
import random
from pathlib import Path
import sys
from time import perf_counter_ns

window = "--window" in sys.argv
if not window:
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
    scene = json.loads((root / "scene.json").read_text(encoding="utf-8-sig"))
    enemy_type, action = scene["monster"], scene["action"]
    clip_name = f"monster/{enemy_type}/{action}"
    # 循环动作单独度量：记录至少两个周期后主动退出，不依赖动作切换作结束条件。
    spec = json.loads((root / "data" / "monsters.json").read_text(encoding="utf-8-sig"))
    try:
        loop = bool(spec[str(enemy_type)]["actions"][action].get("loop", False))
    except KeyError:
        raise SystemExit(f"unknown monster/action in data/monsters.json: "
                         f"{enemy_type}/{action}")
    app = GameApp(headless=not window, audio=False, level_id="1-1",
                  skeletal_monster_path=pilot)
    samples = []
    active_frames = 0
    seen = set()
    rig = app.assets.skeletal_monster
    draws = 0
    if rig:
        original = rig.draw

        def counted(actor, *args):
            nonlocal draws
            drawn = original(actor, *args)
            if drawn and actor is m and run >= 2:
                draws += 1
            return drawn

        rig.draw = counted
    for run in range(12):
        random.seed(run)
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
        facing = 1 if run % 2 else -1
        if loop:
            # 循环动作：跑满至少两个周期后主动退出。一个周期 = fc 帧
            # @24fps = fc/24 秒，折合 update(1/60) 调用 fc*60/24 次。
            for _ in range(max(2, int(clip.frame_count * 60 / 24) * 2) + 2):
                pygame.event.pump()
                start = perf_counter_ns()
                app.update(1 / 60, keys, [])
                m.facing = facing
                app.draw()
                pygame.display.flip()
                elapsed = (perf_counter_ns() - start) / 1e6
                if run >= 2:
                    samples.append(elapsed)
                    active_frames += 1
                    seen.add((facing, m.frame))
            # 主动退出：切到非循环动作（该步走 PNG 路径，不计入 rig draws）。
            m._play(next((a for a in ("wait", "hurt", "walk") if a != action), action))
            app.draw()
        else:
            for _ in range(clip.frame_count * 4 + 10):
                pygame.event.pump()
                start = perf_counter_ns()
                app.update(1 / 60, keys, [])
                m.facing = facing
                app.draw()
                pygame.display.flip()
                elapsed = (perf_counter_ns() - start) / 1e6
                if m.action != action:
                    m._play(action)
                    app.draw()
                    break
                if run >= 2:
                    samples.append(elapsed)
                    active_frames += 1
                    seen.add((facing, m.frame))
            else:
                raise RuntimeError("Action did not finish")
    # 非循环动作另有 10 次再入绘制（run 2–11 各一次）；循环动作主动退出不经 rig，+0。
    expected_draws = active_frames + (0 if loop else 10)
    if rig and draws != expected_draws:
        raise RuntimeError(f"Unexpected draw count {draws}, active {active_frames}")
    ordered = sorted(samples)
    print(json.dumps({"variant": "pilot" if pilot else "baseline",
                      "monster": enemy_type, "action": action, "window": window,
                      "coverage": sorted(seen), "rig_draws_with_reentry": draws,
                      "frames": len(samples),
                      "active_frames": active_frames,
                      "p95_frame_ms": ordered[math.ceil(0.95 * len(ordered)) - 1],
                      "peak_working_set_bytes": peak_memory()}))


if __name__ == "__main__":
    main()