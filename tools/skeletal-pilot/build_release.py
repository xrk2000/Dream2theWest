"""Build an isolated, windowed Windows release with the accepted hit2 export."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
STASH = ROOT.parent / "spine-animation-stash"
LAYERS = STASH / "monster-pilot/layers"
VENDOR = ROOT / "third_party/rigby2d"
CLIP = "monster/6/hit2"
NAME = "zmxy1_pygame"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def files(folder):
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}


def main():
    version = datetime.now().strftime("%Y%m%d-%H%M%S")
    work = ROOT / "build" / ("skeletal-" + version)
    dist = ROOT / "dist" / work.name
    work.mkdir(parents=True)
    dist.mkdir(parents=True)
    assets = work / "assets"
    payload = work / "skeletal"
    payload.mkdir()
    config = json.loads((LAYERS / "monster-pilot.json").read_text(encoding="utf8"))
    if config["clip"] != CLIP or config["type"] != 6 or config["animation"] != "hit2":
        raise ValueError("Unapproved monster configuration")
    config.update(runtime="runtime", library="skeletal_pixels_v2.dll")
    dll = STASH / config["library"]
    if digest(dll) != "a2125a3ef7233563392576f15c63181ec1b5775b3ead77c29553348354cf7097":
        raise ValueError("Revalidate native DLL before changing the release pin")
    shutil.copy2(dll, payload)
    for ext in ("json", "atlas", "png"):
        shutil.copy2(LAYERS / ("monster6_hit2." + ext), payload)
    for name in ("LICENSE-APACHE", "LICENSE-MIT", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(VENDOR / name, payload)
    shutil.copytree(VENDOR / "rigby2d", payload / "runtime/rigby2d",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (payload / "monster.json").write_text(json.dumps(config, indent=2), encoding="utf8")
    metadata = {"clip": CLIP, "version": version, "runtime": "Rigby2D 0.6.0",
                "sha256": {n: digest(payload / n) for n in sorted(files(payload))}}
    (payload / "release.json").write_text(json.dumps(metadata, indent=2), encoding="utf8")

    source = ROOT / "assets"
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf8"))
    entry = manifest["clips"][CLIP]
    excluded = set(entry["frames"])
    shared = {n for k, v in manifest["clips"].items() if k != CLIP for n in v["frames"]}
    if len(excluded) != 83 or excluded & shared or any(
            Path(n).parent.as_posix() != "sprites/" + CLIP for n in excluded):
        raise ValueError("Unexpected shared or missing frames")
    entry.update(logical_frames=83, frames=[], renderer="skeletal")
    shutil.copytree(source, assets, ignore=lambda folder, names: [
        n for n in names if (Path(folder) / n).relative_to(source).as_posix() in excluded])
    (assets / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf8")

    cmd = [sys.executable, "-m", "PyInstaller", "--windowed", "--log-level", "WARN",
           "--name", NAME, "--contents-directory", ".", "--distpath", str(dist),
           "--workpath", str(work), "--specpath", str(work), "--collect-submodules", "game",
           "--exclude-module", "numpy", "--exclude-module", "yaml"]
    for src, dest in ((assets, "assets"), (payload, "skeletal"), (ROOT / "data", "data"),
                      (ROOT / "readme.md", ".")):
        cmd.extend(["--add-data", f"{src};{dest}"])
    subprocess.run(cmd + ["main.py"], cwd=ROOT, check=True)
    app = dist / NAME
    if files(app / "assets") != files(source) - excluded:
        raise ValueError("Unexpected packaged assets")
    for n in files(payload):
        if digest(payload / n) != digest(app / "skeletal" / n):
            raise ValueError(n)
    if digest(assets / "manifest.json") != digest(app / "assets/manifest.json"):
        raise ValueError("Unexpected manifest")
    (app / "saves").mkdir(exist_ok=True)
    archive = shutil.make_archive(str(dist / NAME), "zip", dist, NAME)
    with zipfile.ZipFile(archive) as z:
        if z.testzip() or NAME + "/" + NAME + ".exe" not in z.namelist():
            raise ValueError("Broken archive")
    print(archive)


if __name__ == "__main__":
    main()
