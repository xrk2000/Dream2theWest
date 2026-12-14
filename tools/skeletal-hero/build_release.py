# -*- coding: utf-8 -*-
"""英雄骨骼试装包构建器（P4）。平行于 tools/skeletal-pilot/build_release.py，
不改动怪物试点脚本。

模式：
  check  构建前依赖检查：输出拟移除/保留/原因/引用方（trim_report），
         任一共享引用即拒绝裁剪。不产出包。
  build  隔离试装包：--variant full|slim|slim-nojump2
         full = 原版对照包（怪物 payload + 全量 assets，无英雄）；
         slim = 精简包（英雄 payload + 裁去已启用动作独占旧图）；
         slim-nojump2 = 撤回 jump2 的重建包（英雄 payload 去 jump2，
         jump2 旧图保留）。
         打包后逐文件核对 + ZIP 校验，产出 release 元数据（版本/SHA-256/裁剪清单）。

裁剪面（check 验证独占性后才裁）：
  1. manifest 三动作 clip 帧（wait 100 / jump2 10 / hurt 15，独占）；
  2. 纸娃娃 bands 独占 PNG：(wukong,wait)=wait_b3/4/5、(wukong,hurt)=
     hurt_b1/2/3/5（仅被对应段引用）；
  3. 不裁：paperdoll 共享层（cloth1-4/weapon1，被 walk/run/hit* 使用）、
     其他英雄/动作帧、共享附件（英雄 147 附件与旧 assets 零交集）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STASH = ROOT.parent / "spine-animation-stash"
LAYERS = STASH / "monster-pilot/layers"
VENDOR = ROOT / "third_party/rigby2d"
MONSTER_CLIP = "monster/6/hit2"
HERO_EXPORT_SRC = (STASH / "jobs" / "hero-runtime-p1-20261213-01" / "p1a" /
                   "export" / "hero_actions.json")
NAME = "zmxy1_pygame"
DLL_PIN = "a2125a3ef7233563392576f15c63181ec1b5775b3ead77c29553348354cf7097"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def files(folder):
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}


def nominated_actions():
    """从 game/assets.py 解析 Assets.HERO_ACTIONS（不 import pygame）。"""
    src = (ROOT / "game" / "assets.py").read_text(encoding="utf8")
    m = re.search(r"HERO_ACTIONS = \(([^)]*)\)", src)
    return tuple(re.findall(r'"([^"]+)"', m.group(1)))


def load_manifest():
    return json.loads((ROOT / "assets" / "manifest.json").read_text(encoding="utf8"))


def load_paperdoll():
    return json.loads((ROOT / "data" / "paperdoll.json").read_text(encoding="utf8"))


def compute_trim(actions):
    """返回 (trim_relpaths, report)；actions = 要启用的英雄动作元组。"""
    manifest = load_manifest()
    paper = load_paperdoll()
    trim = []
    report = {"trim": [], "keep": {}, "refs": {}}

    # 1. clip 帧独占性
    nom = set(actions)
    shared = {n for k, v in manifest["clips"].items()
              if k not in nom for n in v["frames"]}
    for action in actions:
        entry = manifest["clips"][action]
        excl = set(entry["frames"])
        overlap = excl & shared
        report["refs"][action] = {"frames": len(excl), "shared": sorted(overlap)}
        if overlap:
            raise ValueError(f"{action} frames shared with other clips: {overlap}")
        trim.extend(excl)

    # 2. 纸娃娃 bands 独占性
    all_band_refs = {}
    for hero, cfg in paper["heroes"].items():
        for act, info in cfg.get("actions", {}).items():
            for k, band in (info.get("bands") or {}).items():
                all_band_refs.setdefault(band["path"], []).append(f"{hero}/{act}[{k}]")
    for action in actions:
        hero, act = action.split("/")
        info = paper["heroes"][hero]["actions"].get(act, {})
        for k, band in (info.get("bands") or {}).items():
            refs = all_band_refs.get(band["path"], [])
            report["refs"][f"band {action}[{k}]"] = {"path": band["path"],
                                                     "refs": refs}
            if refs != [f"{hero}/{act}[{k}]"]:
                raise ValueError(f"band {action}[{k}] shared: {refs}")
            bdir = ROOT / "assets" / band["path"]
            trim.extend((bdir / f).relative_to(ROOT).as_posix()
                        for f in files(bdir))

    # 3. 英雄附件与旧 assets 零交集
    export = json.loads(HERO_EXPORT_SRC.read_text(encoding="utf8"))
    old_names = {p.name for p in (ROOT / "assets").rglob("*") if p.is_file()}
    hero_names = {info["png"] for info in export["attachments"].values()
                  if info.get("png")}
    clash = hero_names & old_names
    report["keep"]["attachment_clash"] = sorted(clash)
    if clash:
        raise ValueError(f"hero attachment name clash with assets: {clash}")
    report["keep"]["shared_paperdoll_layers"] = sorted(
        paper["heroes"]["wukong"].get("layers", {}).keys())
    report["keep"]["other_actions"] = "walk/run/hit*/jump1/jump3 等保留旧路径"
    report["trim"] = sorted(set(trim))
    return sorted(set(trim)), report


def cmd_check(args):
    actions = tuple(a for a in nominated_actions())
    if args.variant == "slim-nojump2":
        actions = tuple(a for a in actions if a != "wukong/jump2")
    if args.approval:
        from approval import require
        require(args.approval, actions, HERO_EXPORT_SRC)
    trim, report = compute_trim(actions)
    report["nominated"] = list(actions)
    report["trim_count"] = len(trim)
    (args.out / "trim_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf8")
    lines = ["# 英雄试装裁剪报告", "",
             f"提名动作：{', '.join(actions)}",
             f"拟移除 {len(trim)} 个独占旧图：", ""]
    lines += [f"- {p}" for p in trim]
    lines += ["", "## 保留与原因", "",
              f"- 英雄附件与旧 assets 交集：{report['keep']['attachment_clash'] or '无'}",
              f"- paperdoll 共享层保留：{report['keep']['shared_paperdoll_layers']}",
              f"- {report['keep']['other_actions']}", "",
              "## 引用方", ""]
    for k, v in report["refs"].items():
        lines.append(f"- {k}: {v}")
    (args.out / "trim_report.md").write_text("\n".join(lines), encoding="utf8")
    print(f"CHECK: trim={len(trim)} actions={list(actions)}")
    return 0


def cmd_build(args):
    variant = args.variant
    if variant not in ("full", "slim", "slim-nojump2"):
        raise SystemExit("unknown variant")
    actions = nominated_actions()
    if variant == "slim-nojump2":
        actions = tuple(a for a in actions if a != "wukong/jump2")
    approval_hash = None
    if variant == "full":
        actions = ()
    else:
        from approval import require
        approval_hash = require(args.approval, actions, HERO_EXPORT_SRC)
    version = datetime.now().strftime("%Y%m%d-%H%M%S")
    work = ROOT / "build" / f"hero-{variant}-{version}"
    dist = ROOT / "dist" / work.name
    work.mkdir(parents=True)
    dist.mkdir(parents=True)

    # 怪物 payload（与试点包同源）
    dll = STASH / "skeletal_pixels_v2.dll"
    if digest(dll) != DLL_PIN:
        raise ValueError("Revalidate native DLL before changing the release pin")
    payload = work / "skeletal"
    payload.mkdir()
    config = json.loads((LAYERS / "monster-pilot.json").read_text(encoding="utf8"))
    if config["clip"] != MONSTER_CLIP:
        raise ValueError("Unapproved monster configuration")
    config.update(runtime="runtime", library="skeletal_pixels_v2.dll")
    shutil.copy2(dll, payload)
    for ext in ("json", "atlas", "png"):
        shutil.copy2(LAYERS / f"monster6_hit2.{ext}", payload)
    for name in ("LICENSE-APACHE", "LICENSE-MIT", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(VENDOR / name, payload)
    shutil.copytree(VENDOR / "rigby2d", payload / "runtime/rigby2d",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (payload / "monster.json").write_text(json.dumps(config, indent=2), encoding="utf8")

    # 英雄 payload + 裁剪
    assets = work / "assets"
    trim = []
    if variant != "full":
        shutil.copytree(HERO_EXPORT_SRC.parent / "attachments",
                        payload / "hero" / "attachments")
        export = json.loads(HERO_EXPORT_SRC.read_text(encoding="utf8"))
        export["actions"] = {name: export["actions"][name] for name in actions}
        (payload / "hero" / "hero_actions.json").write_text(
            json.dumps(export, ensure_ascii=False), encoding="utf8")
        trim, report = compute_trim(actions)
        # trim 为仓库根相对路径（assets/...）；assets 拷贝树内为去前缀路径。
        trim_rel = {p[len("assets/"):] if p.startswith("assets/") else p
                    for p in trim}
        manifest = load_manifest()
        for action in actions:
            entry = manifest["clips"][action]
            entry.update(logical_frames=len(entry["frames"]), frames=[],
                         renderer="skeletal")
        shutil.copytree(ROOT / "assets", assets, ignore=lambda folder, names: [
            n for n in names if (Path(folder) / n).relative_to(
                ROOT / "assets").as_posix() in trim_rel])
        (assets / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False),
                                              encoding="utf8")
        paper = load_paperdoll()
        for action in actions:
            hero, act = action.split("/")
            paper["heroes"][hero]["actions"].pop(act, None)
        shutil.copytree(ROOT / "data", work / "data")   # 全量 data，仅覆写 paperdoll
        (work / "data" / "paperdoll.json").write_text(
            json.dumps(paper, ensure_ascii=False), encoding="utf8")
    else:
        shutil.copytree(ROOT / "assets", assets)

    meta = {"variant": variant, "version": version, "approval_sha256": approval_hash,
            "actions": list(actions), "trim": trim,
            "hero_export_sha256": (digest(payload / "hero" / "hero_actions.json")
                                   if variant != "full" else None),
            "git": subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                  capture_output=True, text=True).stdout.strip()}
    meta["dirty"] = bool(subprocess.run(
        ["git", "status", "--porcelain"], cwd=ROOT,
        capture_output=True, text=True).stdout.strip())
    (payload / "release.json").write_text(json.dumps(meta, indent=2), encoding="utf8")

    cmd = [sys.executable, "-m", "PyInstaller", "--windowed", "--log-level", "WARN",
           "--name", NAME, "--contents-directory", ".", "--distpath", str(dist),
           "--workpath", str(work), "--specpath", str(work),
           "--collect-submodules", "game", "--exclude-module", "numpy",
           "--exclude-module", "yaml"]
    data_src = (work / "data") if variant != "full" else (ROOT / "data")
    for src, dest in ((assets, "assets"), (payload, "skeletal"),
                      (data_src, "data"), (ROOT / "readme.md", ".")):
        if Path(src).exists():
            cmd.extend(["--add-data", f"{src};{dest}"])
    subprocess.run(cmd + ["main.py"], cwd=ROOT, check=True)
    app = dist / NAME
    if variant != "full":
        if require(args.approval, actions, HERO_EXPORT_SRC) != approval_hash:
            raise ValueError("Approval changed during build")
        sys.path.insert(0, str(ROOT))
        from game.hero_release import validate
        validate(app, actions)
    src_set = files(ROOT / "assets") if variant == "full" else \
        files(ROOT / "assets") - trim_rel
    if variant == "full":
        if files(app / "assets") != files(ROOT / "assets"):
            raise ValueError("Unexpected packaged assets (full)")
    else:
        if files(app / "assets") != src_set:
            raise ValueError("Unexpected packaged assets (trimmed)")
    for n in files(payload):
        if digest(payload / n) != digest(app / "skeletal" / n):
            raise ValueError(n)
    if variant != "full":
        # 裁剪包的 manifest 内容（frames=[]/logical_frames/renderer 改写）
        # 必须逐字节入包；文件集合相等不保证内容一致。
        if digest(assets / "manifest.json") != digest(app / "assets" / "manifest.json"):
            raise ValueError("Unexpected packaged manifest")
        if digest(work / "data" / "paperdoll.json") != \
                digest(app / "data" / "paperdoll.json"):
            raise ValueError("Unexpected paperdoll")
    (app / "saves").mkdir(exist_ok=True)
    archive = shutil.make_archive(str(dist / NAME), "zip", dist, NAME)
    with zipfile.ZipFile(archive) as z:
        if z.testzip() or NAME + "/" + NAME + ".exe" not in z.namelist():
            raise ValueError("Broken archive")
    print(archive)
    print("ZIP bytes:", Path(archive).stat().st_size)
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=("check", "build"))
    p.add_argument("--variant", default="slim")
    p.add_argument("--approval", type=Path, help="Required fidelity audit for slim builds")
    p.add_argument("--out", type=Path,
                   default=STASH / "jobs" / "hero-runtime-p4-20261213-04" / "build")
    args = p.parse_args()
    # --out 仅承载 check 模式的裁剪报告（迭代覆写语义）；build 的真实产出
    # 是 build/、dist/ 下按时间戳新建的目录（同秒冲突 fail-closed）。
    if args.mode == "check":
        args.out.mkdir(parents=True, exist_ok=True)
    return cmd_check(args) if args.mode == "check" else cmd_build(args)


if __name__ == "__main__":
    raise SystemExit(main())
