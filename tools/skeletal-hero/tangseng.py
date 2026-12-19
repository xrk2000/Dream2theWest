"""Role2 SWF inventory, independent reference poses and multi-action exporter.

P7.A 起支持多动作导出（--actions jump3,jump1,...）：附件表按
part/symbol/appearance/内容签名 跨动作共享去重；顶层且世界矩阵恒定的部件
沿用 P6.4 jump1 的 A 方案（局部矩阵烘入附件、world 只携带平移，逐字节同
键序同格式）；wrapper 内或运动中的部件走 B 方案（静止位姿栅格 + 全量
world 矩阵，key 加 /rest 后缀，运行时按矩阵放置，零运行时改动）。
同步规则全部来自 paperdoll 的 sync 字段，不按符号硬编码。
"""
import argparse
import json
from dataclasses import replace
from itertools import product
from pathlib import Path

from reference import MASTER, ROOT, Movie, sha, source_hashes
from tools.swf_rig.movie import Matrix
from tools.swf_rig.scene import Node, resolve
from tools.swf_rig.hero_export import render_art, static_sig
from game.items import ITEMS, appearance_id, can_equip

HERO = "tangseng"
PAPER = ROOT / "data/paperdoll.json"
CLIPS = ROOT / "assets/manifest.json"


def save(path, value):
    with path.open("x", encoding="utf8") as fp:
        json.dump(value, fp, ensure_ascii=False, indent=1)


def layer_map(movie, sid, frame, slots):
    """Locate equipment by depth even under the rotating hit4/jump2 wrappers."""
    nodes = resolve(movie,sid,frame,{})
    prefix = ""
    siblings = []
    wanted = {s[0] for s in slots}
    while not wanted.issubset({n.item.depth for n in nodes}):
        matches = [n for n in nodes if wanted.issubset({x.item.depth for x in n.children})]
        if len(matches)!=1:
            raise ValueError((sid,frame,wanted))
        wrapper = matches[0]
        siblings.extend([prefix+str(n.item.depth),n.item.symbol] for n in nodes if n is not wrapper)
        prefix += str(wrapper.item.depth)+"/"
        nodes = wrapper.children
    depths = {n.item.depth:n.item for n in nodes}
    layers = []
    for depth, part, *_ in slots:
        if depth not in depths:
            raise ValueError((sid,frame,depth,part,prefix,list(depths)))
        obj = depths[depth]
        if ((part=="weapon1" and obj.symbol!=723)
                or (part.startswith("cloth") and part!=f"cloth{obj.symbol}")
                or (part.startswith("bodyEquip") and obj.name!="bodyEquip")):
            raise ValueError((sid,frame,depth,part,obj.symbol))
        layers.append([prefix+str(depth),part,obj.symbol])
    return dict(slots=layers,outer=siblings,body=[
        [prefix+str(d),o.symbol,sum(depth<d for depth,*_ in slots)]
        for d,o in depths.items() if d not in {s[0] for s in slots}])


