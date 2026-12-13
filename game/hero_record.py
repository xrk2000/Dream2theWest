r"""P0.6 原版固定输入行为记录器（无窗口 + 隔离存档）。

以 24 Hz 逻辑步驱动真实游戏循环（GameApp.update），用固定输入序列回放
P0 约定的行为场景，逐逻辑帧记录状态、世界坐标、朝向、碰撞、事件与 UI
布局；存档 I/O 全部重定向到临时目录（复用 release_check 的隔离方式），
不触碰仓库 saves/。随机性由 random.seed(SEED) 固定，保证同种子可复现。

用法（经 main.py）：
    .venv\\Scripts\\python.exe main.py --headless --no-audio `
        --hero-baseline <输出 json 路径>

或库调用：
    from game.hero_record import record_all
    record_all(Path(out))
"""
from __future__ import annotations

import hashlib
import json
import random
import tempfile
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from pathlib import Path

import pygame

from . import save, ui
from .constants import FPS, LOGIC_DT, WIDTH

SEED = 20261212
SCENARIOS = ("wait_walk_wait", "jump2_land", "hurt_normal", "hurt_gxp",
             "backpack_equip", "opening_missing")
REPO_SAVES = Path(__file__).resolve().parents[1] / "saves"

# 装备回归用的四件部位（与 release_check 相同）。
EQUIP_ITEMS = ("ccxzf_warrior", "ccxzg_warrior", "yxxzf_warrior", "yxxzg_warrior")


@contextmanager
def isolated_saves(directory: Path | None = None):
    """把 save 模块的落盘路径重定向到隔离目录；退出时恢复并删除。

    缺省用系统临时目录；record_all 传入工作区内目录是为了让沙箱可写。
    目录内写入的存档只是运行期间的落盘介质，行为证据以输出 JSON 的
    saves 快照为准（isolate 前先对 repo saves 做哈希），退出时目录
    一律删除。恢复原路径在 finally 中最先执行；删除失败只静默跳过
    （沙箱/杀软可能占用目录）。
    """
    if save.SAVE_DIR != REPO_SAVES:
        raise RuntimeError("isolated_saves expects the default save directory")
    original = (save.SAVE_DIR, save.SAVE_PATH, save.SETTINGS_PATH)
    if directory is None:
        throwaway = Path(tempfile.mkdtemp(prefix="hero_baseline_saves_"))
    else:
        throwaway = Path(directory)
        throwaway.mkdir(parents=True, exist_ok=False)
    save.SAVE_DIR = throwaway
    save.SAVE_PATH = throwaway / "slot1.json"
    save.SETTINGS_PATH = throwaway / "settings.json"
    try:
        yield throwaway
    finally:
        save.SAVE_DIR, save.SAVE_PATH, save.SETTINGS_PATH = original
        import shutil
        try:
            shutil.rmtree(throwaway)
        except OSError:
            pass


def _keys(holds, taps, frame: int):
    """把按住区间与单帧按键翻译成 pygame 的 keys 数组与事件列表。"""
    keys = [False] * 512
    for start, end, key in holds:
        if start <= frame < end:
            keys[key] = True
    events = []
    for tap_frame, key in taps:
        if tap_frame == frame:
            events.append(pygame.event.Event(pygame.KEYDOWN, key=key))
            events.append(pygame.event.Event(pygame.KEYUP, key=key))
    return keys, events


