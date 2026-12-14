"""Unsplit Wukong reference. No candidate clocks, rig or attachment input."""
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
# P0 source frame counts, anchors and independently reviewed game registration.
ACTIONS = {"wait": (100,40.5,135.2,42.22,142), "jump2": (10,52,100,47.15,86.85),
           "hurt": (15,29.9,76.4,32.95,86)}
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


def generate(out):
    out.mkdir(parents=True)
    movie = Movie(MASTER.read_bytes())
    outer = movie.timeline(movie.classes["export.hero.Role1"])
    compiler = Compiler(movie)
    rows = []
    for action,(count,x,y,_,_) in ACTIONS.items():
        body, = [o for o in outer.frames[outer.labels[action]-1] if o.name == "body"]
        if len(movie.timeline(body.symbol).frames) != count:
            raise ValueError(action)
        root = Matrix(x=x,y=y-45) @ body.matrix
        for c in range(1,7):
            for w in range(1,9):
                poses, orders = [], []
                for f in range(1,count+1):
                    order = []
                    nodes = pose(movie, body.symbol, f, f-1, c, w, order)
                    poses.append(tuple(replace(n,item=replace(n.item,matrix=root @ n.item.matrix))
                                       for n in nodes))
                    orders.append(order)
                compiler.track(poses)
                rows.append(dict(action=action,cloth=c,weapon=w,orders=orders))
    swf, tracks = compiler.finish((256,256),24)
    (out/"poses.swf").write_bytes(swf)
    export(out,tracks)
    for row,(sid,seq) in zip(rows,tracks.items(),strict=True):
        row.update(sid=sid,seq=seq)
    files = {p.relative_to(out).as_posix():sha(p) for p in (out/"render").rglob("*.png")}
    data = dict(master=sha(MASTER), source=source_hashes(), rows=rows, files=files)
    (out/"index.json").write_text(json.dumps(data),encoding="utf8")
    print(len(rows),len(files))


def source_hashes():
    return {p.name:sha(p) for p in [Path(__file__),*(ROOT/"tools/swf_rig").glob("*.py")]}


if __name__ == "__main__":
    generate(Path(sys.argv[1]).resolve())