def inventory(movie, out):
    outer = movie.timeline(movie.classes["export.hero.Role2"])
    raw = json.loads(PAPER.read_bytes())
    doll = raw["heroes"][HERO]
    clips = json.loads(CLIPS.read_bytes())["clips"]
    actions, bands = {}, {}
    for name, a in doll["actions"].items():
        label = outer.labels[name]
        body, = [obj for obj in outer.frames[label-1] if obj.name == "body"]
        timeline = movie.timeline(body.symbol)
        clip = clips[HERO+"/"+name]
        count = len(timeline.frames)
        if count != a["frames"] or count != len(clip["frames"]):
            raise ValueError(name)
        actions[name] = dict(label=label, sprite=body.symbol, frames=count,
                             feet=[-body.matrix.x, raw["feet_offset"]-body.matrix.y],
                             anchor=[clip["anchor_x"], clip["anchor_y"]],
                             loop=name=="jump1" or clip["loop"])
        bands[name] = dict(bands=a["bands"], frames=[
            layer_map(movie,body.symbol,f,row) for f,row in enumerate(a["layers"],1)])
    slots, excluded = {}, {}
    for slot in ("zbfj", "zbwq"):
        by_id = {1:["default"]}
        for item in ITEMS:
            if item["slot"] == slot and can_equip(item,HERO):
                by_id.setdefault(appearance_id(item),[]).append(item["fill"])
        slots[slot] = by_id
        excluded[slot] = [item["fill"] for item in ITEMS
                          if item["slot"]==slot and not can_equip(item,HERO)]
    combos = list(product(sorted(slots["zbfj"]), sorted(slots["zbwq"])))
    inputs = {path.name:sha(path) for path in (MASTER,PAPER,CLIPS,ROOT/"data/items.json")}
    save(out/"actions.json", dict(inputs=inputs, actions=actions))
    save(out/"bands.json", bands)
    save(out/"appearances.json", dict(slots=slots, combos=combos, excluded_class=excluded))
    print(len(actions),sum(a["frames"] for a in actions.values()),
          sum(len(a["bands"]) for a in bands.values()),len(combos),flush=True)
    return actions, combos, doll


def sync_index(sync, value):
    """paperdoll 同步规则 → 容器内部帧；None = 该外观下此件不可见。"""
    if sync is None:
        return 0
    kind = sync["kind"]
    if kind == "direct":
        return value
    if kind == "window":
        return value-sync["offset"] if value >= sync["min"] else None
    if kind == "hidden_above":
        return None if value > sync["max"] else value-sync.get("offset", 0)
    raise ValueError(kind)


def freeze_ok(movie, sid2, idx):
    """容器时间线越界 = paperdoll 对该外观无设计（如 cloth903/987 的 c=6，
    旧纸娃娃从未绘制 hit4/hit5）：按不可见处理（与 755 空帧同口径），
    参照与导出两侧一致，缺口逐例留证。"""
    return 1 <= idx <= len(movie.timeline(sid2).frames)


def pose_level(movie, sid, frame, paths, excluded, layer_defs, c, w, base=0,
               path=""):
    """母带侧位姿树：映射槽位容器按 sync 冻结（额外量与 P6.4 逐点一致），
    通向槽位的未映射动画 clip 作为运动 wrapper 递归下降（循环时钟），
    layer_map 判定的外层特效 clip（如 hit4 的 roundMc 法阵，game fx 系统管）
    整体排除并留证，其余未知 39 clip fail-closed。"""
    out = []
    for obj in movie.timeline(sid).frames[frame-1]:
        sid2 = obj.symbol
        full = f"{path}/{obj.depth}" if path else str(obj.depth)
        if movie.defs[sid2][0] != 39:
            out.append(Node(obj, None))
            continue
        part = paths.get(full)
        sync = layer_defs[part]["sync"] if part else None
        if part is not None and sync is not None:
            value = w if sync["var"] == "weapon" else c
            idx = sync_index(sync, value)
            if idx is None or not freeze_ok(movie, sid2, idx):
                continue
            children = resolve(movie, sid2, idx, {}, extra=frame-obj.born+base)
            out.append(Node(obj, idx, children))
            continue
        if full in excluded:
            continue
        n = len(movie.timeline(sid2).frames)
        age = frame-obj.born+base
        sub = 1+(age % n)
        if any(q.startswith(full+"/") for q in paths):
            children = pose_level(movie, sid2, sub, paths, excluded, layer_defs,
                                  c, w, age, full)
            out.append(Node(obj, sub, children))
            continue
        if part is not None:  # 已知 body 39 clip：整件栅格（自然帧）
            children = resolve(movie, sid2, sub, {})
            out.append(Node(obj, sub, children))
            continue
        raise ValueError(f"unknown animated clip {full} sym={sid2} f{frame}")
    return out