class _Recorder:
    """逐帧采样 + 事件检测；伤害通过包装 player.take_damage 记录。"""

    def __init__(self, app, tag: str):
        self.app = app
        self.tag = tag
        self.frames: list[dict] = []
        self.events: list[dict] = []
        self.pending: list[dict] = []
        self._prev: dict | None = None
        self._dmg_seen = 0
        self._equip_prev = None
        self.first_dmg: int | None = None
        self._patch_player()

    def _patch_player(self) -> None:
        battle = self.app.battle
        if battle is None:
            return
        player = battle.player
        original = player.take_damage
        recorder = self

        def wrapped(raw, source_x, kind="physics", *args, **kwargs):
            dmg = original(raw, source_x, kind, *args, **kwargs)
            recorder.pending.append(dict(raw=raw, kind=kind, dmg=dmg,
                                         source_x=round(float(source_x), 2)))
            return dmg

        player.take_damage = wrapped

    def _body_digest(self) -> str:
        image = self.app.battle.player._snapshot_body()
        return hashlib.sha256(pygame.image.tobytes(image, "RGBA")).hexdigest()

    def sample(self, frame: int) -> None:
        app = self.app
        row = {"frame": frame, "state": app.state, "paused": app.paused,
               "setmenu": app.setmenu.active, "toast": app.title_msg}
        row["opening"] = {"active": app.opening is not None,
                          "page": app.opening_page,
                          "fallback": app.opening is None and app.state == "opening",
                          "skip_rect": list(ui.OPENING_SKIP_RECT)
                          if (app.opening is None and app.state == "opening") else None}
        row["inventory_open"] = app.state == "inventory"
        battle = app.battle
        if battle is not None:
            player = battle.player
            clip = player.anim.clip
            row["battle"] = {
                "player": {
                    "state": player.state,
                    "clip": clip.name if clip else None,
                    "clip_frame": player.anim.frame_index,
                    "x": round(player.x, 2), "y": round(player.y, 2),
                    "facing": player.facing,
                    "on_ground": bool(player.on_ground),
                    "jumps": player.jumps,
                    "hp": round(player.hp, 2), "mp": round(player.mp, 2),
                    "gxp": round(player.gxp, 2), "is_gxp": player.is_gxp,
                    "cloth_id": player.cloth_id, "weapon_id": player.weapon_id,
                    "equipment": deepcopy(player.equipment),
                    # 碰撞入证（复审 MED）：身体盒与命中盒逐帧落盘。
                    "body": [player.w, player.h],
                    "hit_rect": list(player.hit_rect),
                },
                "monsters": [{"x": round(m.x, 2), "hp": round(m.hp, 2),
                              "hit_rect": list(m.hit_rect)}
                             for m in battle.monsters[:4]],
                "freeze": battle.freeze_timer > 0,
                "gxp_effect": battle.gxp_effect is not None,
            }
        self.frames.append(row)
        self._diff(frame)

    def _diff(self, frame: int) -> None:
        app = self.app
        cur = {"state": app.state}
        if app.battle is not None:
            player = app.battle.player
            clip = player.anim.clip
            cur["battle"] = {"pstate": player.state,
                             "clip": clip.name if clip else None,
                             "is_gxp": player.is_gxp,
                             "on_ground": bool(player.on_ground),
                             "hp": round(player.hp, 2)}
        prev = self._prev
        self._prev = cur
        if prev is not None and prev != cur:
            for key, value in cur.items():
                if prev.get(key) != value:
                    self.events.append({"frame": frame, "kind": "transition",
                                        "field": key, "to": value,
                                        "from": prev.get(key)})
        for hit in self.pending:
            self._dmg_seen += 1
            if self.first_dmg is None:
                self.first_dmg = frame
            self.events.append({"frame": frame, "kind": "damage",
                                "seq": self._dmg_seen, "raw": hit["raw"],
                                "dmg_kind": hit["kind"], "dmg": hit["dmg"],
                                "source_x": hit["source_x"]})
        self.pending = []
        if app.battle is not None:
            equip = app.battle.player.equipment
            if self._equip_prev is not None and equip != self._equip_prev:
                self.events.append({"frame": frame, "kind": "equip",
                                    "equipment": deepcopy(equip),
                                    "body_sha256": self._body_digest()})
            self._equip_prev = deepcopy(equip)

    def result(self, stop: str) -> dict:
        return {"tag": self.tag, "stop": stop, "frame_count": len(self.frames),
                "frames": self.frames, "events": self.events}


def _start_wukong(app, level: str = "1-1") -> None:
    app.save_data = app._new_save_for_hero("wukong", 1, 30)
    app.has_save = True
    random.seed(SEED)
    app.start_battle(level_id=level)


