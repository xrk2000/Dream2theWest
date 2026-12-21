"""程序入口。

普通运行：
    .venv\\Scripts\\python.exe main.py

无窗口冒烟测试与截图：
    .venv\\Scripts\\python.exe main.py --headless --battle --demo --seconds 6 --screenshot shots/battle.png
"""
from __future__ import annotations

import argparse
import os
import random
import sys
from pathlib import Path


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="造梦西游1 PyGame remake")
    p.add_argument("--headless", action="store_true", help="use SDL dummy drivers, no window")
    p.add_argument("--check-equipment", type=Path, help="run isolated backpack regression and write a JSON report")
    p.add_argument("--battle", action="store_true", help="start directly in a battle scene")
    p.add_argument("--level-id", type=str, default="1-1", help="level id, e.g. 1-1 / 1-2 / 4-1")
    p.add_argument("--demo", action="store_true", help="auto-run right/attack for screenshots")
    p.add_argument("--seconds", type=float, default=3.0, help="headless run length")
    p.add_argument("--screenshot", type=str, default=None, help="save final frame to this path")
    p.add_argument("--warp", type=float, default=None, help="debug: start player at this world x")
    p.add_argument("--level", type=int, default=None, help="debug: starting level (default 1)")
    p.add_argument("--fullscreen", action="store_true", help="start fullscreen (F11 toggles)")
    p.add_argument("--no-audio", action="store_true")
    p.add_argument("--no-loading", action="store_true", help="skip the LoadingBar 15 splash")
    p.add_argument("--loading", action="store_true", help="force the LoadingBar 15 splash, even headless")
    p.add_argument("--loading-stats", action="store_true",
                   help="print actual per-bundle load seconds/bytes")
    p.add_argument("--skeletal-pilot", type=Path, help="load an experimental single-action visual")
    p.add_argument("--skeletal-monster", type=Path, help="load a skeletal monster manifest (one or more migrated actions; failed entries fall back to PNG)")
    p.add_argument("--skeletal-hero", type=Path,
                   help="load the hero skeletal export (P2: wait/jump2/hurt registry; dev-only)")
    p.add_argument("--hero-baseline", type=Path,
                   help="record P0.6 fixed-input behavior scenarios to this JSON (headless, isolated saves)")
    p.add_argument("--perf-sample", type=Path,
                   help="write incremental perf JSON (frame dts, peak working set, hero cache) to this path")
    p.add_argument("--seed", type=int, default=None,
                   help="fix the RNG seed for deterministic perf runs")
    p.add_argument("--perf-script", choices=("idle", "battle", "chain"), default=None,
                   help="windowed scripted inputs: idle / battle demo / non-looping action chain")
    p.add_argument("--perf-warmup", type=float, default=2.0,
                   help="warmup seconds excluded from perf percentiles (default 2.0)")
    p.add_argument("--perf-seconds", type=float, default=20.0,
                   help="sampling seconds reported by --perf-sample (default 20.0)")
    p.add_argument("--perf-stop-frames", type=int, default=0,
                   help="windowed run exits cleanly after this many perf frames (0 = unlimited)")
    p.add_argument("--perf-dress", type=Path, default=None,
                   help="run the 48-combo backpack re-dress probe in-process and write a JSON report")
    p.add_argument("--perf-resident", type=Path, default=None,
                   help="P6.2: run the 4-phase residency profile (cold/idle loop/17-action traverse/re-dress) and write a JSON report")
    p.add_argument("--max-cache", type=int, default=None,
                   help="P6.2 probe: override per-action compose LRU capacity (default: MAX_CACHE=512 unchanged)")
    p.add_argument("--guard-keep", action="store_true",
                   help="P6.2: retain startup-guard compose results (P6.1 behavior; default drops them after validation)")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    if args.seed is not None:
        random.seed(args.seed)
    if args.check_equipment:
        # 隔离回归在无窗口、无音频环境运行；存档目录的临时隔离由
        # release_check.check_equipment 内部完成（patch save 模块本身）。
        args.headless = True
        args.no_audio = True
    if args.hero_baseline:
        # 行为回放同样无窗口、无音频；存档隔离由 hero_record 内部完成。
        args.headless = True
        args.no_audio = True
    run(args)


