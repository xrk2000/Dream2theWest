"""Find nested overlay boundaries and compare isolated parts against intact SWF poses."""
import argparse
from dataclasses import replace
from pathlib import Path

from tangseng import MASTER, Movie, Node, resolve, render_art, save
from tools.swf_rig.movie import Instance, Matrix
from tools.swf_rig.render import marker
from audit import compare
import pygame as pg


def paths(nodes, prefix="", effects=()):
    for n in nodes:
        i = n.item
        loc = prefix+str(i.depth)
        trace = effects + ((loc,i.symbol,i.ratio.hex(),i.color.hex(),i.filters.hex(),i.blend),)
        if i.blend == 13:
            yield trace
        yield from paths(n.children,loc+"/",trace)


def strip(nodes):
    return tuple(replace(n,item=replace(n.item,blend=0) if n.item.blend==13 else n.item,
                         children=strip(n.children)) for n in nodes)


def background(movie, rgb):
    sid = max(movie.defs)+1
    tag = marker(sid)
    payload = tag[6 if tag[0]&63 == 63 else 2:]
    color = bytes([255,0,255,255])
    if payload.count(color) != 1:
        raise ValueError("unexpected marker")
    payload = payload.replace(color,bytes((*rgb,255)))
    movie.defs[sid] = 32,payload
    movie.dictionary.append((32,payload))
    return Node(Instance(1,sid,1,matrix=Matrix(a=40,d=40)),None)


def run(out):
    out.mkdir(parents=True)
    movie = Movie(MASTER.read_bytes())
    outer = movie.timeline(movie.classes["export.hero.Role2"])
    colors = [(24,32,40),(216,218,222)]
    backgrounds = [background(movie,rgb) for rgb in colors]
    art, cases, traces = {},{},{}
    for name,label in outer.labels.items():
        body, = [x for x in outer.frames[label-1] if x.name=="body"]
        timeline = movie.timeline(body.symbol)
        for f,frame in enumerate(timeline.frames,1):
            def weapons(nodes,prefix=""):
                for n in nodes:
                    path = prefix+str(n.item.depth)
                    if n.item.symbol == 723:
                        yield path
                    else:
                        yield from weapons(n.children,path+"/")
            clocks = {path:dict(mode="freeze",offset=7,free_children=True)
                      for path in weapons(resolve(movie,body.symbol,f,{}))}
            tree = resolve(movie,body.symbol,f,clocks)
            found = list(paths(tree))
            if found:
                traces[f"{name}-{f}"] = found
            if name not in ("jump1","wait","hit1") or f>2:
                continue
            for cloth in (1,6):
                for i in frame:
                    if i.symbol==755:
                        clocks[str(i.depth)] = dict(mode="freeze",offset=cloth-1)
                    if i.symbol in (737,741,745,749) and cloth==6:
                        clocks[str(i.depth)] = dict(mode="freeze",offset=2)
                nodes = tuple(n for n in resolve(movie,body.symbol,f,clocks)
                              if not (n.item.name=="bodyEquip" and cloth>3)
                              and not (n.item.symbol in (737,741,745,749) and cloth<4))
                key = f"{name}-{f}-{cloth}"
                cases[key] = []
                for k,n in enumerate(nodes):
                    aid = key+f"-part{k}"
                    art[aid] = (name,k,(n,),n.item.symbol)
                    cases[key].append(aid)
                # Compare nested blend with an intentionally broken normal-blend version.
                for k,bg in enumerate(backgrounds):
                    rooted = tuple(replace(n,item=replace(n.item,depth=n.item.depth+1)) for n in nodes)
                    art[key+f"-ref{k}"] = (name,k,(bg,*rooted),body.symbol)
                    art[key+f"-bad{k}"] = (name,k,(bg,*strip(rooted)),body.symbol)
    save(out/"overlay.json",traces)
    meta = render_art(movie,out,art)
    save(out/"meta.json",meta)
    def draw(ids):
        surface = pg.Surface((320,320),pg.SRCALPHA)
        for i in ids:
            m = meta[i]
            if m["png"]:
                surface.blit(pg.image.load(str(out/"attachments"/m["png"])),
                             tuple(160-v for v in m["pivot"]))
        return surface
    rows = []
    sheet = pg.Surface((3*180,len(cases)*2*160))
    for key,ids in cases.items():
        for k,col in enumerate(colors):
            ref = draw([key+f"-ref{k}"])
            bad = draw([key+f"-bad{k}"])
            isolated = pg.Surface((320,320),pg.SRCALPHA)
            isolated.fill(col)
            isolated.blit(draw(ids),(0,0))
            for j,pic in enumerate((ref,isolated,bad)):
                sheet.blit(pic,(180*j,len(rows)*160),(70,65,180,160))
            rows.append(dict(pose=key,bg=col,
                             isolated=compare(key,ref,isolated,[],[])["over32"],
                             stripped=compare(key,ref,bad,[],[])["over32"]))
    pg.image.save(sheet,str(out/"compare.png"))
    save(out/"results.json",rows)
    if (len(rows)!=24 or any(r["isolated"]>=r["stripped"] for r in rows)
            or any(r["isolated"]>32 for r in rows)):
        raise ValueError("inspect isolated vs stripped samples")
    print(len(traces),len(rows),max(r["isolated"] for r in rows),max(r["stripped"] for r in rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out",type=Path)
    run(parser.parse_args().out.resolve())
