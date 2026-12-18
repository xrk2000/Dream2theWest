"""Isolated real battle regression against a local dual hero bundle."""
import argparse
from pathlib import Path
from unittest.mock import patch
from itertools import groupby
import hashlib
import random
import gc

from tangseng import save
from game import hero_record
from game.app import GameApp
from game.assets import Assets
from game.skeletal_hero import SkeletalHeroRegistry
import pygame as pg
from audit import compare

NAME = "tangseng/jump1"


def play(app, mode, hero, interrupt, out):
    random.seed(631)
    app.save_data = app._new_save_for_hero(hero,1,30)
    app.has_save = True
    app.start_battle(level_id="1-1")
    p = app.battle.player
    assert p.hero == hero
    reg = app.assets.skeletal_hero
    assert all(app.assets.hero_entry(n) for n in Assets.HERO_ACTIONS)
    assert bool(app.assets.hero_entry(NAME)) == (mode=="normal")
    trace = []
    sheet = pg.Surface((8*140,156))
    sheet.fill((65,75,85))
    calls = []
    original = reg.draw
    def draw(name,*args,**kwargs):
        ok = original(name,*args,**kwargs)
        if ok:
            calls.append(name)
        return ok
    with patch.object(reg,"draw",draw):
        for tick in range(90):
            if tick == 35:
                p.cloth_id,p.weapon_id = 6,8
            events = []
            if tick == 42 and interrupt:
                p.take_damage(20,p.x-40)
            elif tick == 35 or tick == 42:
                events.append(pg.event.Event(pg.KEYDOWN,key=pg.K_k))
            elif tick == 36 or tick == 43:
                events.append(pg.event.Event(pg.KEYUP,key=pg.K_k))
            app.update(1/24,[False]*512,events)
            clip = p.anim.clip.name.split("/")[-1]
            calls.clear()
            snap = p._snapshot_body()
            assert snap is not None and snap.get_bounding_rect()
            if clip=="jump1" and hero=="tangseng":
                assert (NAME in calls) == (mode=="normal")
                if tick==37 and not interrupt:
                    orientation(app,p,mode,out)
            trace.append([tick,clip,p.anim.frame_index,p.x,p.y,p.vy,p.on_ground,
                          hashlib.sha256(pg.image.tobytes(snap,"RGBA")).hexdigest()])
            if 34<=tick<42:
                sheet.blit(snap,(140*(tick-34),0),(110,60,140,156))
    key = f"{mode}-{hero}-{'hurt' if interrupt else 'double'}"
    save(out/(key+".json"),trace)
    pg.image.save(sheet,str(out/(key+".png")))
    print(key,[k for k,_ in groupby(t[1] for t in trace)],flush=True)
    assert {t[2] for t in trace if t[1]=="jump1"} == ({0,1} if hero=="tangseng" else {0})
    assert any(t[1]==("hurt" if interrupt else "jump2") for t in trace[42:])
    return trace


def orientation(app,p,mode,out):
    previous = p.facing
    try:
        for side in (-1,1):
            p.facing = side
            pic = p._snapshot_body()
            path = out/f"facing-{mode}-{side}.png"
            pg.image.save(pic,str(path))
            if mode=="normal":
                continue
            target = pg.image.load(str(out/f"facing-normal-{side}.png"))
            same = compare(side,target,pic,[],[])["over32"]
            opposite = compare(side,target,pg.transform.flip(pic,True,False),[],[])["over32"]
            print(mode,side,"orientation",same,opposite)
            assert same < opposite
    finally:
        p.facing = previous


def run(index,out):
    out.mkdir(parents=True)
    ref = {}
    prepare = SkeletalHeroRegistry.prepare
    for mode in ("normal","withdraw","failure"):
        def inject(self,name):
            if mode == "failure" and name == NAME:
                raise ValueError("injected jump1 failure")
            return prepare(self,name)
        path = index.parent/"wukong/hero_actions.json" if mode=="withdraw" else index
        with hero_record.isolated_saves(), patch.object(SkeletalHeroRegistry,"prepare",inject):
            app = GameApp(headless=True,audio=False,show_loading=False,skeletal_hero_path=path)
            assert bool(app.hero_errors) == (mode=="failure"), app.hero_errors
            for hero,hit in (("tangseng",False),("wukong",False),("tangseng",True)):
                trace = play(app,mode,hero,hit,out)
                key = hero,hit
                if mode=="normal":
                    ref[key] = trace
                else:
                    assert [r[:-1] for r in trace] == [r[:-1] for r in ref[key]]
                    if hero=="wukong" or mode=="failure":
                        assert trace == ref[key]
                    else:
                        ref[key] = trace
            del app
            gc.collect()


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("index",type=Path)
    parser.add_argument("out",type=Path)
    args = parser.parse_args()
    run(args.index,args.out)