def run(args: argparse.Namespace) -> None:
    if args.headless:
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
        os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from game.app import GameApp

    if getattr(sys, "frozen", False):
        # 发布包动作由内置英雄骨骼表接管：三个开发期骨骼开关（pilot 试点 /
        # monster 清单 / hero 显式指定）一律拒绝，避免与内置表争用或绕过
        # P4.4 进场守卫（如 slim 包 jump2 帧已裁空，pilot 撤回回退会崩）。
        from game.effect_registry import configure_packaged_effects
        configure_packaged_effects(Path(sys._MEIPASS))
        if args.skeletal_pilot is not None:
            raise SystemExit("发布包动作由内置英雄骨骼表接管，--skeletal-pilot 仅用于开发运行")
        release = Path(sys._MEIPASS) / "skeletal" / "monster.json"
        if release.is_file():
            if args.skeletal_monster is not None:
                raise SystemExit("发布包已内置怪物骨骼 rig，--skeletal-monster 仅用于开发运行")
            args.skeletal_monster = release
        from game.assets import Assets
        from game.hero_release import validate, validate_monster
        if args.skeletal_hero is not None:
            raise SystemExit("发布包已内置英雄骨骼表，--skeletal-hero 仅用于开发运行")
        try:
            args.skeletal_hero = validate(Path(sys._MEIPASS), Assets.HERO_ACTIONS, Assets.BUNDLE_ACTIONS)
            validate_monster(Path(sys._MEIPASS))
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
            raise SystemExit(f"[skeletal-hero] 发布资源校验失败，无法进场：{exc}") from exc

    show_loading = None
    if args.no_loading:
        show_loading = False
    elif args.loading or args.loading_stats:
        show_loading = True
    app = GameApp(headless=args.headless, audio=not args.no_audio, warp=args.warp,
                  start_level=args.level, level_id=args.level_id,
                  fullscreen=args.fullscreen, show_loading=show_loading,
                  loading_stats=args.loading_stats, skeletal_pilot_path=args.skeletal_pilot,
                  skeletal_monster_path=args.skeletal_monster,
                  skeletal_hero_path=args.skeletal_hero,
                  perf_sample=args.perf_sample, perf_script=args.perf_script,
                  perf_warmup=args.perf_warmup, perf_sample_s=args.perf_seconds,
                  perf_stop_frames=args.perf_stop_frames,
                  hero_cache_cap=args.max_cache,
                  guard_nokeep=not args.guard_keep)
    if (getattr(sys, "frozen", False) and args.skeletal_hero
            and args.skeletal_hero.name == "heroes.json"
            and (app.hero_errors or app.hero_withdrawn)):
        raise SystemExit("双英雄精简包初始化失败，无法回退到已裁剪帧")
    if args.check_equipment:
        from game.release_check import check_equipment

        check_equipment(app, args.check_equipment)
    elif args.hero_baseline:
        from game.hero_record import record_all

        record_all(args.hero_baseline, app)
    elif args.headless:
        app.run_headless(args.seconds, args.screenshot, battle=args.battle, demo=args.demo)
    else:
        if args.perf_dress:
            from game.perf_dress import run as run_perf_dress

            run_perf_dress(app, args.perf_dress)
            return
        if args.perf_resident:
            from game.perf_resident import run as run_resident

            run_resident(app, args.perf_resident)
            return
        if args.battle or args.perf_script in ("battle", "chain"):
            # 窗口模式直入战斗（此前 --battle 仅 headless 生效；P6.1 窗口
            # 测量要求两包同口径从战斗第一帧起测）。
            app.start_battle()
        app.run()


if __name__ == "__main__":
    main()
