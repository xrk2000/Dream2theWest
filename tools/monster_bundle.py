"""Read-only monster inventory and P8 trial payload assembly."""
import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STASH = ROOT.parent / "spine-animation-stash"
SIX = ("monster/6/hit2", "monster/6/wait", "monster/11/hit2",
       "monster/4/hit2", "monster/26/hit2", "monster/26/hit3")


PILOT_FILES = {
    "monster6_hit2.json": "60aa55ae56a8710aa05817a4cc7aec406d0f5c18bdbf8ad7acf992d0a3dfb748",
    "monster6_hit2.atlas": "24b884b0d216ec2971b5425609761a3894e2097cedb3fa12e58502b3aee1b5c3",
    "monster6_hit2.png": "93968f014f0771c193b307e23d31adb2e7bd9dc2545153b88a76d2c891a9d514",
}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path: Path) -> dict:
    return json.loads(path.read_bytes())


def inside(root: Path, path: Path) -> Path:
    resolved = path.resolve(strict=True)
    if not resolved.is_relative_to(root.resolve()):
        raise ValueError(f"Outside {root}: {resolved}")
    return resolved


def inspect_manifest(manifest: Path, stash: Path) -> dict:
    sys.path.insert(0, str(ROOT / "third_party/rigby2d"))
    try:
        from rigby2d import Atlas
    finally:
        sys.path.pop(0)
    stash = stash.resolve()
    pilot = stash / "monster-pilot"
    ledger = stash / "jobs/monster-sweep/LEDGER.md"
    assets = ROOT / "assets"
    clips = read(assets / "manifest.json")["clips"]
    actions = {}
    for line in ledger.read_text(encoding="utf8").splitlines():
        if line.startswith("| monster/"):
            key, status, _, _, reason, job = map(str.strip, line.split("|")[1:-1])
            if key in actions:
                raise ValueError(f"Duplicate ledger entry {key}")
            actions[key] = dict(status=status, reason=reason, job=job)
    if set(actions) != {k for k in clips if k.startswith("monster/")}:
        raise ValueError("Ledger and game clip sets differ")
    accepted = {k for k, v in actions.items() if v["status"] == "accepted"}
    retained = {f for k, c in clips.items() if k not in accepted for f in c["frames"]}
    for key, row in actions.items():
        frames = clips[key]["frames"]
        row["png"] = {f: sha(inside(assets, assets / f)) for f in frames}
        row["preview_only"] = sorted(set(frames) - retained) if key in accepted else []

    seen = set()
    for rel in read(manifest)["rigs"]:
        path = inside(pilot, manifest.parent / rel)
        if path.parent != pilot / "layers" and not path.is_relative_to(pilot / "production"):
            raise ValueError(f"Unexpected source {path}")
        cfg = read(path)
        key = cfg["clip"]
        if key in seen or key not in accepted:
            raise ValueError(f"Unexpected or duplicate clip {key}")
        seen.add(key)
        row = actions[key]
        if (key != f"monster/{cfg['type']}/{cfg['animation']}" or
                (path.parent / cfg["library"]).resolve() != stash / "skeletal_pixels_v2.dll"):
            raise ValueError(f"Invalid config {key}")
        for field in ("atlas", "skeleton"):
            if Path(cfg[field]).name != cfg[field]:
                raise ValueError(f"Non-local {field} for {key}")
        atlas = inside(path.parent, path.parent / cfg["atlas"])
        skel = inside(path.parent, path.parent / cfg["skeleton"])
        pages = Atlas.parse(atlas.read_text(encoding="utf8")).pages
        files = [skel, atlas, *(inside(path.parent, atlas.parent / x.name) for x in pages)]
        if (not pages or len({f.name.lower() for f in files}) != len(files)
                or any(f.parent != path.parent for f in files)
                or cfg["animation"] not in read(skel)["animations"]):
            raise ValueError(f"Unsupported layout or animation {key}")
        if key == SIX[0]:
            proof = pilot / "layers/game-compare-6.json"
            if {f.name: sha(f) for f in files} != PILOT_FILES:
                raise ValueError("Changed monster 6 export")
            if sha(proof) != "43ae128c470501debf1525d567b0d6906b2341e3de032673c2f3cb75eb89dd31":
                raise ValueError("Changed monster 6 evidence")
            if path != proof.parent / "monster-pilot.json" or len(read(proof)) != 83:
                raise ValueError("Unexpected pilot evidence")
        else:
            job = "jobs/swf-rig-lab/monster11" if key == "monster/11/hit2" else row["job"]
            root = inside(stash / "jobs", stash / job)
            proof = root / "check/comparison.json"
            summary = read(proof)["summary"]
            original = read(root / "build/monster-pilot.json")
            if any(cfg[k] != original[k] for k in ("animation", "clip", "type", "atlas", "skeleton")):
                raise ValueError(f"Changed config {key}")
            if (summary["clip"] != key or summary["frames"] != len(clips[key]["frames"])
                    or summary["build_sha256"] != sha(root / "build/build.json")
                    or any(sha(root / "build" / f.name) != sha(f) for f in files)):
                raise ValueError(f"Stale evidence {key}")
        row.update(config=path.relative_to(stash).as_posix(), config_sha=sha(path),
                   evidence=proof.relative_to(stash).as_posix(), evidence_sha=sha(proof),
                   files={f.name: sha(f) for f in files})
    if seen != accepted:
        raise ValueError(f"Missing clips {sorted(accepted - seen)}")
    result = dict(actions=actions, manifest=sha(manifest), ledger=sha(ledger),
                  library=sha(stash / "skeletal_pixels_v2.dll"),
                  clips=sha(assets / "manifest.json"), logic=sha(ROOT / "data/monsters.json"))
    result["fingerprint"] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
    return result


