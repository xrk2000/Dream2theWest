"""Inspect, compile and compare one game clip using the original SWF."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys

from .movie import Movie, check
from .project import assemble, convert
from .render import Compiler, export
from .scene import auto_groups, clip_info, discover, read, sample, split, write


def new_folder(path):
    out = path.resolve()
    out.mkdir(parents=True, exist_ok=False)
    return out


def inspect(args):
    movie, plan = discover(args.clip, args.swf, args.outer, args.sprite, args.label)
    plan["expand"] = args.expand
    plan["hide"] = args.hide
    for choice in args.freeze:
        path, eq, frame = choice.partition("=")
        frame, colon, tag = frame.partition(":")
        check(not colon or tag == "free", f"Unknown freeze suffix :{tag} (use :free)")
        check(path not in plan["clocks"], f"Duplicate freeze at {path}")
        clock = dict(mode="freeze", offset=int(frame)-1 if eq else 0)
        if tag == "free":
            clock["free_children"] = True
        plan["clocks"][path] = clock
    frames, detail = sample(movie, plan, inspect=True)
    items = [item for f in frames for item in split(f, args.expand)]
    plan["groups"] = auto_groups(items, args.motion)
    if args.motion_all:
        unsafe = {k for k, n in items if n.item.filters or n.item.mask or n.item.blend > 1}
        for group in plan["groups"]:
            group["motion"] = len(group["paths"]) == 1 and group["paths"][0] not in unsafe
    plan["warnings"] = sorted(movie.warnings)
    out = new_folder(args.out)
    write(out / "plan.json", plan)
    write(out / "trace.json", dict(warnings=sorted(movie.warnings), frames=detail))
    print(f'{plan["clip"]}  outer={plan["outer"]}  sprite={plan["sprite"]}  '
          f'SWF={plan["source_frames"]}  game={plan["frames"]}  layers={len(plan["groups"])}')
    if not plan["frame_map"]:
        print("Frame counts differ. Set frame_map before building.")
    print(out / "plan.json")


def validate_clip(plan):
    info = clip_info(plan["clip"])
    check(plan["canvas"] == [info["width"], info["height"]] and
          plan["anchor"] == [info["anchor_x"], info["anchor_y"]] and
          plan["fps"] == info["fps"] and
          plan["frames"] == info.get("logical_frames", len(info["frames"])),
          "Game clip changed. Inspect again. Use shift for registration.")
    check(plan["fps"] == 24, "Game sampling currently requires 24 fps")


def build(args):
    plan = read(args.plan)
    validate_clip(plan)
    movie = Movie(Path(plan["swf"]).read_bytes())
    movie.warnings.update(plan.get("warnings", []))
    frames, detail = sample(movie, plan)
    compiler = Compiler(movie)
    swf, tracks, motions = compiler.build(plan, frames)
    out = new_folder(args.out)
    print(out, flush=True)
    write(out / "plan.json", plan)
    write(out / "trace.json", dict(warnings=sorted(movie.warnings), frames=detail))
    (out / "poses.swf").write_bytes(swf)
    export(out, tracks)
    report = assemble(out, plan, tracks, motions,
                      getattr(compiler, "group_blends", None))
    convert(out, plan, report["name"], report)
    report["tool_sha256"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                             for p in sorted(Path(__file__).parent.glob("*.py"))}
    report["reference_sha256"] = {
        str(p.relative_to(out).as_posix()): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted((out / "render").rglob("*.png"))
        if p.parent.name.split("_")[:2] == ["DefineSprite", str(report["tracks"][0]["sid"])]}
    report["sha256"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in sorted(out.iterdir()) if p.suffix in (".json", ".swf", ".rigby", ".atlas", ".png")}
    write(out / "build.json", report)
    print(f'{report["name"]}.rigby  images={report["images"]}  slots={report["slots"]}  '
          f'animated_bones={report["animated_bones"]}')


def main():
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    scan = commands.add_parser("inspect", help="resolve body, plan and placement trace")
    scan.add_argument("clip")
    scan.add_argument("--swf", type=Path)
    scan.add_argument("--outer", type=int)
    scan.add_argument("--sprite", type=int, help="use a body symbol directly with manifest body_offset")
    scan.add_argument("--label")
    scan.add_argument("--expand", action="append", default=[], metavar="PATH")
    motion = scan.add_mutually_exclusive_group()
    motion.add_argument("--motion", action="append", default=[], metavar="PATH")
    motion.add_argument("--motion-all", action="store_true",
                        help="keep local transforms for all eligible single-depth groups")
    scan.add_argument("--hide", action="append", default=[], metavar="PATH")
    scan.add_argument("--freeze", action="append", default=[], metavar="PATH[=FRAME][:free]",
                      help="freeze a nested sprite at a 1-based frame (default 1); "
                           ":free keeps descendant clocks running at the node's real age")
    scan.add_argument("--out", type=Path, required=True)
    scan.set_defaults(run=inspect)
    make = commands.add_parser("build", help="compile plan into a new job directory")
    make.add_argument("plan", type=Path)
    make.add_argument("--out", type=Path, required=True)
    make.set_defaults(run=build)
    compare = commands.add_parser("verify", help="render all frames and compare with source and game")
    compare.add_argument("job", type=Path)
    compare.add_argument("--out", type=Path, required=True)
    compare.add_argument("--variant", choices=("wukong", "tangseng"), default="wukong")
    compare.set_defaults(run=verify)
    args = parser.parse_args()
    try:
        args.run(args)
    except (OSError, KeyError, ValueError, subprocess.CalledProcessError, ImportError) as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    return 0


def verify(args):
    from .verify import compare

    job = args.job.resolve()
    plan = read(job / "plan.json")
    validate_clip(plan)
    compare(job, plan, new_folder(args.out), args.variant)


if __name__ == "__main__":
    sys.exit(main())
