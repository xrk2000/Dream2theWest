"""Headless injection harness for the monster/6 hit2 skeletal switch.

Spawns the boss directly (bypassing the stop gates), plays hit2 and checks:
the rig owns the body, the excluded PNGs stay unloaded, facing flips, drawing
never mutates logic state, other actions fall back to the PNG path, and the
full draw pass survives the empty-frames clip.

Run from any cwd with the repo's Python; SDL dummy drivers are set here.
"""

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

app = GameApp(headless=True, audio=False, level_id="1-1",
              skeletal_monster_path=STASH / "monster-pilot" / "monster-pilot.json")
app.start_battle(saved_player=default_player())
world = getattr(app.battle, "world", app.battle)
rig = app.assets.skeletal_monster
assert rig is not None
player = app.battle.player

m = world.spawn_minion(6, player.x + 220, None)
assert m is not None and m.type == 6

# hit2 plays through the rig; its PNGs were excluded from loading.
m._play("hit2")
assert not app.assets.clips["monster/6/hit2"].frames
assert len(app.assets.clips["monster/6/walk"].frames) > 0
for _ in range(6):
    app.update(1 / 60, dict.fromkeys(range(512), False), [])
assert m.action == "hit2" and m.frame > 1

snap = pygame.Surface((815, 423), pygame.SRCALPHA)
assert rig.draw(m, snap, 400, 300, 255)
pixels = pygame.image.tobytes(snap, "RGBA")
assert any(pixels[p + 3] >= 8 for p in range(0, len(pixels), 4))

m.facing = 1
flipped = pygame.Surface((815, 423), pygame.SRCALPHA)
rig.draw(m, flipped, 400, 300, 255)
assert pygame.image.tobytes(flipped, "RGBA") != pixels
m.facing = -1

# Drawing must not touch logic state.
before = (m.frame, m.action)
for _ in range(5):
    rig.draw(m, snap, 400, 300, 128)
assert (m.frame, m.action) == before

# Full draw pass survives the empty-frames clip via the skeletal branch.
app.draw()

# Other actions fall back to the PNG path; hit2 takes over again after.
m._play("walk")
assert not rig.will_draw(m)
m._play("hurt")
assert not rig.will_draw(m)
m._play("hit2")
assert rig.will_draw(m)
assert rig.draw(m, snap, 400, 300, 120)

print("monster pilot: injection draw, facing flip, logic independence, "
      "state switching, empty-frames draw pass")