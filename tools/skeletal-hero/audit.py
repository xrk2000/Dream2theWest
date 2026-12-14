"""Compare actual battle draws and UI surfaces against complete SWF poses."""
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

from approval import EXPORT, CANDIDATE, fingerprints, read, validate_rows
from reference import ACTIONS, MASTER, Movie, PARTS, pose, sha
import numpy as np
import pygame as pg
from game.backpack import build_preview_surface
from game.skeletal_hero import SkeletalHeroRegistry
from game.items import ITEMS, appearance_id, can_equip
from tools.swf_rig.render import Track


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
    if not drawn.get_bounding_rect() or not ref.get_bounding_rect():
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


def inspect(ref, registry, actions):
    movie = Movie(MASTER.read_bytes())
    outer = movie.timeline(movie.classes["export.hero.Role1"])
    index = read(ref/"index.json")
    files = {p.relative_to(ref).as_posix():sha(p) for p in (ref/"render").rglob("*.png")}
    if files != index["files"]:
        raise ValueError("Reference images changed")
    assets = SimpleNamespace(hero_entry=registry.get)
    for r in index["rows"]:
        a,c,w = r["action"],r["cloth"],r["weapon"]
        name = "wukong/"+a
        if name not in actions:
            continue
        count,_,_,fx,fy = ACTIONS[a]
        body, = [o for o in outer.frames[outer.labels[a]-1] if o.name=="body"]
        entry = registry.get(name)
        track = Track(ref,r["sid"],r["seq"])
        for f,num in enumerate(r["seq"],1):
            src = pg.image.load(str(track.paths[num]))
            tree = pose(movie,body.symbol,f,f-1,c,w,[])
            order = list(source_order(tree,c,w))
            got = [actual(l) for l in entry.sample(f,c,w)[1]]
            for side in (1,-1):
                image = src if side==1 else pg.transform.flip(src,True,False)
                x = track.origin[0]+fx
                if side==-1:
                    x = src.get_width()-x
                ref_canvas,drawn = blank(),blank()
                ref_canvas.blit(image,(round(120-x),round(190-track.origin[1]-fy)))
                registry.draw(name,f,c,w,drawn,120,190,side)
                key = (name,c,w,f,side,"battle")
                result = compare(key,ref_canvas,drawn,order,got)
                if side == 1:
                    mirror = pg.transform.flip(drawn,True,False)
                else:
                    result["mirror"] = compare(key,mirror,drawn,order,got)["over32"]
                yield result
                if a=="wait" and side==-1 and f<=62:
                    # Independent UI crop, P0 layout screen coordinates minus panel origin.
                    crop = pg.Rect(197-127,173-75,114,97)
                    reference = blank()
                    reference.blit(ref_canvas,crop.topleft,crop)
                    preview = build_preview_surface(assets,"wukong",f-1,c,w)
                    row = compare((*key[:-1],"preview"),reference,preview,order,got)
                    if not crop.contains(preview.get_bounding_rect()):
                        row["errors"].append("crop")
                    yield row


def run(ref,out):
    out.mkdir(parents=True)
    pg.display.init()
    for slot,n in (("zbfj",6),("zbwq",8)):
        ids = {appearance_id(None)} | {appearance_id(i) for i in ITEMS
               if i["slot"]==slot and can_equip(i,"wukong")}
        if ids != set(range(1,n+1)):
            raise ValueError("Update appearance matrix")
    actions = ["wukong/"+a for a in ACTIONS]
    inputs = fingerprints(actions,EXPORT,CANDIDATE,ref)
    registry = SkeletalHeroRegistry(EXPORT)
    rows = list(inspect(ref,registry,actions))
    if inputs != fingerprints(actions,EXPORT,CANDIDATE,ref):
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
                  errors=Counter(e for r in rows for e in r["errors"]))
    (out/"audit.json").write_text(json.dumps(report,indent=2),encoding="utf8")
    print(len(rows),accepted,report["errors"])
    return int(len(accepted)!=len(actions))


if __name__ == "__main__":
    sys.exit(run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve()))
