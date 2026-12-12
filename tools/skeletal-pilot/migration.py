"""Read-only migration audit and Windows benchmark gate. Python stdlib only."""
import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "assets"


def load(path):
    return json.loads(path.read_bytes())


def inspect_clip(name):
    clips = load(ASSETS / "manifest.json")["clips"]
    clip = clips[name]
    used = Counter(f for c in clips.values() for f in set(c["frames"]))
    paths = set(clip["frames"])
    shared = sorted(f for f in paths if used[f] > 1)
    count = clip.get("logical_frames", len(clip["frames"]))
    result = {k: v for k, v in clip.items() if k != "frames"}
    result.update(clip=name, logical_frames=count, png_count=len(paths),
                  shared=shared, exclusive_bytes=sum((ASSETS / f).stat().st_size
                  for f in paths if used[f] == 1 and (ASSETS / f).is_file()),
                  rgba_estimate=len(paths)*clip["width"]*clip["height"]*4,
                  missing=sorted(f for f in paths if not (ASSETS / f).is_file()))
    if name.startswith("monster/"):
        _, enemy, action = name.split("/")
        spec = load(ROOT / "data/monsters.json")[enemy]["actions"][action]
        result["logic"] = spec
        result["loop_mismatch"] = spec.get("loop", False) != clip["loop"]
        result["length_mismatch"] = spec["frames"] != count
    return result


def require(condition, label):
    if not condition:
        raise ValueError(label)


def gate(folder):
    summary = {}
    reference = None
    for variant in ("baseline", "pilot"):
        root = folder / variant
        runs = [load(f) for f in sorted(root.glob("window*.json"))]
        require(len(runs) == 3, "Expected three window reports per variant")
        for r in runs:
            require(r["window"] is True and r["variant"] == variant, "Wrong run type")
            identity = (r["monster"], r["action"], r["frames"], sorted(r["coverage"]))
            if reference is None:
                reference = identity
                name = f"monster/{identity[0]}/{identity[1]}"
                clip = inspect_clip(name)
                require(not clip["shared"] and not clip["missing"], "Check frame ownership")
                require(not clip["logic"].get("loop"), "Looping actions need a cycle probe")
                end = clip["logic"]["frames"]
                if any(e["frame"] == end and any(op["op"] == "end" for op in e["ops"])
                       for e in clip["logic"].get("events", [])):
                    end -= 1
                expected = [[side, i] for side in (-1, 1) for i in range(1, end+1)]
                require(identity[3] == expected, "Incomplete two-facing coverage")
            require(identity == reference, "Mismatched scenes or sample sizes")
            require(r["frames"] == r["active_frames"] > 0, "Invalid active frames")
            # +10 与 probe_monster.py 的"非循环动作另有 10 次再入绘制
            # （run 2–11 各一次）"互为约定：probe 内循环结构改动时两处同步。
            draws = r["frames"] + 10 if variant == "pilot" else 0
            require(r["rig_draws_with_reentry"] == draws, "Wrong draw count")
            require(r["p95_frame_ms"] > 0 and r["peak_working_set_bytes"] > 0, "Invalid sample")
        archive = root / "probe.zip"
        with ZipFile(archive) as z:
            prefix = "probe/assets/sprites/" + name + "/"
            pngs = {p for p in z.namelist() if p.startswith(prefix) and p.endswith(".png")}
            original = {"probe/assets/" + f for f in load(ASSETS / "manifest.json")["clips"][name]["frames"]}
            require(pngs == (original if variant == "baseline" else set()), "Wrong ZIP frames")
            if variant == "pilot":
                cfg = json.loads(z.read("probe/pilot/monster-pilot.json"))
                require(cfg["clip"] == name, "Wrong packaged clip")
                for key in ("skeleton", "atlas", "library"):
                    require("probe/pilot/" + cfg[key] in z.namelist(), "Missing " + key)
        summary[variant] = {k: median(r[k] for r in runs)
                            for k in ("p95_frame_ms", "peak_working_set_bytes")}
        summary[variant]["zip_bytes"] = archive.stat().st_size
    old, new = summary["baseline"], summary["pilot"]
    ratio = new["p95_frame_ms"] / old["p95_frame_ms"]
    return dict(clip=name, **summary, p95_change_pct=round(100*(ratio-1), 3),
                resource_pass=ratio <= 1.05 and all(new[k] < old[k] for k in
                ("peak_working_set_bytes", "zip_bytes")))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("inspect").add_argument("clip")
    commands.add_parser("gate").add_argument("folder", type=Path)
    args = parser.parse_args()
    try:
        result = inspect_clip(args.clip) if args.command == "inspect" else gate(args.folder)
    except (ValueError, KeyError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("resource_pass") is False:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
