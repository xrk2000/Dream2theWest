"""Compare Role2 skeletal exports to unsplit reference frames. Development only.

P7.A 起按动作参数化（--actions jump3,...）：逐动作 rows-<name>.json 证据、
bundled 并集校验；变换校验感知 A/B 双方案（A: bind+world 平移拆分与 P6.4
逐字节同口径；B: world 携带全量合成矩阵，无 bind）。"""
import argparse
import shutil
from pathlib import Path
from tangseng import (MASTER, HERO, Movie, source_pose, flatten, save, sha,
                      ROOT, PAPER, CLIPS)
from approval import read, require
from reference import source_hashes
from audit import rule_appearances, blank, compare
from game.skeletal_hero import SkeletalHeroRegistry
from game.assets import Assets
import pygame as pg
from itertools import product


def reference_position(feet, pivot):
    """Match registry.draw rounding at the fixed audit origin, independent of the rig."""
    return (round(120-feet[0]-pivot[0]), round(190-feet[1]-pivot[1]))


def check(src, out, wanted):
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
    names = {f"tangseng/{n}" for n in wanted}
    if raw["master"]["sha256"] != sha(MASTER) or set(raw["actions"]) != names:
        raise ValueError("wrong master or scope")
    rig = SkeletalHeroRegistry(file)
    cids,wids = rule_appearances(HERO)
    pairs = tuple(product(sorted(cids),sorted(wids)))
    doll = read(PAPER)["heroes"][HERO]
    layer_defs = doll["layers"]
    outer = movie.timeline(movie.classes["export.hero.Role2"])
    rows_all = {}
    for name in wanted:
        action = f"tangseng/{name}"
        entry = rig.prepare(action)
        spec = raw["actions"][action]
        body, = [i for i in outer.frames[outer.labels[name]-1] if i.name=="body"]
        feet = [-body.matrix.x, read(PAPER)["feet_offset"]-body.matrix.y]
        if (entry.appearances != pairs or entry.frames != spec["frames"]
                or entry.loop != spec["loop"] or list(entry.game_feet) != feet):
            raise ValueError(f"unexpected matrix {action}")
        doll_rows = doll["actions"][name]["layers"]
        rows = []
        sheet = pg.Surface((1200,8*120))
        sheet.fill((62,71,81))
        worst = []
        for c,w in pairs:
            for f in range(1, spec["frames"]+1):
                item = meta[f"ref-{name}-{f}-{c}-{w}"]
                path = ref/"attachments"/item["png"]
                if sha(path) != item["sha256"]:
                    raise ValueError(path)
                image = pg.image.load(str(path))
                x,y = item["pivot"]
                original = blank()
                original.blit(image,reference_position(feet,(x,y)))
                nodes, lm = source_pose(movie,body.symbol,f,c,w,doll_rows[f-1],layer_defs)
                known = {p for p, _part, _sym in lm["slots"]}
                known |= {p for p, _sym, _n in lm["body"]}
                flat = flatten(nodes)
                expected = [(p,n.item.symbol,n.frame) for p,n,_w in flat
                            if (n.frame is None or n.children) and p in known]
                transforms = {p: w2 for p,_n,w2 in flat}
                got = []
                frame = spec["frames_data"][f-1]
                if frame["frame"] != f:
                    raise ValueError(f"wrong logical frame {f}")
                for e in frame["entries"]:
                    slot = e["slot"]
                    if slot and e["value"] != (c if slot=="cloth" else w):
                        continue
                    m = transforms[e["path"]]
                    if "bind" in e:
                        tx,ty = round(m.x),round(m.y)
                        if (e["bind"] != [m.a,m.b,m.c,m.d,m.x-tx,m.y-ty] or
                                e["world"] != [1,0,0,1,tx,ty]):
                            raise ValueError(f"wrong transform f{f} at {e['path']}")
                    elif e["world"] != [round(v,4) for v in m.values()]:
                        raise ValueError(f"wrong world f{f} at {e['path']}")
                    art = raw["attachments"][e["art"]]
                    if not art["png"] or sha(src/"attachments"/art["png"]) != art["sha256"]:
                        raise ValueError(e["art"])
                    got.append((e["path"],e["symbol"],e["inner"]))
                _, layers = entry.sample(f,c,w)
                arts = [e["art"] for e in frame["entries"]
                        if not e["slot"] or e["value"]==(c if e["slot"]=="cloth" else w)]
                if [l.art_key for l in layers] != arts:
                    raise ValueError(f"runtime layer mismatch {action} {f,c,w}")
                for side in (1,-1):
                    drawn = blank()
                    rig.draw(action,f,c,w,drawn,120,190,side)
                    # Role2 art looks left in SWF. Game facing +1 means right.
                    target = original if side == -1 else pg.transform.flip(original,True,False)
                    row = compare((action,c,w,f,side,"battle"),target,drawn,expected,got)
                    if side == 1:
                        right = drawn
                    elif pg.image.tobytes(pg.transform.flip(right,True,False),"RGBA") != pg.image.tobytes(drawn,"RGBA"):
                        row["errors"].append("mirror")
                    rows.append(row)
                    if row["errors"] or row["over32"]:
                        worst.append((row["over32"],f,c,w,side))
                    if side == 1 and f == 1:
                        for col,pic in enumerate((target,drawn)):
                            sheet.blit(pic,((c-1)*170+85*col,(w-1)*120),(75,92,85,120))
        save(out/f"rows-{name}.json",rows)
        pg.image.save(sheet,str(out/f"pairs-{name}.png"))
        worst.sort(reverse=True)
        for i,(over32,f,c,w,side) in enumerate(worst[:8]):
            target = blank()
            item = meta[f"ref-{name}-{f}-{c}-{w}"]
            image = pg.image.load(str(ref/"attachments"/item["png"]))
            x,y = item["pivot"]
            target.blit(image,reference_position(feet,(x,y)))
            if side == 1:
                target = pg.transform.flip(target,True,False)
            drawn = blank()
            rig.draw(f"tangseng/{name}",f,c,w,drawn,120,190,side)
            sheet.blit(pg.transform.scale_by(target,0.45),(980,10+70*i))
            sheet.blit(pg.transform.scale_by(drawn,0.45),(1090,10+70*i))
        errors = [r for r in rows if r["errors"]]
        print(name,len(rows),"rows",len(errors),"errors",
              max((r["over32"] for r in rows),default=0),"max over32",str(errors[:1])[:550])
        if errors or any(r["over32"]>2000 for r in rows):
            raise ValueError(f"audit failed {action}")
        rows_all[name] = sha(out/f"rows-{name}.json")
    save(out/"checked.json",dict(export=sha(file),rows=rows_all,inputs=inputs,
         reference=sha(ref/"binding.json"),code=code_hashes(),
         actions=sorted(wanted),frames={n:raw["actions"][f"tangseng/{n}"]["frames"] for n in wanted}))


