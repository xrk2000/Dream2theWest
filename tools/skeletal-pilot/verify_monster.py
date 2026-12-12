"""Headless injection harness for a monster action's skeletal switch.

The monster/action come from the config (argv[1] or
SKELETAL_MONSTER_CONFIG; defaults to the monster/6 hit2 pilot). Spawns the
boss directly (bypassing the stop gates), plays the migrated action and
checks: the rig owns the body, the excluded PNGs stay unloaded, facing
flips, drawing never mutates logic state, other actions fall back to the PNG
path, and the full draw pass survives the empty-frames clip.

Run from any cwd with the repo's Python; SDL dummy drivers are set here.
"""

import json
import os
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

from game.app import GameApp
from game.save import default_player

STASH = Path(os.environ.get("SKELETAL_STASH") or REPO.parent / "spine-animation-stash")

# 配置可经 argv[1] 或 SKELETAL_MONSTER_CONFIG 覆盖（怪物 6 为默认值）。
CONFIG = Path(sys.argv[1] if len(sys.argv) > 1
              else os.environ.get("SKELETAL_MONSTER_CONFIG")
              or STASH / "monster-pilot" / "experiments" / "monster-pilot.json")
cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
clip_name = cfg["clip"]
enemy_type = int(cfg["type"])

app = GameApp(headless=True, audio=False, level_id="1-1",
              skeletal_monster_path=CONFIG)
app.start_battle(saved_player=default_player())
world = getattr(app.battle, "world", app.battle)
sm = app.assets.skeletal_monster
assert sm is not None
# 注册表按动作取对应 rig；兼容旧式单 rig 对象。
rig = sm.get(clip_name) if hasattr(sm, "get") else sm
assert rig is not None
player = app.battle.player

m = world.spawn_minion(enemy_type, player.x + 120, None)
assert m is not None and m.type == enemy_type
# 冻结 AI：注入场景只看绘制与逻辑时间，不让 AI 抢动作。
m._think = lambda: None

# 迁移动作走骨骼（其 PNG 被排除）；其余动作应保留 PNG。
m._play(rig.action)
assert not app.assets.clips[clip_name].frames
# 不硬编码 walk：存在任一非迁移且有帧图的动作即可（供回退检查）。
# clip 可能不在 manifest（健壮性），统一走 _has_frames 判空。
def _has_frames(name: str) -> bool:
    clip = app.assets.clips.get(name)
    return clip is not None and bool(clip.frames)


assert any(_has_frames(f"monster/{enemy_type}/{a}")
           for a in m.actions if a != rig.action)
manifest = json.loads((REPO / "assets" / "manifest.json").read_bytes())["clips"]
loop = bool(manifest.get(clip_name, {}).get("loop", False))
fc = app.assets.clips[clip_name].frame_count
# 循环动作跑满至少两个周期仍不退出；单帧动作（frames=1）frame 恒为 1。
# 一个周期 = fc 帧 @24fps，折合 update(1/60) 调用 fc*60/24 次；取两个周期
# 再加 6 次余量，逻辑 tick = 2*fc + 2，frame 落在 3，避免恰好停在周期
# 边界（frame==1）导致 frame > 1 断言误报。
if loop:
    updates = int(fc * 60 / 24) * 2 + 6
else:
    updates = 6
for _ in range(updates):
    app.update(1 / 60, dict.fromkeys(range(512), False), [])
assert m.action == rig.action
if fc == 1:
    assert m.frame == 1
else:
    assert m.frame > 1

clip = m._clip(rig.action)
snap = pygame.Surface((clip.width, clip.height), pygame.SRCALPHA)
assert rig.draw(m, snap, clip.anchor_x, clip.anchor_y, 255)
pixels = pygame.image.tobytes(snap, "RGBA")
assert any(pixels[p + 3] >= 8 for p in range(0, len(pixels), 4))

m.facing = 1
app.draw()
flipped = pygame.Surface((clip.width, clip.height), pygame.SRCALPHA)
rig.draw(m, flipped, clip.anchor_x, clip.anchor_y, 255)
assert pygame.image.tobytes(flipped, "RGBA") != pixels
m.facing = -1

# Drawing must not touch logic state.
before = (m.frame, m.action)
for _ in range(5):
    rig.draw(m, snap, clip.anchor_x, clip.anchor_y, 128)
assert (m.frame, m.action) == before

# Full draw pass survives the empty-frames clip via the skeletal branch.
app.draw()

# 其它动作回退到 PNG 路径；骨骼动作随后重新接管。
# 回退样本：现存、有帧图、未被接管且非目标本身（不硬编码 walk）。
fallback = next((a for a in ("hurt", "wait", "walk")
                 if a != rig.action and a in m.actions
                 and _has_frames(f"monster/{enemy_type}/{a}")), None)
assert fallback, "no non-migrated action with PNG frames for fallback check"
m._play(fallback)
assert not rig.will_draw(m)
app.draw()
m._play(rig.action)
assert rig.will_draw(m)
assert rig.draw(m, snap, clip.anchor_x, clip.anchor_y, 120)

print("monster pilot: injection draw, facing flip, logic independence, "
      "state switching, empty-frames draw pass")
