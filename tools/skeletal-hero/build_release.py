# -*- coding: utf-8 -*-
"""英雄骨骼试装包构建器（P4；P5.0.3/0.6 参数化）。平行于
tools/skeletal-pilot/build_release.py，不改动怪物试点脚本。

模式：
  check  构建前依赖检查：输出拟移除/保留/原因/引用方（trim_report），
         任一共享引用即拒绝裁剪。不产出包。
  build  隔离试装包：--variant full|slim
         full = 原版对照包（怪物 payload + 全量 assets，无英雄）；
         slim = 精简包（英雄 payload + 裁去启用动作独占旧图）。
         --export/--candidate 指定候选侧输入（P5 起必填，不再固定 P1/P4
         路径）；--approval 指定验收 audit.json（slim 必填）；
         --withdraw <hero/action>（可重复）按动作撤回重建：该动作移出
         英雄 payload、其独占旧图保留。
         打包后逐文件核对 + ZIP 校验，产出 release 元数据。

裁剪面（check 验证独占性后才裁）：
  1. 启用动作 manifest clip 帧（独占性逐条核对）；
  2. 纸娃娃 bands 独占 PNG（仅被对应段引用才裁）；
  3. 不裁：paperdoll 共享层、其他英雄/动作帧、共享附件。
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
# P5.0.3：默认路径仅为存档命令兼容；新命令显式传 --export/--candidate。
HERO_EXPORT_DEFAULT = (STASH / "jobs" / "hero-runtime-p1-20261213-01" / "p1a" /
                       "export")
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


def compute_trim(actions, export_json):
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
    export = json.loads(export_json.read_text(encoding="utf8"))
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


def resolve_actions(args):
    """slim 启用集 = 提名(Assets.HERO_ACTIONS) ∩ 候选 accepted − --withdraw。"""
    nominated = nominated_actions()
    if args.candidate is not None:
        cand = json.loads(args.candidate.read_text(encoding="utf8"))
        accepted = set(cand["accepted"])
        unknown = accepted - set(nominated)
        if unknown:
            raise SystemExit(
                f"candidate accepts non-nominated actions {sorted(unknown)}; "
                "integration session must update Assets.HERO_ACTIONS first")
    else:
        accepted = set(nominated)
    actions = [a for a in nominated if a in accepted]
    for w in args.withdraw or ():
        if w not in actions:
            raise SystemExit(f"--withdraw {w}: not an enabled action {actions}")
        actions.remove(w)
    return tuple(actions)


def cmd_check(args):
    if args.variant == "full":
        # full 是不裁剪的对照包：没有可检查的裁剪面，产出报告只会误导。
        print("CHECK: full variant trims nothing; nothing to report")
        return 0
    actions = resolve_actions(args)
    export_dir = args.export or HERO_EXPORT_DEFAULT
    export_json = export_dir / "hero_actions.json"
    if args.approval:
        if args.candidate is None:
            raise SystemExit("--approval requires --candidate")
        from approval import require
        try:
            require(args.approval, actions, export_json, args.candidate)
        except OSError as exc:
            raise SystemExit(f"approval/export file unavailable: {exc}")
    trim, report = compute_trim(actions, export_json)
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


def dual_approval(args):
    from approval import require
    from tang_check import require_trial, read
    from game.assets import Assets
    wk = args.export / "hero_actions.json"
    ts = args.tang / "hero_actions.json"
    require_trial(ts, args.trial)
    if set(read(ts)["actions"]) != set(Assets.BUNDLE_ACTIONS):
        raise ValueError("All Tang actions required")
    approved = require(args.approval, Assets.HERO_ACTIONS, wk, args.candidate)
    return {"wukong": approved, "tangseng": digest(args.trial / "checked.json"),
            "tables": [digest(wk), digest(ts)]}


def prune_bands(manifest, paper, actions, trimmed):
    """Drop only fully trimmed auxiliary clips owned by migrated actions."""
    owned = set()
    for name in actions:
        hero, act = name.split("/")
        info = paper["heroes"][hero]["actions"].get(act, {})
        owned.update(band["path"] for band in (info.get("bands") or {}).values())
    clips = manifest["clips"]
    for name, clip in list(clips.items()):
        if not name.startswith(("wukong/", "tangseng/")):
            continue  # 怪物 clips 由 compute_monster_trim 的保留口径负责
        paths = set(clip["frames"])
        if not paths.intersection(trimmed):
            continue
        if (name in actions or not paths <= trimmed
                or {Path(f).parent.as_posix() for f in paths} != {"sprites/" + name}
                or "sprites/" + name not in owned):
            raise ValueError(f"Trim would break clip {name}")
        del clips[name]


def cmd_build(args):
    variant = args.variant
    if variant not in ("full", "slim"):
        raise SystemExit("unknown variant")
    if bool(args.tang) != bool(args.trial) or (
            args.tang and (variant != "slim"
                           or any(not w.startswith("monster/")
                                  for w in args.withdraw or ()))):
        raise SystemExit("Dual slim requires --tang and --trial; hero withdrawals unsupported")
    if args.effects and (not args.monster_trim or args.withdraw):
        raise SystemExit("--effects requires --monster-trim without withdrawals")
    if args.six and not args.tang:
        raise SystemExit("--six requires dual hero trial")
    if args.monster_trim and (not args.tang or args.six):
        raise SystemExit("--monster-trim requires dual slim without --six")
    withdrawn = tuple(args.withdraw or ())
    hero_withdrawn = tuple(w for w in withdrawn if not w.startswith("monster/"))
    monster_withdrawn = tuple(w for w in withdrawn if w.startswith("monster/"))
    if args.tang and hero_withdrawn:
        raise SystemExit("Dual slim supports monster withdrawals only")
    approval_hash = None
    if variant == "full":
        actions = ()
        export_dir = None
    else:
        if args.export is None or args.candidate is None or args.approval is None:
            raise SystemExit("slim build requires --export --candidate --approval")
        export_dir = args.export
        if args.tang:
            approval_hash = dual_approval(args)
            from game.assets import Assets
            actions = Assets.HERO_ACTIONS + Assets.BUNDLE_ACTIONS
        else:
            actions = resolve_actions(args)
            from approval import require
            approval_hash = require(args.approval, actions,
                                    export_dir / "hero_actions.json", args.candidate)
    version = datetime.now().strftime("%Y%m%d-%H%M%S")
    tag = variant + (("-wd-" + "-".join(w.split("/")[1] for w in withdrawn))
                     if withdrawn else "")
    if args.six:
        tag = "six"
    work = ROOT / "build" / f"hero-{tag}-{version}"
    dist = ROOT / "dist" / work.name
    work.mkdir(parents=True)
    dist.mkdir(parents=True)
    try:
        return _build(args, variant, actions, withdrawn, approval_hash,
                      version, work, dist, export_dir)
    except Exception:
        print(f"BUILD FAILED: partial artifacts remain in {work} and {dist}; "
              "inspect then delete them manually", file=sys.stderr)
        raise


def _build(args, variant, actions, withdrawn, approval_hash,
           version, work, dist, export_dir):
    from approval import require  # 构建后复核审批未漂移（与 cmd_build 前置校验同源）
    monster_withdrawn = tuple(w for w in withdrawn if w.startswith("monster/"))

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
    inventory = None
    production = STASH / "monster-pilot/production/manifest.json"
    if args.six:
        from tools.monster_bundle import inspect_manifest, stage_six
        inventory = inspect_manifest(production, STASH)
        config = stage_six(inventory, STASH, payload)
    elif args.monster_trim:
        from tools.monster_bundle import (compute_monster_trim, inspect_manifest,
                                          stage_all)
        inventory = inspect_manifest(production, STASH)
        config = stage_all(inventory, STASH, payload, monster_withdrawn)
    else:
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
    trim_rel = set()
    if variant != "full":
        if args.tang:
            export_json = export_dir / "hero_actions.json"
            shutil.copytree(args.trial / "bundle", payload / "hero")
            tables = [digest(payload / "hero" / h / "hero_actions.json")
                      for h in ("wukong", "tangseng")]
            if tables != approval_hash["tables"]:
                raise ValueError("Packaged tables differ from approved exports")
            trim, report = compute_trim(actions, export_json)
            compute_trim(actions, args.tang / "hero_actions.json")
        else:
            export_json = export_dir / "hero_actions.json"
            shutil.copytree(export_dir / "attachments",
                            payload / "hero" / "attachments")
            export = json.loads(export_json.read_text(encoding="utf8"))
            export["actions"] = {name: export["actions"][name] for name in actions}
            (payload / "hero" / "hero_actions.json").write_text(
                json.dumps(export, ensure_ascii=False), encoding="utf8")
            trim, report = compute_trim(actions, export_json)
        # trim 为仓库根相对路径（assets/...）；assets 拷贝树内为去前缀路径。
        trim_rel = {p[len("assets/"):] if p.startswith("assets/") else p
                    for p in trim}
        manifest = load_manifest()
        for action in actions:
            entry = manifest["clips"][action]
            entry.update(logical_frames=len(entry["frames"]), frames=[],
                         renderer="skeletal")
        prune_bands(manifest, load_paperdoll(), actions, trim_rel)
        monster_index = None
        if args.monster_trim:
            from tools.monster_bundle import compute_monster_trim
            enabled = {k for k, v in inventory["actions"].items()
                       if v["status"] == "accepted"}
            m_trim, m_retained, m_report = compute_monster_trim(
                inventory, enabled, monster_withdrawn)
            trim_rel |= m_trim
            for name in enabled:
                if name in monster_withdrawn:
                    continue  # 撤回动作保留 PNG（恢复旧图，其余不动）
                entry = manifest["clips"][name]
                entry.update(logical_frames=len(entry["frames"]), frames=[],
                             renderer="skeletal")
            monster_index = sorted(set(config["rigs"][i]["clip"]
                                       for i in range(len(config["rigs"]))))
            m_report["png_frames"] = {
                k: v["frames"] for k, v in manifest["clips"].items()
                if k.startswith("monster/") and k not in monster_index
            }
            m_report["retained_count"] = len(m_retained)
            m_report["logical"] = {name: manifest["clips"][name]["logical_frames"]
                                   for name in enabled
                                   if name not in monster_withdrawn}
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

    entry = "heroes.json" if args.tang else "hero_actions.json"
    meta = {"dual": bool(args.tang), "variant": variant, "version": version, "approval_sha256": approval_hash,
            "actions": list(actions), "withdrawn": list(withdrawn), "trim": trim,
            "export_sha256": (digest(export_json) if variant != "full" else None),
            "candidate_sha256": (digest(args.candidate) if variant != "full"
                                 and args.candidate else None),
            "hero_export_sha256": (digest(payload / "hero" / entry)
                                   if variant != "full" else None),
            "git": subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                  capture_output=True, text=True).stdout.strip()}
    if args.six:
        meta["monster_trial"] = [entry["clip"] for entry in config["rigs"]]
        meta["monster_inventory"] = inventory["fingerprint"]
    if args.monster_trim:
        meta["monster_index"] = monster_index
        meta["monster_trim"] = m_report
        meta["monster_inventory"] = inventory["fingerprint"]
    meta["dirty"] = bool(subprocess.run(
        ["git", "status", "--porcelain"], cwd=ROOT,
        capture_output=True, text=True).stdout.strip())
    if args.effects:
        sys.path.insert(0, str(ROOT))
        from tools.effect_bundle import stage_effects
        meta["effects"] = stage_effects(STASH / "jobs", payload / "effects")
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
    if variant != "full":
        sys.path.insert(0, str(ROOT))
        from game.hero_release import validate, validate_monster
        validate(work, actions)
        validate_monster(work)
        for clip in manifest["clips"].values():
            for frame in clip["frames"]:
                if not (assets / frame).is_file():
                    raise ValueError(f"Missing staged frame {frame}")
    subprocess.run(cmd + ["main.py"], cwd=ROOT, check=True)
    app = dist / NAME
    if variant != "full":
        if args.tang:
            if dual_approval(args) != approval_hash:
                raise ValueError("Dual approval changed during build")
        elif require(args.approval, actions, export_dir / "hero_actions.json",
                   args.candidate) != approval_hash:
            raise ValueError("Approval changed during build")
        sys.path.insert(0, str(ROOT))
        from game.hero_release import validate, validate_monster
        validate(app, actions)
        validate_monster(app)
        if args.six and inspect_manifest(production, STASH) != inventory:
            raise ValueError("Monster inputs changed during build")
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
    p.add_argument("--six", action="store_true", help="P8 six-monster-action trial, retain PNGs")
    p.add_argument("--effects", action="store_true",
                   help="Bundle all approved Tang effects with legacy fallback")
    p.add_argument("--monster-trim", action="store_true",
                   help="P8.4 slim candidate: all approved monster rigs + trim their PNGs")
    p.add_argument("--tang", type=Path, help="Tang source build for dual slim")
    p.add_argument("--trial", type=Path, help="Tang check directory containing bundle")
    p.add_argument("--variant", default="slim")
    p.add_argument("--export", type=Path,
                   help="candidate-side export dir (hero_actions.json + attachments/)")
    p.add_argument("--candidate", type=Path,
                   help="candidate manifest json (candidates.py output)")
    p.add_argument("--approval", type=Path, help="Required fidelity audit for slim builds")
    p.add_argument("--withdraw", action="append", metavar="HERO/ACTION",
                   help="rebuild with this action withdrawn (repeatable)")
    p.add_argument("--out", type=Path,
                   default=STASH / "jobs" / "hero-runtime-p4-20261213-04" / "build")
    args = p.parse_args()
    # --out 仅承载 check 模式的裁剪报告（迭代覆写语义）；build 的真实产出
    # 是 build/、dist/ 下按时间戳新建的目录（同秒冲突 fail-closed）。
    if args.mode == "check":
        args.out.mkdir(parents=True, exist_ok=True)
    if args.mode == "check" and (args.tang or args.trial or args.six):
        p.error("Dual options require build")
    return cmd_check(args) if args.mode == "check" else cmd_build(args)


if __name__ == "__main__":
    raise SystemExit(main())
