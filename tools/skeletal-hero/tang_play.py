"""Isolated real battle regression against a local dual hero bundle.

P7.A 起按动作参数化（--action jump3）：撤回路径由调用方传入（跳3 撤回 =
去掉该动作的双英雄清单，验证独立合并），撤回模式下非目标动作行必须连
哈希与 normal 基线一致（撤回不得波及其余动作），目标动作行仅要求状态
序列一致（回退旧图哈希不同属预期）。"""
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


def play(app, mode, hero, interrupt, out, action, orient_tick):
    name = f"tangseng/{action}"
    cast_key = {"hit4": pg.K_l, "hit5": pg.K_o}.get(action)  # world 技能键位
    # P7.A：出生下落 ~22 tick 落地，施法/引爆/打断窗全部落在其后 wait 段
    cast_tick = 35
    hurt_tick = {"hit4": 55, "hit5": 45}.get(action, 42)
    random.seed(631)
    app.save_data = app._new_save_for_hero(hero,1,30)
    # 新存档默认不学任何主动技能（skills.default_state 全 False），
    # 施法场景学满全部主动技能，按键才能进入 cast_active 分支。
    app.save_data["player"]["skills"]["active"] = [True]*5
    app.has_save = True
    app.start_battle(level_id="1-1")
    p = app.battle.player
    assert p.hero == hero
    reg = app.assets.skeletal_hero
    assert all(app.assets.hero_entry(n) for n in Assets.HERO_ACTIONS)
    assert bool(app.assets.hero_entry(name)) == (mode=="normal")
    frames = len(p._clip(action).frames)
    trace = []
    sheet = pg.Surface((8*140,156))
    sheet.fill((65,75,85))
    calls = []
    flash_seen = []
    original = reg.draw
    def draw(n,*args,**kwargs):
        ok = original(n,*args,**kwargs)
        if ok:
            calls.append(n)
            # B3 父层着色专项：骨骼 draw 收到非 None flash（受击闪白透传）。
            if kwargs.get("flash"):
                flash_seen.append(kwargs["flash"])
        return ok
    with patch.object(reg,"draw",draw):
        pressed = ()
        # walk 按住语义：移动读 update 传入的按下键查询（键码索引，
        # player 用 K_a=97/K_d=100），按住期间对应位保持 True（B2）。
        held = [False] * 512
        # wait 91 帧循环：出生下落 ~22 tick 落地后才开始播放，
        # 需要 22+91+余量 tick 才能观察到全部 91 个逻辑帧。
        for tick in range(118 if action == "wait" else 90):
            if tick == 15:
                p.cloth_id,p.weapon_id = 6,8
                if cast_key:
                    p.mp = 999  # 施法场景不依赖存档 MP
            events = []
            if tick == hurt_tick and interrupt:
                p.take_damage(20,p.x-40)
            elif action in ("jump1","jump3") and (tick == 35 or tick == 42):
                events.append(pg.event.Event(pg.KEYDOWN,key=pg.K_k))
                pressed = pg.K_k
            elif cast_key and hero == "tangseng" and tick == cast_tick:
                # 施法只发生在目标英雄；对照英雄（悟空）保持被动，
                # 其角色是证明目标动作不干扰另一名英雄的回归观察者。
                events.append(pg.event.Event(pg.KEYDOWN,key=cast_key))
                pressed = cast_key
            elif action == "walk" and tick == 25:
                # B2：落地后按住 a 向左起步；45 反向按 d、65 再反向按 a
                # （两次转向专项）；80 松键停止回 wait（衔接专项）。
                # 按住期间对应位保持 True。
                events.append(pg.event.Event(pg.KEYDOWN,key=pg.K_a))
                pressed = pg.K_a
                held[pg.K_a] = True
            elif action == "walk" and tick == 45:
                events.append(pg.event.Event(pg.KEYUP,key=pg.K_a))
                events.append(pg.event.Event(pg.KEYDOWN,key=pg.K_d))
                pressed = pg.K_d
                held[pg.K_a] = False
                held[pg.K_d] = True
            elif action == "walk" and tick == 65:
                events.append(pg.event.Event(pg.KEYUP,key=pg.K_d))
                events.append(pg.event.Event(pg.KEYDOWN,key=pg.K_a))
                pressed = pg.K_a
                held[pg.K_d] = False
                held[pg.K_a] = True
            elif action == "walk" and tick == 80:
                events.append(pg.event.Event(pg.KEYUP,key=pg.K_a))
                pressed = ()
                held[pg.K_a] = False
            elif action == "run" and tick == 25:
                # B3：双击 d 进跑（tap1@25、tap2@28，窗口 0.5s=12 tick）；
                # 55 松键急停回 wait；58 单击 a 行走（走段）；61 双击 a
                # 反向跑；88 松键回 wait。速度与衔接断言见下方 run 分支。
                # 注意：方向键不设 pressed（play 的自动 KEYUP 会把
                # double_count 清零，跑动只活一帧——探针实证）；held 维持
                # 按住态，KEYUP 用显式分支发出。
                events.append(pg.event.Event(pg.KEYDOWN,key=pg.K_d))
                held[pg.K_d] = True
            elif action == "run" and tick == 26:
                events.append(pg.event.Event(pg.KEYUP,key=pg.K_d))
                held[pg.K_d] = False
            elif action == "run" and tick == 28:
                events.append(pg.event.Event(pg.KEYDOWN,key=pg.K_d))
                held[pg.K_d] = True
            elif action == "run" and tick == 55:
                events.append(pg.event.Event(pg.KEYUP,key=pg.K_d))
                held[pg.K_d] = False
            elif action == "run" and tick == 58:
                events.append(pg.event.Event(pg.KEYDOWN,key=pg.K_a))
                held[pg.K_a] = True
            elif action == "run" and tick == 59:
                events.append(pg.event.Event(pg.KEYUP,key=pg.K_a))
                held[pg.K_a] = False
            elif action == "run" and tick == 61:
                events.append(pg.event.Event(pg.KEYDOWN,key=pg.K_a))
                held[pg.K_a] = True
            elif action == "run" and tick == 88:
                events.append(pg.event.Event(pg.KEYUP,key=pg.K_a))
                held[pg.K_a] = False
            elif (cast_key and hero == "tangseng" and action == "hit4"
                  and tick == cast_tick+10 and not interrupt):
                # 水魔爆两段用法：引导帧 10–41 内再按一次引爆
                events.append(pg.event.Event(pg.KEYDOWN,key=cast_key))
                pressed = cast_key
            elif pressed:
                events.append(pg.event.Event(pg.KEYUP,key=pressed))
                pressed = ()
            app.update(1/24,held,events)
            clip = p.anim.clip.name.split("/")[-1]
            calls.clear()
            snap = p._snapshot_body()
            assert snap is not None and snap.get_bounding_rect(), (
                mode,hero,tick,clip)
            if clip==action and hero=="tangseng":
                assert (name in calls) == (mode=="normal")
                if tick==orient_tick and not interrupt:
                    orientation(app,p,mode,out,action)
            trace.append([tick,clip,p.anim.frame_index,p.x,p.y,p.vy,p.on_ground,
                          hashlib.sha256(pg.image.tobytes(snap,"RGBA")).hexdigest()])
            if 34<=tick<42:
                sheet.blit(snap,(140*(tick-34),0),(110,60,140,156))
    key = f"{action}-{mode}-{hero}-{'hurt' if interrupt else 'double'}"
    save(out/(key+".json"),trace)
    pg.image.save(sheet,str(out/(key+".png")))
    print(key,[k for k,_ in groupby(t[1] for t in trace)],flush=True)
    observed = {t[2] for t in trace if t[1]==action}
    if action in ("jump1","jump3"):
        assert observed == ({0} if hero=="wukong" else set(range(frames)))
        assert any(t[1]==("hurt" if interrupt else "jump2") for t in trace[42:])
    else:
        if hero == "tangseng":
            assert observed and observed <= set(range(frames))
            if interrupt:
                assert any(t[1]=="hurt" for t in trace)
            elif action == "hit4":
                # A second L after ten ticks skips the rest of the channel.
                # Full 65-frame coverage belongs to the offline matrix.
                sequence = [t[2] for t in trace if t[1] == action]
                expected = [*range(10), *range(43, 65)]
                assert sequence == expected, (sequence, expected)
                assert trace[cast_tick+10][1:3] == ["hit4", 43]
                assert trace[cast_tick+len(expected)][1] == "wait"
            elif action == "walk":
                # B2 三专项：循环接缝（旧 clip 可能双拍遮蔽个别帧位，wait 先例，
                # 故观察数下限留 2 帧余量且至少 3 次回绕）、中途反向不重启
                # （x 方向翻转证明换向生效）、松键回 wait；打断场景另断言
                # 移动中受击后恢复行走。
                seq = [t[2] for t in trace if t[1] == action]
                assert seq and set(seq) <= set(range(frames))
                assert len(set(seq)) >= frames - 2
                assert sum(1 for a,b in zip(seq,seq[1:]) if b < a) >= 3
                if interrupt:
                    assert any(t[1] == "hurt" for t in trace)
                    assert any(t[1] == action for t in trace[hurt_tick+3:])
                else:
                    xs = [t[3] for t in trace]  # t[3]=p.x（t[4] 是 y）
                    # 三段净位移方向：左行生效、反向右行生效、再左行生效；
                    # 转向时 walk 帧序连续不重启（循环接缝断言已覆盖回绕）。
                    assert xs[30] < xs[25], (xs[24:31],)
                    assert xs[50] > xs[45], (xs[44:51],)
                    assert xs[70] < xs[65], (xs[64:71],)
                    assert trace[82][1] == "wait", trace[80:83]
            elif action == "run":
                # B3 四专项：走跑往返（walk→run 双击进跑、急停后 walk→run
                # 反向）、急停（松键 running=False 回 wait）、父层着色
                # （跑动受击的 flash 透传骨骼 draw，hurt 场景断言）、速度
                # 不变（walk 段 6px/tick、run 段 10px/tick，RUN_SPEED=240
                # WALK_SPEED=144 @24Hz）。
                seq = [t[2] for t in trace if t[1] == action]
                assert seq and set(seq) <= set(range(frames))
                assert len(set(seq)) >= frames - 2
                assert sum(1 for a,b in zip(seq,seq[1:]) if b < a) >= 2
                if interrupt:
                    assert any(t[1] == "hurt" for t in trace)
                    assert any(t[1] == action for t in trace[hurt_tick+3:])
                    assert flash_seen, "skeletal draw never received flash"
                else:
                    xs = [t[3] for t in trace]  # t[3]=p.x（t[4] 是 y）
                    # 双击的真实输入形态：tap1 按住 1 tick 走 6px、松键、
                    # tap2 起跑；speed = RUN_SPEED 240 / WALK_SPEED 144 @24Hz
                    # 即 10 / 6 px/tick（速度不变专项）。
                    assert abs(xs[25] - xs[24] - 6.0) < 3.0, (xs[23:27],)
                    run_right = [t[0] for t in trace[28:55] if t[1] == action]
                    assert run_right and abs(xs[55] - xs[28]
                                             - (len(run_right)-1)*10.0) < 12.0, \
                        (xs[27:56], len(run_right))
                    assert trace[57][1] == "wait", trace[55:58]
                    assert abs(xs[58] - xs[57] + 6.0) < 3.0, (xs[56:60],)
                    run_left = [t for t in trace[61:88] if t[1] == action]
                    assert run_left and abs(xs[87] - xs[61]
                                            + (len(run_left)-1)*10.0) < 12.0, \
                        (xs[60:88], len(run_left))
                    assert trace[89][1] == "wait", trace[87:90]
            elif action == "wait":
                # 旧 wait 播放器对两个帧位双拍（帧 7/28 被邻帧遮蔽，
                # 91 帧位实际显示 89 个）；逐帧内容核验属战斗 check 管线，
                # 这里只断言循环真实发生且帧号不越界。
                assert len(observed) >= 85 and observed <= set(range(frames))
            else:
                assert observed == set(range(frames))
        else:
            # 对照英雄（悟空）保持被动：不得出现目标动作的任何帧。
            # wait/walk/run 例外：两名英雄的待机/移动动作同名（悟空自己就
            # 站着 wait、同输入下也会行走奔跑），隔离性由 run() 的跨模式
            # trace 等值断言保证。
            assert not observed or action in ("wait", "walk", "run")
    return trace