def source_pose(movie, sid, f, c, w, doll_row, layer_defs):
    """母带参考位姿（独立于候选图与候选时钟）。返回 (顶层节点元组,
    layer_map 结果)。jump1 无 wrapper 无特效，行为与 P6.4 逐点一致。"""
    lm = layer_map(movie, sid, f, doll_row)
    paths = {p: part for p, part, _sym in lm["slots"]}
    paths.update({p: None for p, _sym, _n in lm["body"]})
    excluded = {p for p, _sym in lm["outer"]}
    return tuple(pose_level(movie, sid, f, paths, excluded, layer_defs, c, w)), lm


def flatten(nodes, parent=None, path=""):
    """(全路径, 节点, 合成世界矩阵) 前序遍历（= SWF 深度绘制序）。"""
    if parent is None:
        parent = Matrix()
    out = []
    for nd in nodes:
        obj = nd.item
        key = f"{path}/{obj.depth}" if path else str(obj.depth)
        world = parent @ obj.matrix
        out.append((key, nd, world))
        out.extend(flatten(nd.children, world, key))
    return out


def slot_values(sync, combos):
    return sorted({cw[0] if sync["var"] == "cloth" else cw[1] for cw in combos})


def emit_tree(movie, sid, f, nodes, slot_of, layer_defs, combos, art, entries,
              worlds, name, sharing, a_ok, excluded=(), path="", parent=None):
    """前序深度优先：映射槽位按外观值展开（值内联，次序与 P6.4 一致）；
    通向槽位的未映射动画 clip 按 wrapper 下降；layer_map 外层特效 clip
    （roundMc 等，game fx 系统管）整体排除；其余整件栅格化为 body。
    A 方案仅限：顶层路径 + 合成世界矩阵恒定 + part/symbol 单路径（跨动作
    矩阵不一致时键加后缀命名空间）；动作内真运动部件走 B 方案。"""
    if parent is None:
        parent = Matrix()
    slot_paths, body_paths = sharing
    for nd in nodes:
        obj = nd.item
        key = f"{path}/{obj.depth}" if path else str(obj.depth)
        world = parent @ obj.matrix
        if key in excluded:
            continue
        if key in slot_of:
            part, csym = slot_of[key]
            sync = layer_defs[part]["sync"] if part in layer_defs else None
            if sync is None:
                raise ValueError(f"{name} f{f} {key}: mapped slot without sync")
            static = ("/" not in key and path_static(worlds, key)
                      and len(slot_paths.get(part, ())) == 1)
            xmat = not a_ok.get((part, obj.symbol), True)
            # Role2 loop actions hold a small set of rotated/sheared costume
            # poses (wait 身呼吸、walk/run 四肢摆动)。Rasterize each repeated
            # vector bind once instead of rotating an already rasterized
            # texture. Keep translation and slot selection live. 按动作显式
            # 加入（P7.B1 wait、P7.B2 walk、P7.B3 run）：无条件泛化会改写
            # 已验收动作（如 jump1 恒定矩阵槽位）的产物键，违反不动已验收
            # 产物铁律；新动作加入时须自带行存零回退门。
            if (name in ("wait", "walk", "run") and not path and sync["var"] == "cloth"
                    and world.values()[:4] != Matrix().values()[:4]
                    and sum(m == world for m in worlds[key].values()) >= 2):
                static = True
                xmat = True
            for v in slot_values(sync, combos):
                idx = sync_index(sync, v)
                if idx is None or not freeze_ok(movie, csym, idx):
                    continue
                clocks = {f"{key}@{csym}": dict(mode="freeze", offset=idx-1,
                                                free_children=True)}
                node = node_at(flatten(resolve(movie, sid, f, clocks)), key)
                if idx and not node.children:
                    continue
                art_key, bind, e_world = emit_part(art, name, f, node, world,
                                                   part, obj.symbol, v, static,
                                                   xmat)
                entries.append(dict(role="part", path=key, symbol=obj.symbol,
                                    part=part, slot=sync["var"], value=v,
                                    art=art_key, inner=idx,
                                    **({"bind": bind} if bind else {}),
                                    world=e_world))
            continue
        if movie.defs[obj.symbol][0] == 39 and any(
                q.startswith(key+"/") for q in slot_of):
            emit_tree(movie, sid, f, nd.children, slot_of, layer_defs, combos,
                      art, entries, worlds, name, sharing, a_ok, excluded,
                      key, world)
            continue
        if movie.defs[obj.symbol][0] == 39:
            raise ValueError(f"{name} f{f} {key}: unknown animated clip sym={obj.symbol}")
        static = ("/" not in key and path_static(worlds, key)
                  and len(body_paths.get(obj.symbol, ())) == 1)
        xmat = not a_ok.get(("body", obj.symbol), True)
        art_key, bind, e_world = emit_part(art, name, f, nd, world,
                                           "body", obj.symbol, 0, static, xmat)
        entries.append(dict(role="part", path=key, symbol=obj.symbol,
                            part=None, slot=None, value=0, art=art_key,
                            inner=None,
                            **({"bind": bind} if bind else {}),
                            world=e_world))