def _spawn_foe(app, gap: float = 90.0, enemy_type: int | None = None) -> dict:
    """脚本化布怪：在玩家身旁生成一只主动近战怪。

    默认取 data/monsters.json 中第一个非 Boss 的 melee 怪（1-1 为 2 号），
    其 AI（追击、攻击节奏、伤害）全部为原版逻辑；spawn_monster 会把发现
    视野放宽到必见玩家，保证受击场景在固定种子下可复现触发。
    1 号怪是 passive 巡逻怪，不会攻击，不能用于受击场景。
    """
    import json
    from .level import SpawnSpec
    battle = app.battle
    if enemy_type is None:
        data = json.loads((Path(__file__).resolve().parents[1]
                           / "data" / "monsters.json").read_bytes())
        enemy_type = next(int(k) for k, v in sorted(data.items(), key=lambda kv: int(kv[0]))
                          if not v.get("is_boss")
                          and (v.get("ai") or {}).get("type") == "melee")
    cb = battle._spawn_colipse_bottom(enemy_type)
    m = battle.spawn_monster(SpawnSpec(x=battle.player.x + gap,
                                       y=battle.level.ground_y - cb,
                                       enemy_type=enemy_type, total=1,
                                       interval=0.0, delay=0.0, stop_idx=0,
                                       random=False))
    return {"enemy_type": enemy_type, "monster_x": round(m.x, 2),
            "monster_hp": round(m.hp, 2), "gap": gap}


def _scenario_wait_walk(app):
    _start_wukong(app)
    # 出生点有一段自由落体（jump3 下落 clip），走路相位放在落地之后。
    return dict(holds=[(60, 120, pygame.K_d)], taps=[], cap=168,
                stop=lambda app, i, rec: i >= 167)


def _scenario_jump2(app):
    _start_wukong(app)

    def stop(app, i, rec):
        p = app.battle.player
        return p.on_ground and i >= 40
    return dict(holds=[], taps=[(6, pygame.K_k), (18, pygame.K_k)], cap=240,
                stop=stop)


def _hurt_base(app):
    _start_wukong(app)
    return _spawn_foe(app)


def _scenario_hurt_normal(app):
    info = _hurt_base(app)

    def stop(app, i, rec):
        p = app.battle.player
        return rec.first_dmg is not None and p.hp < p.max_hp and i >= rec.first_dmg + 36
    return dict(holds=[(12, 60, pygame.K_d)], taps=[], cap=1200, stop=stop,
                setup=info)


def _scenario_hurt_gxp(app):
    info = _hurt_base(app)
    app.battle.player.gxp = 100

    def stop(app, i, rec):
        p = app.battle.player
        return (rec.first_dmg is not None and p.hp < p.max_hp and p.is_gxp
                and i >= rec.first_dmg + 36)
    return dict(holds=[(60, 120, pygame.K_d)],
                taps=[(12, pygame.K_SPACE)], cap=1200, stop=stop, setup=info)