def code_hashes():
    return {str(p.relative_to(ROOT)):sha(p) for folder in (ROOT/"game",Path(__file__).resolve().parent)
            for p in folder.glob("*.py")}


def require_trial(ts, report):
    proof = read(report/"checked.json")
    actions = proof["actions"]
    if (proof["export"]!=sha(ts) or proof["reference"]!=sha(ts.parent/"reference/binding.json")
            or proof["code"]!=code_hashes()
            or set(actions)!={a.split("/",1)[1] for a in read(ts)["actions"]}):
        raise ValueError("stale pilot evidence")
    for path in (MASTER,PAPER,CLIPS,ROOT/"data/items.json"):
        if proof["inputs"][path.name] != sha(path):
            raise ValueError(f"stale pilot input {path}")
    c,w = rule_appearances(HERO)
    keys = set()
    for name in actions:
        if proof["rows"][name] != sha(report/f"rows-{name}.json"):
            raise ValueError(f"stale rows {name}")
        keys |= set(product([f"tangseng/{name}"],c,w,
                            range(1,proof["frames"][name]+1),[1,-1],["battle"]))
    for name in actions:
        for row in read(report/f"rows-{name}.json"):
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
    for hero,src in (("wukong",wk),(HERO,ts)):
        data = read(src)
        expected = set(Assets.HERO_ACTIONS) if hero=="wukong" else set(data["actions"])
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
    if reg.errors or set(reg.entries)!=set(Assets.HERO_ACTIONS)|set(read(ts)["actions"]):
        raise ValueError(reg.errors)
    require_trial(ts,out.parent)
    require(wk_report,Assets.HERO_ACTIONS,wk,candidate)
    print(len(reg.entries),"actions",len(reg.png_paths()),"attachments")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("src",type=Path)
    parser.add_argument("out",type=Path)
    parser.add_argument("--actions",default="jump1")
    parser.add_argument("--wukong",type=Path)
    parser.add_argument("--approval",type=Path)
    parser.add_argument("--candidate",type=Path)
    args = parser.parse_args()
    wanted = [a.strip() for a in args.actions.split(",") if a.strip()]
    pg.init()
    pg.display.set_mode((1,1))
    check(args.src,args.out,wanted)
    if args.wukong:
        if not args.approval or not args.candidate:
            parser.error("Wukong requires --approval and --candidate")
        bundle(args.wukong,args.src/"hero_actions.json",args.out/"bundle",args.approval,args.candidate)
