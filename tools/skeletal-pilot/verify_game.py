"""Headless single-action pilot verification.

Runs from any cwd with the repo's Python; SDL dummy drivers are set here so
no window is needed. The pilot config and its placeholder assets live in
<stash>/original-pilot/; the stash root comes from SKELETAL_STASH or the
repo's parent directory.
"""

import os
from pathlib import Path
import sys
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

from game.app import GameApp
from game.save import default_player

STASH = Path(os.environ.get("SKELETAL_STASH") or REPO.parent / "spine-animation-stash")


def pixel_set(surface):
    return set(zip(*[iter(pygame.image.tobytes(surface, "RGBA"))] * 4))


load_image = pygame.image.load


def load_without_old_jump2(path):
    if "/sprites/wukong/jump2/" in str(path).replace("\\", "/"):
        raise FileNotFoundError(path)
    return load_image(path)


with patch.object(pygame.image, "load", side_effect=load_without_old_jump2):
    app = GameApp(headless=True, audio=False, skeletal_pilot_path=STASH / "original-pilot" / "game-pilot.json")
app.start_battle(saved_player=default_player())
player = app.battle.player
assert player.hero == "wukong"
clip = app.assets.clips["wukong/jump2"]
assert not clip.frames and clip.frame_count == 10 and clip.duration == 10 / 24
player.on_ground = True
for action in ("jump1", "jump2"):
    player.can_next = True
    player.jump()
    assert player.anim.clip.name == f"wukong/{action}"
player.anim.update(8 / 24)
before = (player.anim.clip, player.anim.frame_index, player.anim.time, player.vy, player.jumps)
player.facing = -1
player.weapon_id = 0
amber = player._snapshot_body()
player.weapon_id = 1
mint = player._snapshot_body()
assert amber is not None and mint is not None
assert (255, 177, 53, 255) in pixel_set(amber)
assert (80, 230, 161, 255) in pixel_set(mint)
player.facing = 1
flipped = player._snapshot_body()
assert flipped is not None and pygame.image.tobytes(flipped, "RGBA") != pygame.image.tobytes(mint, "RGBA")
flash = pygame.Surface((360, 360), pygame.SRCALPHA)
player._draw_actor(flash, 180, 180, 128, (30, 0, 0))
assert any(r == 110 and g == 230 and b == 161 and 0 < a <= 128 for r, g, b, a in pixel_set(flash))
assert before == (player.anim.clip, player.anim.frame_index, player.anim.time, player.vy, player.jumps)
player.anim.play(player._clip("wait"), restart=True)
old = player._snapshot_body()
assert old is not None and (80, 230, 161, 255) not in pixel_set(old)
print("jump1 -> jump2 -> wait, skins, mirror, flash and fade, stable gameplay state")