def node_at(flat, path):
    node, = [nd for p, nd, _w in flat if p == path]
    return node


def path_static(worlds, key):
    seen = worlds.get(key, {})
    first = next(iter(seen.values()), None)
    if first is None:
        return True
    return all(m.values() == first.values() for m in seen.values())


def emit_part(art, name, f, node, world, part, symbol, v, static, xmat=False):
    """栅格化部件进共享附件表，返回 (art_key, bind|None, world 条目)。
    A 方案（顶层且世界矩阵恒定）：局部矩阵平移拆出烘入附件，world 只携带
    合成平移，bind 留痕（P6.4 jump1 逐字节同格式）；跨动作矩阵不一致时键加
    矩阵派生后缀（各自保真、内容相同才共享）。B 方案（仅动作内真运动）：
    静止位姿栅格（key 加 /rest 后缀），world 携带全量合成矩阵，旋转由运行时
    重采样，逐行 over32 留证。"""
    obj = node.item
    m = obj.matrix
    if static:
        tx, ty = round(m.x), round(m.y)
        local = replace(node, item=replace(obj, matrix=replace(m, x=m.x-tx, y=m.y-ty)))
        sig = static_sig(local)
        key = f"{part}/{symbol}/{v}/{sig}"
        if xmat:
            key += "@m" + ",".join(f"{round(val,4)}" for val in (m.a,m.b,m.c,m.d,m.x,m.y))
        prior = art.get(key)
        if prior is not None and prior[2][0].item.matrix != local.item.matrix:
            raise ValueError(f"{key}: moving bind needs local transform")
        art.setdefault(key, (name, f"frame{f}", (local,), symbol))
        return key, [m.a, m.b, m.c, m.d, m.x-tx, m.y-ty], [1.0, 0.0, 0.0, 1.0, tx, ty]
    rest = replace(node, item=replace(obj, matrix=Matrix()))
    key = f"{part}/{symbol}/{v}/{static_sig(rest)}@rest"
    art.setdefault(key, (name, f"frame{f}", (rest,), symbol))
    return key, None, [round(val, 4) for val in world.values()]