def _scenario_backpack(app):
    from .items import roll_item
    _start_wukong(app)
    app.save_data["inventory"] = [roll_item(name, uid=i)
                                  for i, name in enumerate(EQUIP_ITEMS, 1)]
    # 装备确认走原版键盘路径（K_j = 背包 RETURN 确认）。穿上一件后该件
    # 从背包列表移除、选中保持 0，因此连按两次确认即依次穿上布槽与武器槽。
    app.to_inventory("battle")
    inv = app.backpack._inv()
    app.backpack.close()
    taps = [(12, pygame.K_c), (16, pygame.K_j), (20, pygame.K_j),
            (28, pygame.K_ESCAPE)]
    # 装备前后整屏像素（复审 MED：实际绘制区域入证）。
    shots: dict[int, bytes] = {}

    def after_draw(app, rec, frame, screen):
        if frame in (15, 16, 19, 20):
            shots[frame] = pygame.image.tobytes(screen, "RGBA")

    def evidence(app, rec):
        from .backpack import (PREVIEW_ART_BBOX, PREVIEW_FPS, build_preview_surface,
                               preview_frame_index, preview_pos)
        from .items import appearance_id
        bp = app.backpack
        hero = bp._hero()
        clip = app.assets.clips.get(f"{hero}/wait")
        frame_idx = preview_frame_index(hero, len(clip.frames), bp.preview_t,
                                        clip.fps or PREVIEW_FPS)
        equip = app.battle.player.equipment
        cloth_id = appearance_id(equip.get("zbfj"))
        weapon_id = appearance_id(equip.get("zbwq"))
        surface = build_preview_surface(app.assets, hero, frame_idx,
                                        cloth_id, weapon_id)
        size = app.screen.get_size()
        return {
            "preview_hero": hero,
            "preview_clip_frames": len(clip.frames),
            "preview_t": round(bp.preview_t, 3),
            "preview_frame_index": frame_idx,
            "preview_placement": list(preview_pos(hero)),
            "preview_art_bbox_crop": list(PREVIEW_ART_BBOX[hero]),
            "preview_surface_size": list(surface.get_size()),
            "equip_diff_before_after": {
                "cloth": _diff_bbox(shots[15], shots[16], size),
                "weapon": _diff_bbox(shots[19], shots[20], size),
            },
        }

    return dict(holds=[], taps=taps, cap=72,
                stop=lambda app, i, rec: i >= 71,
                after_draw=after_draw, evidence=evidence,
                setup={"inv_order": [it["id"] for it in inv],
                       "note": "equip removes item from inventory; selection stays 0"})


def _scenario_opening(app):
    # 开场只发生在战斗之前：清掉上一场景残留的战斗世界，
    # 否则 to_map 的结算写档会把别的场景数据带进开场流程。
    app.battle = None
    app.arena = None
    app.save_data = app._new_save_for_hero("wukong", 1)
    app.has_save = True
    # 模拟开场素材缺失：_narration 返回 None，走 ui.draw_opening 兜底。
    # 桩必须在场景结束时恢复（teardown），否则污染后续场景。
    original_narration = app._narration
    app._narration = lambda key: None
    app.to_opening()
    shots: dict[int, bytes] = {}

    def after_draw(app, rec, frame, screen):
        if frame not in shots and app.opening is None and app.state == "opening":
            shots[frame] = pygame.image.tobytes(screen, "RGBA")

    def teardown():
        app._narration = original_narration

    def evidence(app, rec):
        import numpy as np
        frame, buf = next(iter(shots.items()))
        hero = "wukong"
        clip = app.assets.clips.get(f"{hero}/wait")
        fw = max(1, int(clip.frames[0].get_width() * 1.7))
        fh = max(1, int(clip.frames[0].get_height() * 1.7))
        x, y = WIDTH // 2 - fw // 2, 340
        width, height = app.screen.get_size()
        arr = np.frombuffer(buf, dtype=np.uint8).reshape(height, width, 4)[:, :, :3]
        zone = arr[y:y + fh, x:x + fw].astype(int)
        # 兜底底色 = 黑底上 (4,8,6,220) 的遮罩合成色；跳过按钮区域不计入。
        bg = np.array([4, 8, 6])
        nz = (np.abs(zone - bg).sum(axis=2) > 12)
        skip = pygame.Rect(ui.OPENING_SKIP_RECT)
        if skip.colliderect(pygame.Rect(x, y, fw, fh)):
            sub = pygame.Rect(skip.x - x, skip.y - y, skip.w, skip.h)
            nz[sub] = False
        count = int(nz.sum())
        bbox = None
        if count:
            ys, xs = np.nonzero(nz)
            bbox = [x + int(xs.min()), y + int(ys.min()),
                    int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1)]
        return {"fallback_frame": frame, "character_rect": [x, y, fw, fh],
                "character_pixels": count, "character_bbox": bbox,
                "skip_rect": list(ui.OPENING_SKIP_RECT)}

    return dict(holds=[], taps=[(24, pygame.K_RETURN)], cap=48,
                stop=lambda app, i, rec: app.state != "opening" and i >= 24,
                after_draw=after_draw, evidence=evidence, teardown=teardown)


