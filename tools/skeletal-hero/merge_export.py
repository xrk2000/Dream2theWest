# -*- coding: utf-8 -*-
"""P5.0.4 共享库合并：base(P1A 全量导出) + add(单动作导出) -> 新导出目录。

规则（计划 0.4）：
  - 同键同内容复用（png 缺失视为空内容，source 溯源可不同）；
  - 同键异图（sha/png 不同）或枢轴不同 → 拒绝合并（响亮失败）；
  - 合并前将旧附件表枢轴规范化：P1A 旧表哈希 50e1f735… 命中运行时
    FFDec padding 补偿（pivot+2），合并副本直接烘焙 +2，之后运行时
    改为守卫（见 game/skeletal_hero.py），防止漏补或重复补偿。
输出为新目录（拒绝已存在），含合并 hero_actions.json + 附件 union。
"""
import argparse
import hashlib
import json
import shutil
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent / "spine-animation-stash/perf-deps-mirror"))

LEGACY_TABLE_SHA = ("50e1f735b936b8b335cbaca5ef90cfce49c8a13c33cc83a33dc1b2"
                    "731f09ea56")


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def table_sha(table):
    return hashlib.sha256(
        json.dumps(table, sort_keys=True).encode()).hexdigest()


def content(att):
    """内容可比键：溯源 source 不参与（同一空帧/同图允许来源不同）。"""
    return {k: v for k, v in att.items() if k != "source"}


def _aa_within_tolerance(base_att, add_att, base_dir, add_dir,
                         max_px=8, max_delta=1):
    """FFDec 非确定性容忍：同一 track 内附件渲染受同轨其他附件影响（亚像素/
    抗锯齿），base 与 add 的 body art 不同 → 共享 cloth/weapon 附件出现少量
    抗锯齿偏差。仅当尺寸与枢轴相同、且逐像素差异 <= max_px 个、每通道差
    <= max_delta 时判为抗锯齿偏差（放行，用 base 版本）；否则返回 False。"""
    if base_att.get("size") != add_att.get("size"):
        return False
    if base_att.get("pivot") != add_att.get("pivot"):
        return False
    if not base_att.get("png") or not add_att.get("png"):
        return False
    bp = base_dir / "attachments" / base_att["png"]
    ap = add_dir / "attachments" / add_att["png"]
    if not (bp.is_file() and ap.is_file()):
        return False
    import numpy as np
    import pygame
    if not pygame.display.get_init():
        pygame.display.init()
    if pygame.display.get_surface() is None:
        pygame.display.set_mode((1, 1))

    def _arr(p):
        im = pygame.image.load(str(p))
        a = np.frombuffer(pygame.image.tobytes(im, "RGBA"), np.uint8)
        return a.reshape(im.get_height(), im.get_width(), 4)

    ba, aa = _arr(bp), _arr(ap)
    if ba.shape != aa.shape:
        return False
    diff = (np.abs(ba.astype(int) - aa.astype(int)) > max_delta).any(axis=2)
    px = int(diff.sum())
    if px > max_px:
        return False
    union = int(((ba[:, :, 3] > 0) | (aa[:, :, 3] > 0)).sum())
    # 相对上限：抗锯齿差只出现在边缘，占比极小；绝对上限 8px 对小图
    # （如 2x2 测试图）可能已是全部内容，须按不透明并集占比收紧。
    limit = min(max_px, max(1, int(0.005 * union)))
    return px <= limit