def build(movie, out, actions, combos, doll, wanted):
    layer_defs = doll["layers"]
    ref = out/"reference"
    ref.mkdir()
    poses = {}
    for name in wanted:
        spec = actions[name]
        rows = doll["actions"][name]["layers"]
        for f in range(1, spec["frames"]+1):
            for c, w in combos:
                nodes, _lm = source_pose(movie, spec["sprite"], f, c, w,
                                         rows[f-1], layer_defs)
                poses[f"ref-{name}-{f}-{c}-{w}"] = (name, f"frame{f}", nodes,
                                                    spec["sprite"])
    save(ref/"meta.json", render_art(movie, ref, poses))
    save(ref/"binding.json", dict(master=sha(MASTER), generator=sha(Path(__file__)),
                                  source=source_hashes(), reference=sha(ref/"meta.json")))
    art = {}
    export = {}
    # pass0：每动作路径事实 + 跨动作 A 方案矩阵一致性。同一 (part,symbol)
    # 在多个动作里 A 资格矩阵不全等时（如 weapon1 在 jump1/jump3 位置不同），
    # 键加矩阵派生后缀区分（各自 A 方案保真）；矩阵一致则共享同一附件。
    # B 方案仅用于动作内真运动部件（运行时旋转重采样，残差逐行留证）。
    per = {}
    a_mats = {}
    for name in wanted:
        spec = actions[name]
        sid = spec["sprite"]
        count = spec["frames"]
        doll_rows = doll["actions"][name]["layers"]
        worlds, slot_paths, body_paths = {}, {}, {}
        slots_by_frame, excludeds, slot_local = [], [], {}
        body_local = {}
        for f in range(1, count+1):
            flat = flatten(resolve(movie, sid, f, {}))
            for p, _nd, world in flat:
                worlds.setdefault(p, {})[f] = world
            lm = layer_map(movie, sid, f, doll_rows[f-1])
            slot_of = {p: (part, sym) for p, part, sym in lm["slots"]}
            excludeds.append({p for p, _sym in lm["outer"]})
            slots_by_frame.append(slot_of)
            for p, (part, _sym) in slot_of.items():
                slot_paths.setdefault(part, set()).add(p)
            for p, nd, _w in flat:
                obj = nd.item
                if p in slot_of or p in excludeds[-1]:
                    if p in slot_of:
                        slot_local[p] = obj.matrix
                    continue
                if (not any(q.startswith(p+"/") for q in slot_of)
                        and not any(p.startswith(q+"/") for q in slot_of)):
                    body_paths.setdefault(obj.symbol, set()).add(p)
                    body_local[(obj.symbol, p)] = obj.matrix
        per[name] = (sid, count, worlds, slot_paths, body_paths, slots_by_frame,
                     excludeds)
        for p, (part, sym) in ((p, s) for f in slots_by_frame for p, s in f.items()):
            if ("/" not in p and path_static(worlds, p)
                    and len(slot_paths[part]) == 1):
                a_mats.setdefault((part, sym), set()).add(
                    tuple(slot_local[p].values()))
        for sym, paths in body_paths.items():
            if len(paths) == 1:
                p = next(iter(paths))
                if "/" not in p and path_static(worlds, p):
                    a_mats.setdefault(("body", sym), set()).add(
                        tuple(body_local[(sym, p)].values()))
    a_ok = {k: len(v) == 1 for k, v in a_mats.items()}
    for name in wanted:
        sid, count, worlds, slot_paths, body_paths, slots_by_frame, excludeds = per[name]
        rows = []
        for f in range(1, count+1):
            slot_of = slots_by_frame[f-1]
            entries = []
            emit_tree(movie, sid, f, resolve(movie, sid, f, {}), slot_of,
                      layer_defs, combos, art, entries, worlds, name,
                      (slot_paths, body_paths), a_ok, excludeds[f-1])
            rows.append(dict(frame=f, entries=entries))
        spec = actions[name]
        export[f"tangseng/{name}"] = dict(
            frames=count, loop=spec["loop"], source_facing=-1,
            canvas=[240, 260], anchor=spec["anchor"], game_feet=spec["feet"],
            frames_data=rows, appearances=combos)
    table = render_art(movie, out, art)
    save(out/"hero_actions.json", dict(schema=1, hero=HERO,
        pivots="origin-measured-v1", master=dict(sha256=sha(MASTER)),
        actions=export, attachments=table))
    print("export ok:", len(export), "actions,", len(table), "attachments,",
          sum(len(a["frames_data"]) for a in export.values()), "frame rows")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--actions", default="jump1",
                        help="逗号分隔动作名（默认 jump1 保持 P6.4 口径）")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True)
    movie = Movie(MASTER.read_bytes())
    actions, combos, doll = inventory(movie, out)
    wanted = [a.strip() for a in args.actions.split(",") if a.strip()]
    unknown = [a for a in wanted if a not in actions]
    if unknown:
        raise SystemExit(f"unknown actions {unknown}")
    build(movie, out, actions, combos, doll, wanted)