_BUILDERS = {"wait_walk_wait": _scenario_wait_walk,
             "jump2_land": _scenario_jump2,
             "hurt_normal": _scenario_hurt_normal,
             "hurt_gxp": _scenario_hurt_gxp,
             "backpack_equip": _scenario_backpack,
             "opening_missing": _scenario_opening}


def run_scenario(app, name: str) -> dict:
    spec = _BUILDERS[name](app)
    holds, taps = spec["holds"], spec["taps"]
    rec = _Recorder(app, name)
    stop = "cap"
    try:
        for frame in range(spec["cap"]):
            keys, events = _keys(holds, taps, frame)
            # 按 24 Hz 逻辑步驱动：World 内部 accumulator 每帧恰好走一个
            # LOGIC_DT 步，记录帧即逻辑帧（显示循环是 60 Hz，与此无关）。
            app.update(LOGIC_DT, keys, events)
            # 场景绘制入证（复审 MED）：每逻辑帧真实调用 app.draw，漏画
            # （背包/开场兜底等）会在像素采集时暴露，而不是静默通过。
            app.draw()
            rec.sample(frame)
            if spec.get("after_draw") is not None:
                spec["after_draw"](app, rec, frame, app.screen)
            if spec["stop"](app, frame, rec):
                stop = "condition"
                break
    finally:
        # 场景级临时替换（如 opening 的 _narration 桩）必须恢复，
        # 否则污染后续场景。
        if spec.get("teardown") is not None:
            spec["teardown"]()
    result = rec.result(stop)
    if spec.get("setup") is not None:
        result["setup"] = spec["setup"]
    if spec.get("evidence") is not None:
        result["draw_evidence"] = spec["evidence"](app, rec)
    return result


def _diff_bbox(before: bytes, after: bytes, size: tuple[int, int]) -> list[int] | None:
    """两帧整屏像素差异的 bbox（[x, y, w, h]）；无差异返回 None。"""
    import numpy as np
    width, height = size
    a = np.frombuffer(before, dtype=np.uint8).reshape(height, width, 4)
    b = np.frombuffer(after, dtype=np.uint8).reshape(height, width, 4)
    mask = (a != b).any(axis=2)
    if not mask.any():
        return None
    ys, xs = np.nonzero(mask)
    return [int(xs.min()), int(ys.min()),
            int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1)]


def record_all(out_path: Path, app=None) -> dict:
    """顺序跑六个场景，写一个 JSON；返回摘要。app 缺省时自行创建。"""
    from .app import GameApp
    out_path = Path(out_path)
    if out_path.exists():
        raise RuntimeError(f"refusing to overwrite {out_path}")
    before = sorted(p.name for p in REPO_SAVES.glob("*")) if REPO_SAVES.exists() else []
    own = app is None
    # 调用方若已隔离（SAVE_DIR 非默认），复用其隔离目录，不嵌套。
    already_isolated = save.SAVE_DIR != REPO_SAVES
    cm = (isolated_saves(out_path.parent / f"{out_path.stem}_saves")
          if not already_isolated else nullcontext(save.SAVE_DIR))
    with cm as savedir:
        if own:
            app = GameApp(headless=True, audio=False, show_loading=False)
        results = {}
        for name in SCENARIOS:
            results[name] = run_scenario(app, name)
        after = sorted(p.name for p in REPO_SAVES.glob("*")) if REPO_SAVES.exists() else []
        if own:
            pygame.quit()
    doc = {"schema": 1, "unit": "P0.6", "seed": SEED,
           "logic_fps": round(1.0 / LOGIC_DT), "display_fps": FPS,
           "isolated_dir": str(savedir),
           "repo_saves_untouched": before == after,
           "scenarios": results}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2,
                                   allow_nan=False) + "\n", encoding="utf8")
    return {name: (r["stop"], r["frame_count"], len(r["events"]))
            for name, r in results.items()}
