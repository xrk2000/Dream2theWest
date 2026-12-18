"""Compare Role2 jump1 to unsplit reference frames. Development bundles only."""
import argparse
import shutil
from pathlib import Path
from tangseng import MASTER, HERO, Movie, source_pose, save, sha, ROOT, PAPER, CLIPS
from approval import read, require
from reference import source_hashes
from audit import rule_appearances, blank, compare
from game.skeletal_hero import SkeletalHeroRegistry
from game.assets import Assets
import pygame as pg
from itertools import product

NAME = "tangseng/jump1"


def check(src, out):
    out.mkdir(parents=True)
    movie = Movie(MASTER.read_bytes())
    inputs = read(src/"actions.json")["inputs"]
    for path in (MASTER,PAPER,CLIPS,ROOT/"data/items.json"):
        if sha(path) != inputs[path.name]:
            raise ValueError(f"stale {path}")
    ref = src/"reference"
    if read(ref/"binding.json") != dict(master=sha(MASTER),source=source_hashes(),
            generator=sha(Path(__file__).with_name("tangseng.py")),reference=sha(ref/"meta.json")):
        raise ValueError("stale reference")
    meta = read(ref/"meta.json")
    file = src/"hero_actions.json"
    raw = read(file)
    if raw["master"]["sha256"] != sha(MASTER) or set(raw["actions"]) != {NAME}:
        raise ValueError("wrong master or scope")
    rig = SkeletalHeroRegistry(file)
    entry = rig.prepare(NAME)
    cids,wids = rule_appearances(HERO)
    pairs = tuple(product(sorted(cids),sorted(wids)))
    if entry.appearances != pairs or entry.frames != 2 or not entry.loop:
        raise ValueError("unexpected matrix")
    outer = movie.timeline(movie.classes["export.hero.Role2"])
    body, = [i for i in outer.frames[outer.labels["jump1"]-1] if i.name=="body"]
    feet = [-body.matrix.x, read(PAPER)["feet_offset"]-body.matrix.y]
    if list(entry.game_feet) != feet:
        raise ValueError("wrong registration")
    rows = []
    sheet = pg.Surface((6*170,8*120))
    sheet.fill((62,71,81))
    for i,(c,w) in enumerate(pairs):
        for f in (1,2):
            item = meta[f"ref-{f}-{c}-{w}"]
            path = ref/"attachments"/item["png"]
            if sha(path) != item["sha256"]:
                raise ValueError(path)
            image = pg.image.load(str(path))
            x,y = item["pivot"]
            original = blank()
            original.blit(image,(120-feet[0]-x,190-feet[1]-y))
            nodes = source_pose(movie,body.symbol,f,c,w)
            expected = [(str(n.item.depth),n.item.symbol,n.frame) for n in nodes
                        if n.frame is None or n.children]
            got = []
            frame = raw["actions"][NAME]["frames_data"][f-1]
            if frame["frame"] != f:
                raise ValueError(f"wrong logical frame {f}")
            transforms = {str(n.item.depth): n.item.matrix for n in nodes}
            for e in raw["actions"][NAME]["frames_data"][f-1]["entries"]:
                slot = e["slot"]
                if slot and e["value"] != (c if slot=="cloth" else w):
                    continue
                m = transforms[e["path"]]
                tx,ty = round(m.x),round(m.y)
                if (e["bind"] != [m.a,m.b,m.c,m.d,m.x-tx,m.y-ty] or
                        e["world"] != [1,0,0,1,tx,ty]):
                    raise ValueError(f"wrong transform f{f} at {e['path']}")
                art = raw["attachments"][e["art"]]
                if not art["png"] or sha(src/"attachments"/art["png"]) != art["sha256"]:
                    raise ValueError(e["art"])
                got.append((e["path"],e["symbol"],e["inner"]))
            _, layers = entry.sample(f,c,w)
            if [l.art_key for l in layers] != [e["art"] for e in frame["entries"]
                    if not e["slot"] or e["value"]==(c if e["slot"]=="cloth" else w)]:
                raise ValueError(f"runtime layer mismatch {f,c,w}")
            for side in (1,-1):
                drawn = blank()
                rig.draw(NAME,f,c,w,drawn,120,190,side)
                # Role2 art looks left in SWF. Game facing +1 means right.
                target = original if side == -1 else pg.transform.flip(original,True,False)
                row = compare((NAME,c,w,f,side,"battle"),target,drawn,expected,got)
                if side == 1:
                    right = drawn
                elif pg.image.tobytes(pg.transform.flip(right,True,False),"RGBA") != pg.image.tobytes(drawn,"RGBA"):
                    row["errors"].append("mirror")
                rows.append(row)
                if side == 1 and f == 1:
                    for col,pic in enumerate((target,drawn)):
                        sheet.blit(pic,((c-1)*170+85*col,(w-1)*120),(75,92,85,120))
    save(out/"rows.json",rows)
    pg.image.save(sheet,str(out/"pairs.png"))
    errors = [r for r in rows if r["errors"]]
    print(len(rows),"rows",len(errors),"errors",max(r["over32"] for r in rows),
          "max over32",str(errors[:1])[:550])
    if errors or any(r["over32"]>2000 for r in rows):
        raise ValueError("audit failed")
    save(out/"checked.json",dict(export=sha(file),rows=sha(out/"rows.json"),inputs=inputs,
                                 reference=sha(ref/"binding.json"),code=code_hashes()))


