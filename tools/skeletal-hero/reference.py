"""Unsplit Wukong reference. No candidate clocks, rig or attachment input.

P5.0.2/0.3: master-side inputs live in reference_config.json (per-hero action
labels, frame counts, independently reviewed feet); actions selectable via
--actions. Only the master SWF and this config are read.
"""
import argparse
import hashlib
import json
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.swf_rig.movie import Movie, Matrix
from tools.swf_rig.scene import Node
from tools.swf_rig.render import Compiler, export

MASTER = ROOT.parent / "zmxy1_swf/母带/角色/已还原/Role_v7.swf"
PARTS = {143:"cloth2", 152:"cloth4", 160:"cloth3", 186:"cloth1"}
DEFAULT_CONFIG = Path(__file__).parent / "reference_config.json"


def load_actions(config_path=DEFAULT_CONFIG, wanted=None):
    """{action: (frames, anchor_x, anchor_y, feet_x, feet_y)} from config."""
    cfg = json.loads(Path(config_path).read_bytes())
    actions = {}
    for hero, hcfg in cfg["heroes"].items():
        for name, info in hcfg["actions"].items():
            actions[f"{hero}/{name}"] = (
                info["frames"], info["anchor"][0], info["anchor"][1],
                info["feet"][0], info["feet"][1])
    if wanted:
        missing = [w for w in wanted if w not in actions]
        if missing:
            raise SystemExit(f"actions not in config: {missing}")
        return {k: actions[k] for k in wanted}, cfg
    return actions, cfg


def config_hashes(cfg, actions):
    if {a.split("/")[0] for a in actions} != {"wukong"}:
        raise ValueError("Only single-hero Wukong audits are supported")
    shared = {k:v for k,v in cfg.items() if k != "heroes"}
    hero = cfg["heroes"]["wukong"]
    common = {k:v for k,v in hero.items() if k != "actions"}
    return {a:hashlib.sha256(json.dumps(
        [shared, common, a, hero["actions"][a.split("/")[1]]],
        sort_keys=True, separators=(",",":")).encode()).hexdigest() for a in actions}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pose(movie, sid, frame, elapsed, cloth, weapon, order):
    result = []
    for obj in movie.timeline(sid).frames[frame-1]:
        if not obj.visible:
            continue
        symbol = obj.symbol
        if movie.defs[symbol][0] != 39:
            result.append(Node(obj, None))
            continue
        age = elapsed - (obj.born-1)
        length = len(movie.timeline(symbol).frames)
        if symbol in PARTS:
            index = cloth
            if movie.timeline(symbol).frames[index-1]:
                order.append("cloth/"+PARTS[symbol]+"/"+str(cloth))
        elif symbol == 177:
            index = weapon
            order.append("weapon/"+str(weapon))
        else:
            index = age % length + 1
        if symbol == 174 and index <= 7:
            order.append("spark/"+str(index))
        # The selected equipment stays fixed while descendants continue playing.
        child_time = index - 1
        if length == 1 or symbol == 177:
            child_time += age
        children = pose(movie, symbol, index, child_time, cloth, weapon, order)
        result.append(Node(obj, index, children))
    return tuple(result)


def generate(out, config_path=DEFAULT_CONFIG, wanted=None):
    actions, cfg = load_actions(config_path, wanted)
    out.mkdir(parents=True)
    movie = Movie(MASTER.read_bytes())
    compiler = Compiler(movie)
    rows = []
    outer_cache = {}
    for action, (count, x, y, _, _) in actions.items():
        hero = action.split("/")[0]
        outer = outer_cache.get(hero)
        if outer is None:
            outer = movie.timeline(
                movie.classes[cfg["heroes"][hero]["outer_class"]])
            outer_cache[hero] = outer
        body, = [o for o in outer.frames[outer.labels[action.split("/")[1]]-1] if o.name == "body"]
        if len(movie.timeline(body.symbol).frames) != count:
            raise ValueError(action)
        root = Matrix(x=x,y=y-45) @ body.matrix
        cloth_n = cfg["appearances"]["cloth"][1]
        weapon_n = cfg["appearances"]["weapon"][1]
        for c in range(1, cloth_n+1):
            for w in range(1, weapon_n+1):
                poses, orders = [], []
                for f in range(1,count+1):
                    order = []
                    nodes = pose(movie, body.symbol, f, f-1, c, w, order)
                    poses.append(tuple(replace(n,item=replace(n.item,matrix=root @ n.item.matrix))
                                       for n in nodes))
                    orders.append(order)
                compiler.track(poses)
                rows.append(dict(action=action,cloth=c,weapon=w,orders=orders))
    swf, tracks = compiler.finish(tuple(cfg["canvas"]), cfg["fps"])
    (out/"poses.swf").write_bytes(swf)
    export(out,tracks)
    for row,(sid,seq) in zip(rows,tracks.items(),strict=True):
        row.update(sid=sid,seq=seq)
    files = {p.relative_to(out).as_posix():sha(p) for p in (out/"render").rglob("*.png")}
    data = dict(master=sha(MASTER), source=source_hashes(), rows=rows, files=files,
                config=str(Path(config_path).resolve()), config_hashes=config_hashes(cfg, actions))
    (out/"index.json").write_text(json.dumps(data),encoding="utf8")
    print(len(rows),len(files))


def source_hashes():
    return {p.name:sha(p) for p in [Path(__file__),*(ROOT/"tools/swf_rig").glob("*.py")]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument("--actions", help="comma-separated hero/action subset")
    args = ap.parse_args(argv)
    wanted = args.actions.split(",") if args.actions else None
    generate(args.out.resolve(), args.config, wanted)


if __name__ == "__main__":
    main()