def stage_six(inventory: dict, stash: Path, payload: Path) -> dict:
    entries = []
    for key in SIX:
        row = inventory["actions"][key]
        path = stash / row["config"]
        if sha(path) != row["config_sha"]:
            raise ValueError(key)
        cfg = read(path)
        folder = payload / key
        folder.mkdir(parents=True)
        for name, expected in row["files"].items():
            dest = folder / name
            shutil.copyfile(path.parent / name, dest)
            if sha(dest) != expected:
                raise ValueError(dest)
        entries.append(dict(clip=key, type=cfg["type"], animation=cfg["animation"],
                            skeleton=key + "/" + cfg["skeleton"], atlas=key + "/" + cfg["atlas"],
                            runtime="runtime", library="skeletal_pixels_v2.dll"))
    return {"rigs": entries}


def stage_all(inventory: dict, stash: Path, payload: Path,
              withdrawn: "tuple[str, ...]" = ()) -> dict:
    """全部准入动作暂存为多动作索引（P8.4 精简候选）；withdrawn 键从
    索引移除（该动作由保留的 PNG 顶上），其余逐文件哈希校验入包。"""
    entries = []
    for key in sorted(inventory["actions"]):
        row = inventory["actions"][key]
        if key in withdrawn or row["status"] != "accepted":
            continue  # rejected/deferred/keep-png 无 rig 配置，走保留 PNG
        path = stash / row["config"]
        if sha(path) != row["config_sha"]:
            raise ValueError(key)
        cfg = read(path)
        folder = payload / key
        folder.mkdir(parents=True)
        for name, expected in row["files"].items():
            dest = folder / name
            shutil.copyfile(path.parent / name, dest)
            if sha(dest) != expected:
                raise ValueError(dest)
        entries.append(dict(clip=key, type=cfg["type"], animation=cfg["animation"],
                            skeleton=key + "/" + cfg["skeleton"], atlas=key + "/" + cfg["atlas"],
                            runtime="runtime", library="skeletal_pixels_v2.dll"))
    return {"rigs": entries}


def compute_monster_trim(inventory: dict, enabled_keys,
                         withdrawn: "tuple[str, ...]" = ()):
    """P8.4 裁图集：骨骼接管动作的独占 PNG（preview_only）。

    返回 (trim: assets 相对路径集合, retained: {rel: sha}, report)。
    未启用动作与 withdrawn（撤回恢复）动作的 PNG 全部保留；任何帧同时
    出现在裁集与保留集（共享消费者）即阻断，不静默降级。"""
    trim: set = set()
    retained: dict = {}
    for key, row in inventory["actions"].items():
        if key in enabled_keys and key not in withdrawn:
            exclusive = set(row.get("preview_only", row["png"]))
            if not exclusive <= row["png"].keys():
                raise ValueError(f"Unknown trim path for {key}")
            trim.update(exclusive)
            retained.update({f: h for f, h in row["png"].items() if f not in exclusive})
        else:
            retained.update(row["png"])
    overlap = trim & retained.keys()
    if overlap:
        raise ValueError(f"shared frames staged for trim: {sorted(overlap)[:4]}")
    report = dict(trim=sorted(trim), retained=retained,
                  withdrawn=sorted(withdrawn))
    return trim, retained, report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--stash", type=Path, default=STASH)
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    source = args.manifest or args.stash / "monster-pilot/production/manifest.json"
    report = inspect_manifest(source, args.stash)
    args.out.mkdir(parents=True)
    (args.out / "inventory.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    (args.out / "summary.txt").write_text("\n".join(
        f"{key} {item['status']} {len(item['preview_only'])} {item['reason']}"
        for key, item in sorted(report["actions"].items())), encoding="utf8")
    print(report["fingerprint"])
