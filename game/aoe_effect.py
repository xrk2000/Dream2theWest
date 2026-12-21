"""Optional SWF crops for Tang's frost ring (bullet_role2_3, symbol 604).

Projectile owns the 46-frame static body, hit identity switching, screen
shake and all combat timing; this module only replaces the per-frame
blit. Independent switch: ZMXY_BULLET_ROLE2_3 (never reuse the round /
column / bolt switches or their pinned hashes).
"""
from functools import lru_cache
import os

import pygame

from .effect_registry import EFFECTS, load_frames


_SWITCH, _MANIFEST = EFFECTS["bullet_role2_3"]


@lru_cache(maxsize=2)
def _load(folder):
    return load_frames(folder, _MANIFEST)


@lru_cache(maxsize=256)
def _scaled(folder, frame, sx, sy):
    """Scale then flip, exactly like the legacy native_art branch order."""
    frames = _load(folder)
    entry = frames.get(frame)
    if not entry:
        return {}
    img, (px, py) = entry
    nw = max(1, round(img.get_width() * sx))
    nh = max(1, round(img.get_height() * sy))
    scaled = img if (nw, nh) == img.get_size() else \
        pygame.transform.smoothscale(img, (nw, nh))
    return {"left": scaled, "right": pygame.transform.flip(scaled, True, False),
            "pivot": (px * sx, py * sy)}


def draw_aoe(surface, frame, flipped, x, y, sx, sy):
    folder = os.environ.get(_SWITCH)
    if not folder:
        return False
    art = _scaled(folder, frame, sx, sy)
    if not art:
        return False
    img = art["right" if flipped else "left"]
    px, py = art["pivot"]
    if flipped:
        px = img.get_width() - px
    surface.blit(img, (round(x - px), round(y - py)))
    return True