def normalize(table):
    """旧枢轴烘焙 +2（仅当表命中旧补偿哈希）；返回 (新表, 是否规范化)。"""
    h = table_sha(table)
    if h != LEGACY_TABLE_SHA:
        return table, False
    out = {}
    for k, v in table.items():
        v = dict(v)
        if v.get("png"):
            v["pivot"] = [v["pivot"][0] + 2, v["pivot"][1] + 2]
        out[k] = v
    return out, True


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", type=Path, required=True,
                    help="base export dir (P1A archive; read-only)")
    ap.add_argument("--add", type=Path, required=True,
                    help="solo export dir to merge in")
    ap.add_argument("--out", type=Path, required=True,
                    help="new merged export dir (must not exist)")
    args = ap.parse_args(argv)
    out = args.out
    if out.exists():
        raise SystemExit(f"Refusing existing output dir {out}")
    base_json = args.base / "hero_actions.json"
    add_json = args.add / "hero_actions.json"
    base = json.loads(base_json.read_bytes())
    add = json.loads(add_json.read_bytes())

    for field in ("schema",):
        if base.get(field) != add.get(field):
            raise SystemExit(f"schema mismatch: {base.get(field)} vs {add.get(field)}")
    if base["master"]["sha256"] != add["master"]["sha256"]:
        raise SystemExit("master sha mismatch between exports")

    overlap_new = set(base["actions"]) & set(add["actions"])
    if overlap_new:
        raise SystemExit(f"action collision: {sorted(overlap_new)}")

    base_table, normalized = normalize(base["attachments"])
    merged = dict(base_table)
    clashes = []
    aa_tolerated = []
    for k, v in add["attachments"].items():
        if k not in merged:
            merged[k] = v
            continue
        if content(merged[k]) != content(v):
            if _aa_within_tolerance(merged[k], v, args.base, args.add):
                aa_tolerated.append(k)  # 抗锯齿偏差；保留 base 版本
                continue
            clashes.append((k, v))
    if aa_tolerated:
        print(f"AA-tolerated (base version kept): {aa_tolerated}")
    if clashes:
        for k, v in clashes:
            print("CLASH", k)
            print("  base:", json.dumps(content(merged[k]), ensure_ascii=False))
            print("  add :", json.dumps(content(v), ensure_ascii=False))
        raise SystemExit(f"{len(clashes)} attachment clash(es); merge refused")

    export = dict(base)
    export["attachments"] = merged
    export["actions"] = {**base["actions"], **add["actions"]}
    export["date"] = date.today().isoformat()
    # 枢轴溯源戳（运行时三分支依据）：base 旧表已烘焙 +2，add 为实测值。
    export["pivots"] = "origin-measured-v1"
    export["merged_from"] = {"base": str(base_json.resolve()),
                             "base_sha256": sha(base_json),
                             "add": str(add_json.resolve()),
                             "add_sha256": sha(add_json),
                             "pivots_normalized": normalized,
                             "normalized_table_sha256": table_sha(merged)}
    swf_rig = ROOT / "tools/swf_rig"
    export["tooling"] = {name: sha(swf_rig / name) for name in
                         ("movie.py", "scene.py", "render.py", "hero_export.py")}
    # 反向索引（依赖绑定：附件键 -> 动作/帧/路径）
    index = {}
    for action, adata in export["actions"].items():
        for frame in adata["frames_data"]:
            for entry in frame["entries"]:
                art = entry.get("art")
                if art:
                    index.setdefault(art, []).append(
                        f"{action}:f{frame['frame']}:{entry['path']}")
    export["refs"] = {k: sorted(v) for k, v in sorted(index.items())}

    out.mkdir(parents=True)
    att_dir = out / "attachments"
    att_dir.mkdir()
    for k, v in merged.items():
        if v.get("png"):
            src = ((args.base if k in base["attachments"] else args.add)
                   / "attachments" / v["png"])
            shutil.copy2(src, att_dir / v["png"])
    # 先校验后落盘 hero_actions.json：校验失败时输出目录只含附件副本，
    # 不产生"半成品导出"（重跑被拒绝已存在目录前需手工清理的残留更少）。
    from tools.swf_rig.hero_export import validate
    problems = validate(export, out)
    if problems:
        for p in problems:
            print("PROBLEM:", p)
        raise SystemExit("merged export failed validation")
    (out / "hero_actions.json").write_text(
        json.dumps(export, ensure_ascii=False), encoding="utf8")
    print(f"merged: {len(export['actions'])} actions, "
          f"{len(merged)} attachments, pivots_normalized={normalized}")
    print("table sha (normalized):", table_sha(merged)[:16])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
