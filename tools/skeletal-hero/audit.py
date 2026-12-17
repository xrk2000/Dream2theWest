"""Compare actual battle draws and UI surfaces against complete SWF poses.

P5.0.3/0.5: --actions selects the audited subset; --export/--candidate point
at the candidate side (no fixed P4 paths); the effective appearance set is
derived from item equip rules and must match the master config matrix.
"""
import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

from approval import expected, fingerprints, read, validate_rows
from reference import DEFAULT_CONFIG, MASTER, PARTS, Movie, pose, sha, load_actions
import numpy as np
import pygame as pg
from game.backpack import build_preview_surface
from game.skeletal_hero import SkeletalHeroRegistry
from game.items import ITEMS, appearance_id, can_equip
from tools.swf_rig.render import Track


def rule_appearances(hero="wukong"):
    """Effective cloth/weapon appearance ids from item equip rules (P5.0.5).
    appearance_id(None) = bare hands: id 1 in both slots."""
    bare = appearance_id(None)
    cloth = {bare} | {appearance_id(i) for i in ITEMS
                      if i["slot"] == "zbfj" and can_equip(i, hero)}
    weapon = {bare} | {appearance_id(i) for i in ITEMS
                       if i["slot"] == "zbwq" and can_equip(i, hero)}
    return cloth, weapon


def source_order(nodes, c, w):
    for node in nodes:
        sid = node.item.symbol
        if sid in PARTS:
            if node.children:
                yield f"cloth/{PARTS[sid]}/{c}"
        elif sid == 177:
            yield f"weapon/{w}"
            if w == 8:
                yield from sparks(node.children)
        elif node.frame is None:
            yield f"body/{sid}"
        else:
            yield from source_order(node.children,c,w)


def sparks(nodes):
    for n in nodes:
        if n.item.symbol == 174 and n.children:
            yield f"spark/{n.frame}"
        else:
            yield from sparks(n.children)


def actual(layer):
    k = layer.art_key.split("/")
    if k[0] == "weapon8":
        return "weapon/8" if k[1] == "170" else "spark/"+k[2]
    return "/".join(k[:2]) if k[0]=="body" else layer.art_key


def blank():
    return pg.Surface((240,260), pg.SRCALPHA)


def pixels(surface):
    return np.frombuffer(pg.image.tobytes(surface.premul_alpha(),"RGBA"),np.uint8).reshape(-1,4)


def compare(key, ref, drawn, order, got):
    errors = []
    if order != got:
        errors.append("layers")
    # 单侧空 = 真缺陷（母带有内容运行时没画，或反向），fail-closed；
    # 双侧空 = 真负例（hit10 f3-70 母带身体 clip 本来就空），如实通过。
    ref_empty = not ref.get_bounding_rect()
    drawn_empty = not drawn.get_bounding_rect()
    if ref_empty != drawn_empty:
        errors.append("empty")
    a,b = pixels(ref),pixels(drawn)
    delta = np.abs(a.astype(np.int16)-b).max(axis=1)
    union = np.count_nonzero((a[:,3]>0)|(b[:,3]>0))
    intersection = np.count_nonzero((a[:,3]>0)&(b[:,3]>0))
    if intersection < 0.75 * union:
        errors.append("silhouette")
    row = dict(key=key,over32=int((delta>32).sum()),errors=errors,
               source_sha256=hashlib.sha256(a).hexdigest(),
               draw_sha256=hashlib.sha256(b).hexdigest())
    if order != got:
        row.update(expected=order,actual=got)
    return row