def orientation(app,p,mode,out,action):
    previous = p.facing
    try:
        for side in (-1,1):
            p.facing = side
            pic = p._snapshot_body()
            path = out/f"facing-{action}-{mode}-{side}.png"
            pg.image.save(pic,str(path))
            if mode=="normal":
                continue
            target = pg.image.load(str(out/f"facing-{action}-normal-{side}.png"))
            same = compare(side,target,pic,[],[])["over32"]
            opposite = compare(side,target,pg.transform.flip(pic,True,False),[],[])["over32"]
            print(mode,side,"orientation",same,opposite)
            assert same < opposite
    finally:
        p.facing = previous


def run(index,out,action,withdraw=None):
    out.mkdir(parents=True)
    ref = {}
    prepare = SkeletalHeroRegistry.prepare
    name = f"tangseng/{action}"
    for mode in ("normal","withdraw","failure"):
        def inject(self,n):
            if mode == "failure" and n == name:
                raise ValueError(f"injected {action} failure")
            return prepare(self,n)
        path = withdraw if (mode=="withdraw" and withdraw) else index
        if mode=="withdraw" and not withdraw:
            path = index.parent/"wukong/hero_actions.json"
        with hero_record.isolated_saves(), patch.object(SkeletalHeroRegistry,"prepare",inject):
            app = GameApp(headless=True,audio=False,show_loading=False,skeletal_hero_path=path)
            assert bool(app.hero_errors) == (mode=="failure"), app.hero_errors
            tick = {"jump1":37,"jump3":58}.get(action,45)
            for hero,hit in (("tangseng",False),("wukong",False),("tangseng",True)):
                trace = play(app,mode,hero,hit,out,action,tick)
                key = hero,hit
                if mode=="normal":
                    ref[key] = trace
                else:
                    assert [r[:-1] for r in trace] == [r[:-1] for r in ref[key]]
                    if hero=="wukong" or mode=="failure":
                        assert trace == ref[key]
                    else:
                        for r,r0 in zip(trace,ref[key]):
                            if r[1] != action:
                                assert r == r0, (r[:2],r0[:2])
                        ref[key] = trace
            del app
            gc.collect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("index",type=Path)
    parser.add_argument("out",type=Path)
    parser.add_argument("--action",default="jump1")
    parser.add_argument("--withdraw",type=Path,default=None,
                        help="撤回用清单（默认=仅悟空清单）")
    args = parser.parse_args()
    run(args.index,args.out,args.action,args.withdraw)