def code_hashes():
    return {str(p.relative_to(ROOT)):sha(p) for folder in (ROOT/"game",Path(__file__).resolve().parent)
            for p in folder.glob("*.py")}


def require_trial(ts, report):
    proof = read(report/"checked.json")
    if (proof["export"]!=sha(ts) or proof["rows"]!=sha(report/"rows.json")
            or proof["reference"]!=sha(ts.parent/"reference/binding.json")
            or proof["code"]!=code_hashes()):
        raise ValueError("stale pilot evidence")
    for path in (MASTER,PAPER,CLIPS,ROOT/"data/items.json"):
        if proof["inputs"][path.name] != sha(path):
            raise ValueError(f"stale pilot input {path}")
    c,w = rule_appearances(HERO)
    keys = set(product([NAME],c,w,[1,2],[1,-1],["battle"]))
    for row in read(report/"rows.json"):
        k = tuple(row["key"])
        if k not in keys or row["errors"] or row["over32"]>2000:
            raise ValueError(k)
        keys.remove(k)
    if keys:
        raise ValueError(f"{len(keys)} missing keys")


def bundle(wk,ts,out,wk_report,candidate):
    require_trial(ts,out.parent)
    require(wk_report,Assets.HERO_ACTIONS,wk,candidate)
    out.mkdir(parents=True)
    heroes = {}
    for hero,src,expected in (("wukong",wk,set(Assets.HERO_ACTIONS)),(HERO,ts,{NAME})):
        data = read(src)
        if set(data["actions"])!=expected or data["master"]["sha256"]!=sha(MASTER):
            raise ValueError(hero)
        root = out/hero
        dest = root/"attachments"
        dest.mkdir(parents=True)
        shutil.copyfile(src,root/"hero_actions.json")
        for meta in data["attachments"].values():
            name = meta["png"]
            if name is None:
                continue
            if Path(name).name!=name:
                raise ValueError(name)
            shutil.copyfile(src.parent/"attachments"/name,dest/name)
        heroes[hero] = dict(actions=sorted(expected),sha256=sha(src))
    index = out/"heroes.json"
    save(index,dict(schema=1,heroes=heroes))
    reg = SkeletalHeroRegistry(index)
    if reg.errors or set(reg.entries)!=set(Assets.HERO_ACTIONS)|{NAME}:
        raise ValueError(reg.errors)
    require_trial(ts,out.parent)
    require(wk_report,Assets.HERO_ACTIONS,wk,candidate)
    print(len(reg.entries),"actions",len(reg.png_paths()),"attachments")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("src",type=Path)
    parser.add_argument("out",type=Path)
    parser.add_argument("--wukong",type=Path)
    parser.add_argument("--approval",type=Path)
    parser.add_argument("--candidate",type=Path)
    args = parser.parse_args()
    pg.init()
    pg.display.set_mode((1,1))
    check(args.src,args.out)
    if args.wukong:
        if not args.approval or not args.candidate:
            parser.error("Wukong requires --approval and --candidate")
        bundle(args.wukong,args.src/"hero_actions.json",args.out/"bundle",args.approval,args.candidate)
