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
    cast_key = {"hit4": pg.K_l, "hit5": pg.K_o, "hit1": pg.K_j,
                "hit2": pg.K_j, "hit3": pg.K_u}.get(action)  # world 技能键位
    # P7.A：出生下落 ~22 tick 落地，施法/引爆/打断窗全部落在其后 wait 段
    cast_tick = 35
    # jump2 的受击点在 44：42 的空中二按起跳成功后两 tick 打断（42 同 tick
    # 受击会被 hurt_timer 拒绝 jump()，jump2 永不播放）。
    hurt_tick = {"hit4": 55, "hit5": 45, "jump2": 44,
                 # hit2 的受击点在 52：48 提前松手（蓄力 11 ticks 未满，
                 # Role2Bullet1 结算）之后 4 tick 受击打断后半段——hurt 场景
                 # 同时覆盖"未蓄满松手"与"受击打断蓄力"两条边界。
                 "hit2": 52}.get(action, 42)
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
    n_projectiles = len(app.battle.projectiles)
    frames = len(p._clip(action).frames)
    trace = []
    sheet = pg.Surface((8*140,156))
    sheet.fill((65,75,85))
    calls = []
    flash_seen = []
    bullets_seen = []
    shadow_hit3 = []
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
        # hit3（D3）：35 起手 + 48 帧 + fallback ≈ 88，90 不够 → 105。
        for tick in range(118 if action == "wait"
                          else (105 if action == "hit3" else 90)):
            if tick == 15:
                p.cloth_id,p.weapon_id = 6,8
                if cast_key:
                    p.mp = 999  # 施法场景不依赖存档 MP
            if tick == 16:
                mp0 = p.mp  # D2：蓄满扣蓝 20 / 未满不扣的对照基准
            events = []
            if tick == hurt_tick and interrupt:
                p.take_damage(20,p.x-40)
            elif action in ("jump1", "jump2", "jump3") and (tick == 35 or tick == 42):
                # jump1/jump3：35 起跳（jump1）、42 空中二按（jump2）后落到
                # jump3（既有一/三段场景）。jump2 目标场景同编排：二段跳播
                # 11 帧后停 jump3 不许重播（红线，player.py:1527-1535）。
                events.append(pg.event.Event(pg.KEYDOWN,key=pg.K_k))
                pressed = pg.K_k
            elif cast_key and hero == "tangseng" and tick == cast_tick:
                # 施法只发生在目标英雄；对照英雄（悟空）保持被动，
                # 其角色是证明目标动作不干扰另一名英雄的回归观察者。
                events.append(pg.event.Event(pg.KEYDOWN,key=cast_key))
                pressed = cast_key
                if action == "hit2":
                    # D2：蓄力需 J 持续按住（tang_charge_check 读 held 按键
                    # 查询），KEYUP 由下方 release 分支显式发出。
                    held[pg.K_j] = True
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
            elif action == "hit3" and hero == "tangseng" and tick == 30:
                # D3：30 先 K_i 召唤水幻影（技能 index 2）——有幻影时
                # hit3 施法会 _command_shadow 联动（分身同步 shadow_hit3）。
                events.append(pg.event.Event(pg.KEYDOWN,key=pg.K_i))
                pressed = pg.K_i
            elif action == "hit2" and tick == (48 if interrupt else 68):
                # D2 松手：hurt 场景 48 提前松手（36 切 hit2 后蓄力
                # 37-47 共 11 ticks 未满 → Role2Bullet1、不扣蓝）；
                # double 场景 68 松手（蓄力 37-67 共 31 ticks ≥30 蓄满 →
                # Role2Bullet2、扣蓝 20）。request_tang_release 只置标记，
                # 结算发生在下一帧帧事件，松手时点留 1 tick 余量。
                events.append(pg.event.Event(pg.KEYUP,key=pg.K_j))
                held[pg.K_j] = False
            elif action == "hurt" and tick == 25:
                # C2 hurt 目标场景：先行走（移动中受击专项）。
                events.append(pg.event.Event(pg.KEYDOWN,key=pg.K_a))
                held[pg.K_a] = True
            elif action == "hurt" and tick == 42:
                # 42 移动中受击：hurt 播 15 帧（42-56）→ hurt_timer 到期
                # 恢复，held 继续按住 → 恢复后应回到 walk。
                p.take_damage(20, p.x - 40)
            elif action == "hurt" and tick == 47 and interrupt:
                # hurt 场景（九场景第二列）：hurt 中段再受击 → hurt 重播
                # （restart，hurt_timer 刷新）→ 更晚恢复。
                p.take_damage(20, p.x - 40)
            elif (cast_key and hero == "tangseng" and action == "hit4"
                  and tick == cast_tick+10 and not interrupt):
                # 水魔爆两段用法：引导帧 10–41 内再按一次引爆
                events.append(pg.event.Event(pg.KEYDOWN,key=cast_key))
                pressed = cast_key
            elif pressed:
                events.append(pg.event.Event(pg.KEYUP,key=pressed))
                pressed = ()
            app.update(1/24,held,events)
            # D1/D2：hit1 帧 7 / hit2 帧 2 松手结算 spawn 弹体——弹道进入
            # world.projectiles，循环内标记"曾经增长"（弹体 life 到期会被
            # world 清理，len 可能回落）。
            if len(app.battle.projectiles) > n_projectiles:
                bullets_seen.append(True)
            # D3：分身联动记录——本体 hit3 施法后 _command_shadow 设置
            # shadow.action="hit3" 并清空 p.shadow 指针（1227-1238），
            # 幻影本体在 p.shadows 列表继续由 _update_shadow 推进。
            candidates = list(getattr(p, "shadows", ()) or ())
            ptr = getattr(p, "shadow", None)
            if ptr is not None:
                candidates.append(ptr)
            for sh in candidates:
                if getattr(sh, "action", "") == "hit3":
                    shadow_hit3.append(sh.action_frames)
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
    if action in ("jump1", "jump2", "jump3"):
        # 旧 clip 双拍/跳帧真值：唐僧 jump2 的 11 帧位实际显示 9 个
        # （f0 起始缺席、f7 跳帧、f5/f10 双拍——与 wait 91→89 同构）；
        # 骨骼路径 11 帧位在战斗 check 管线全见，此处留 2 帧余量口径。
        assert observed <= set(range(frames))
        if hero == "wukong":
            # 悟空 jump2 是 P3A 提名的骨骼动作（17/17 之一），非旧停帧；
            # 只断言帧号不越界（帧位覆盖由悟空侧验收管）。
            assert observed and observed <= set(range(frames))
        elif not interrupt:
            # 帧位覆盖只在非打断场景断言；44 受击打断属正确行为，
            # 实际播出的帧数由下方连续段断言管。
            assert len(observed) >= frames - 2, (sorted(observed), frames)
        if action in ("jump1", "jump3"):
            assert any(t[1] == ("hurt" if interrupt else "jump2")
                       for t in trace[42:])
        else:
            # C1 jump2 场景：二段跳链断言——42 起手后 jump2 单连续段播放
            # 11 帧，播完停 jump3 且不再重播（红线：防二次空翻）；hurt 场景
            # 空中受击打断 → hurt → 落地恢复行走。
            clips = [(i, t[1]) for i, t in enumerate(trace)]
            jumps2 = [i for i, c in clips if c == "jump2"]
            assert jumps2, "jump2 never played"
            start = jumps2[0]
            assert jumps2 == list(range(start, start + len(jumps2))), \
                "jump2 replayed after interruption"
            if interrupt:
                assert any(t[1] == "hurt" for t in trace)
                # jump2 场景无移动输入：受击打断后落地恢复 wait。
                assert any(t[1] == "wait" for t in trace[start + len(jumps2):])
            else:
                assert trace[start + len(jumps2) + 1][1] == "jump3", \
                    trace[start:start + len(jumps2) + 2]
                assert not any(t[1] == "jump2"
                               for t in trace[start + len(jumps2):]), \
                    "second somersault replayed"
                assert trace[-1][1] == "wait", trace[-3:]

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
            elif action == "hurt":
                # C2 专项：移动中受击（42）→ hurt 恒定姿势 → hurt_timer
                # 15 ticks 到期恢复 → held 继续按住 → 恢复行走；interrupt
                # = hurt 中段（47）再受击 → hurt 重播（restart）→ 更晚
                # 恢复。遮挡专项（cloth749 前后双实例层序）由战斗 check
                # still 对照验证；flash 透传沿 B3 链路。
                seq = [t[2] for t in trace if t[1] == "hurt"]
                assert seq and set(seq) <= set(range(frames))
                if not interrupt:
                    assert len(set(seq)) >= frames - 2, \
                        (sorted(set(seq)), frames)
                    # 受击在 42 的 update 前生效：hurt 占 42-57 共 16 tick
                    # （15 帧尾帧双拍），58 恢复 walk。
                    assert trace[58][1] != "hurt", trace[55:60]
                    assert any(t[1] == "walk" for t in trace[58:70]), \
                        [t[1] for t in trace[56:70]]
                else:
                    # 47 再受击：hurt 段延长（重播），57 时仍在 hurt。
                    assert trace[57][1] == "hurt", trace[54:59]
                    assert trace[-1][1] == "walk", trace[-4:]
                    assert flash_seen, "skeletal draw never received flash"
            elif action == "hit1":
                # D1：普攻起手。帧位留 2 帧余量（旧 clip 双拍先例）；
                # 帧序连续不回绕（一次性动作非循环）；帧 7 spawn_bullet
                # Role2Bullet1 = 攻击判定时刻（data/actions.json events），
                # 以 world.projectiles 曾增长为证（三模式同为 world 行为
                # 回归对照）；f11 end fallback：held 无按键 → 恢复 wait。
                seq = [t[2] for t in trace if t[1] == "hit1"]
                assert seq and set(seq) <= set(range(frames))
                assert len(set(seq)) >= frames - 2, (sorted(set(seq)), frames)
                assert seq == sorted(seq), ("hit1 replayed", seq)
                t7 = [t for t in trace if t[1] == "hit1" and t[2] == 7]
                assert t7, "hit1 frame 7 (spawn_bullet) never shown"
                assert bullets_seen, "Role2Bullet1 not spawned at frame 7"
                assert trace[-1][1] == "wait", trace[-4:]
            elif action == "hit3":
                # D3：玄冰阵 48 帧。帧序连续不回绕、帧位余量口径；
                # f15 tang_aoe 法阵进 world.projectiles（bullets_seen）；
                # 分身联动：30 K_i 召唤 → 35 K_u 施法 → _command_shadow
                # 同步 shadow_hit3（action_frames 推进过即联动生效）；
                # f48 fallback → wait。幻影绘制保留旧资源（roadmap
                # line 11 既定），不在断言面。
                seq = [t[2] for t in trace if t[1] == "hit3"]
                assert seq and set(seq) <= set(range(frames))
                assert len(set(seq)) >= frames - 2, (sorted(set(seq)), frames)
                assert seq == sorted(seq), ("hit3 replayed", seq)
                assert bullets_seen, "tang_aoe (frame 15) never spawned"
                assert shadow_hit3, "shadow never synced to hit3"
                assert trace[-1][1] == "wait", trace[-4:]
            elif action == "hit2":
                # D2：hit1→hit2 蓄力衔接（f2 charge_check 切入）+ f1 冻结
                # 长停（f1 占多 tick 属正确行为）+ 后续帧连续不回绕。
                # 切换边界：double 蓄满 68 松手 → 扣蓝 20（Bullet2 路径）；
                # hurt 场景 48 提前松手 → 不扣蓝（Bullet1 路径）+ 52 受击
                # 打断后半段 → hurt → wait 恢复。弹体对照以 mp 差值为准
                # （扣蓝仅发生在 charged 分支）。
                seq = [t[2] for t in trace if t[1] == "hit2"]
                assert seq and set(seq) <= set(range(frames))
                assert len(set(seq)) >= frames - 2, (sorted(set(seq)), frames)
                tail = [f for f in seq if f != 1]
                assert tail == sorted(tail), ("hit2 replayed", tail)
                assert bullets_seen, "tang bullet not spawned on release"
                if not interrupt:
                    assert mp0 - p.mp == 20, (mp0, p.mp)
                else:
                    assert mp0 == p.mp, (mp0, p.mp)
                    assert any(t[1] == "hurt" for t in trace)
                    assert flash_seen, "skeletal draw never received flash"
                assert trace[-1][1] == "wait", trace[-4:]
            elif action == "wait":
                # 旧 wait 播放器对两个帧位双拍（帧 7/28 被邻帧遮蔽，
                # 91 帧位实际显示 89 个）；逐帧内容核验属战斗 check 管线，
                # 这里只断言循环真实发生且帧号不越界。
                assert len(observed) >= 85 and observed <= set(range(frames))
            else:
                assert observed == set(range(frames))
        else:
            # 对照英雄（悟空）保持被动：不得出现目标动作的任何帧。
            # wait/walk/run/hurt 例外：待机/移动同名，且 hurt 场景的受击
            # 编排对两名英雄同时生效（悟空自己也会受击进入 hurt），隔离性
            # 由 run() 的跨模式 trace 等值断言保证。
            assert not observed or action in ("wait", "walk", "run", "hurt")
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