def inspect(ref, registry, actions, cfg, all_actions):
    movie = Movie(MASTER.read_bytes())
    hero = actions[0].split("/")[0]
    outer = movie.timeline(movie.classes[cfg["heroes"][hero]["outer_class"]])
    index = read(ref/"index.json")
    files = {p.relative_to(ref).as_posix():sha(p) for p in (ref/"render").rglob("*.png")}
    if files != index["files"]:
        raise ValueError("Reference images changed")
    assets = SimpleNamespace(hero_entry=registry.get)
    previews = {name: cfg["heroes"][name.split("/")[0]]["actions"]
                .get(name.split("/")[1], {}).get("preview_frames")
                for name in actions}
    crops = {name: cfg["heroes"][name.split("/")[0]]["actions"]
             .get(name.split("/")[1], {}).get("preview_crop")
             for name in actions}
    for r in index["rows"]:
        a,c,w = r["action"],r["cloth"],r["weapon"]
        name = a
        if name not in actions:
            continue
        count,_,_,fx,fy = all_actions[name]
        body, = [o for o in outer.frames[outer.labels[name.split("/")[1]]-1] if o.name=="body"]
        entry = registry.get(name)
        # 母带层序含 0×0 空体部件（如 hit1 body/204）；运行时 sample 按既定契约
        # 跳过空帧（test_wait_layer_counts 钉住「空帧跳过」）。层序比对前从母带
        # expected 侧剔除导出中为空（size [0,0] 或 png None）的 body 叶，使两侧
        # 口径对齐。仅剔除空件；非空叶缺失仍如实报 layers。
        empty_body = {k.split("/")[1] for k, m in entry.attach.items()
                      if k.startswith("body/")
                      and (m.get("size") == [0, 0] or m.get("png") is None)}
        track = Track(ref,r["sid"],r["seq"])
        for f,num in enumerate(r["seq"],1):
            # 母带空帧（hit10 f3-70：身体 clip 本来就空）无渲染 still，
            # seq 记 None → 参考侧合成空白画布，与运行时空绘制比对。
            src = pg.image.load(str(track.paths[num])) if num is not None else None
            tree = pose(movie,body.symbol,f,f-1,c,w,[])
            order = [o for o in source_order(tree,c,w)
                     if not (o.startswith("body/")
                             and o.split("/")[1] in empty_body)]
            got = [actual(l) for l in entry.sample(f,c,w)[1]]
            for side in (1,-1):
                ref_canvas,drawn = blank(),blank()
                if src is not None:
                    image = src if side==1 else pg.transform.flip(src,True,False)
                    x = track.origin[0]+fx
                    if side==-1:
                        x = src.get_width()-x
                    ref_canvas.blit(image,(round(120-x),round(190-track.origin[1]-fy)))
                registry.draw(name,f,c,w,drawn,120,190,side)
                key = (name,c,w,f,side,"battle")
                result = compare(key,ref_canvas,drawn,order,got)
                if side == 1:
                    mirror = pg.transform.flip(drawn,True,False)
                else:
                    # 镜像自检容忍 ±1px 水平取整错位。半像素/非整数脚点坐标
                    # 配合奇数画布宽会让 pygame 整数 blit 在 flip(right) 与
                    # left 之间产生 1px 水平错位（compose 层已逐像素保证
                    # flip(compose(1))==compose(-1)，mirror 本应恒为 0；P5.1
                    # 的 wait/walk/jump2/hurt 及 P5.2 的 run 实测 mirror=0）。
                    # 取 dx∈{-1,0,1} 平移的最小 over32；真实不对称（朝向变换
                    # 错误、装备左右装反）差异远超 1px，仍会被捕获。
                    best = compare(key,mirror,drawn,order,got)["over32"]
                    for dx in (-1,1):
                        shifted = pg.Surface(mirror.get_size(),pg.SRCALPHA)
                        shifted.blit(mirror,(dx,0))
                        best = min(best,compare(key,shifted,drawn,order,got)["over32"])
                    result["mirror"] = best
                yield result
                pv = previews[name]
                if pv and side==-1 and f<=pv:
                    # Independent UI crop from the config (P0 layout screen
                    # coordinates minus panel origin).
                    cx, cy, cw, ch = crops[name]
                    crop = pg.Rect(cx, cy, cw, ch)
                    reference = blank()
                    reference.blit(ref_canvas,crop.topleft,crop)
                    preview = build_preview_surface(assets,name.split("/")[0],f-1,c,w)
                    row = compare((*key[:-1],"preview"),reference,preview,order,got)
                    if not crop.contains(preview.get_bounding_rect()):
                        row["errors"].append("crop")
                    yield row


def run(ref,out,actions=None,export=None,candidate=None,config=DEFAULT_CONFIG):
    out.mkdir(parents=True)
    pg.display.init()
    if export is not None and export.is_dir():
        export = export/"hero_actions.json"
    if not actions:
        actions = sorted(load_actions(config)[0])
    all_actions, cfg = load_actions(config, actions)
    cloth, weapon = rule_appearances(actions[0].split("/")[0])
    # 默认口径守卫：--actions 缺省时全集可能超出默认导出（如 P1A 存档
    # 不含后续新增动作）——明确报错提示传 --export/--actions，而非裸 KeyError。
    export_actions = set(read(export).get("actions", {}))
    missing = [a for a in actions if a not in export_actions]
    if missing:
        raise SystemExit(f"actions {missing} not in export {export}; "
                         "pass --export (merged export) or --actions (subset)")
    want_cloth = set(range(1, cfg["appearances"]["cloth"][1]+1))
    want_weapon = set(range(1, cfg["appearances"]["weapon"][1]+1))
    if (cloth != want_cloth or weapon != want_weapon):
        raise ValueError(
            f"Appearance rules changed: derived cloth={sorted(cloth)} "
            f"weapon={sorted(weapon)} vs config {sorted(want_cloth)}/{sorted(want_weapon)}; "
            "update reference_config.json and regenerate references")
    inputs = fingerprints(actions,export,candidate,ref,config)
    registry = SkeletalHeroRegistry(export)
    rows = list(inspect(ref, registry, actions, cfg, all_actions))
    if inputs != fingerprints(actions,export,candidate,ref,config):
        raise ValueError("Audit inputs changed")
    groups = defaultdict(list)
    for row in rows:
        name,c,w,f,side,scene = row["key"]
        groups[name,c,w,side,scene].append(row)
    for group in groups.values():
        if sum(r.get("mirror",0) for r in group)>8:
            for r in group:
                r["errors"].append("mirror")
        if sum(r["over32"] for r in group)>2000*len(group):
            for r in group:
                r["errors"].append("review_over32")
    results = out/"rows.json"
    results.write_text(json.dumps(rows),encoding="utf8")
    accepted = []
    for name in actions:
        try:
            validate_rows(rows,[name])
            accepted.append(name)
        except ValueError as e:
            print(e)
    report = dict(schema=1,accepted=accepted,reference=str(ref),inputs=inputs,
                  results_sha256=sha(results),count=len(rows),
                  actions=actions,
                  errors=Counter(e for r in rows for e in r["errors"]))
    (out/"audit.json").write_text(json.dumps(report,indent=2),encoding="utf8")
    print(len(rows),accepted,report["errors"])
    return int(len(accepted)!=len(actions))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("ref", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--actions", help="comma-separated hero/action subset (default: all in config)")
    ap.add_argument("--export", type=Path, default=None)
    ap.add_argument("--candidate", type=Path, default=None,
                    help="candidate manifest; omitted -> bootstrap audit (nomination "
                         "is enforced later by build_release --approval)")
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = ap.parse_args(argv)
    from approval import EXPORT
    actions = args.actions.split(",") if args.actions else None
    sys.exit(run(args.ref.resolve(), args.out.resolve(), actions,
                 args.export or EXPORT, args.candidate, args.config))


if __name__ == "__main__":
    main()
