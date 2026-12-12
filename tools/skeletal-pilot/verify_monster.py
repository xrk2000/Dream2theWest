"""Headless injection harness for the monster/6 hit2 skeletal switch.

Spawns the boss directly (bypassing the stop gates), plays hit2 and checks:
the rig owns the body, the excluded PNGs stay unloaded, facing flips, drawing
never mutates logic state, other actions fall back to the PNG path, and the
full draw pass survives the empty-frames clip.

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
walk_clip = f"monster/{enemy_type}/walk"

app = GameApp(headless=True, audio=False, level_id="1-1",
              skeletal_monster_path=CONFIG)
app.start_battle(saved_player=default_player())
world = getattr(app.battle, "world", app.battle)
rig = app.assets.skeletal_monster
assert rig is not None
player = app.battle.player

m = world.spawn_minion(enemy_type, player.x + 120, None)
assert m is not None and m.type == enemy_type
# 冻结 AI：注入场景只看绘制与逻辑时间，不让 AI 抢动作。
m._think = lambda: None

# hit2 plays through the rig; its PNGs were excluded from loading.
m._play(rig.action)
assert not app.assets.clips[clip_name].frames
assert len(app.assets.clips[walk_clip].frames) > 0
for _ in range(6):
    app.update(1 / 60, dict.fromkeys(range(512), False), [])
assert m.action == rig.action and m.frame > 1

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

# Other actions fall back to the PNG path; hit2 takes over again after.
m._play("walk")
assert not rig.will_draw(m)
app.draw()
m._play("hurt")
assert not rig.will_draw(m)
app.draw()
m._play(rig.action)
assert rig.will_draw(m)
assert rig.draw(m, snap, clip.anchor_x, clip.anchor_y, 120)

print("monster pilot: injection draw, facing flip, logic independence, "
      "state switching, empty-frames draw pass")
