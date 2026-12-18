"""Role2 SWF inventory, independent reference poses and jump1 exporter."""
import argparse
import json
from dataclasses import replace
from itertools import product
from pathlib import Path

from reference import MASTER, ROOT, Movie, sha, source_hashes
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


def source_pose(movie, sprite, f, c, w):
    # Independent of candidate, paperdoll depth table and exported attachments.
    nodes = []
    for obj in movie.timeline(sprite).frames[f-1]:
        sid = obj.symbol
        if movie.defs[sid][0] != 39:
            nodes.append(Node(obj,None))
            continue
        if sid == 723:
            index = w
        elif sid == 1014:
            if c > 3:
                continue
            index = c
        elif sid in (737,741,745,749):
            if c < 4:
                continue
            index = c-3
        elif sid == 755:
            index = c
        else:
            raise ValueError(f"unknown jump1 container {sid}")
        children = resolve(movie,sid,index,{},extra=f-obj.born)
        nodes.append(Node(obj,index,children))
    return tuple(nodes)


def variant(sync, value):
    if sync["kind"] == "hidden_above" and value > sync["max"]:
        return None
    if sync["kind"] == "window":
        return value-sync["offset"] if value >= sync["min"] else None
    return value


def build(movie,out,actions,combos,doll):
    spec = actions["jump1"]
    sid = spec["sprite"]
    ref = out/"reference"
    ref.mkdir()
    poses = {}
    for f,cw in product((1,2),combos):
        c,w = cw
        poses[f"ref-{f}-{c}-{w}"] = ("jump1",f,source_pose(movie,sid,f,c,w),sid)
    save(ref/"meta.json",render_art(movie,ref,poses))
    save(ref/"binding.json",dict(master=sha(MASTER),generator=sha(Path(__file__)),
                                  source=source_hashes(),reference=sha(ref/"meta.json")))
    rows, art = [], {}
    for f,frame in enumerate(movie.timeline(sid).frames,1):
        entries = []
        mapping = {e[0]:e[1] for e in doll["actions"]["jump1"]["layers"][f-1]}
        for obj in frame:
            part = mapping.get(obj.depth)
            sync = doll["layers"][part]["sync"] if part else None
            slot = sync["var"] if sync else None
            values = sorted({cw[int(slot=="weapon")] for cw in combos}) if slot else [0]
            for v in values:
                idx = variant(sync,v) if sync else None
                if sync and idx is None:
                    continue
                path = str(obj.depth)
                clocks = {path:dict(mode="freeze",offset=idx-1,free_children=True)} if idx else {}
                node, = [n for n in resolve(movie,sid,f,clocks) if n.item.depth==obj.depth]
                if idx and not node.children:
                    continue
                key = f"{part or 'body'}/{obj.symbol}/{v}"
                # Rest-space vector rasterization retains shear and subpixel edges.
                # Keep each independently selectable part, never flatten the actor.
                m = obj.matrix
                tx, ty = round(m.x), round(m.y)
                local = replace(node,item=replace(obj,matrix=replace(m,x=m.x-tx,y=m.y-ty)))
                key += "/" + static_sig(local)
                if key in art and art[key][2][0].item.matrix != local.item.matrix:
                    raise ValueError(f"{key}: moving bind needs local transform")
                art[key] = ("jump1",path,(local,),obj.symbol)
                entries.append(dict(role="part",path=path,symbol=obj.symbol,part=part,
                                    slot=slot,value=v,art=key,inner=idx,
                                    bind=[m.a,m.b,m.c,m.d,m.x-tx,m.y-ty],
                                    world=[1,0,0,1,tx,ty]))
        rows.append(dict(frame=f,entries=entries))
    table = render_art(movie,out,art)
    action = dict(frames=2,loop=True,source_facing=-1,canvas=[240,260],anchor=spec["anchor"],
                  game_feet=spec["feet"],frames_data=rows,appearances=combos)
    save(out/"hero_actions.json",dict(schema=1,hero=HERO,pivots="origin-measured-v1",
          master=dict(sha256=sha(MASTER)),actions={"tangseng/jump1":action},attachments=table))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out",type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True)
    movie = Movie(MASTER.read_bytes())
    build(movie,out,*inventory(movie,out))
