"""Optional SWF crops for Tang's bolts (single-frame projectiles).

Projectile owns motion and timing; this module only replaces the single
frame blit. Each clip keeps its own switch and pinned manifest hash —
never reuse another clip's switch, folder or digest:

- bullet_role2_1 (symbol 611): ZMXY_BULLET_ROLE2_1
- bullet_role2_2 (symbol 608): ZMXY_BULLET_ROLE2_2
"""
from functools import lru_cache
import os

import pygame

from .effect_registry import EFFECTS, load_frames


_SPECS = {key: EFFECTS[key] for key in ('bullet_role2_1', 'bullet_role2_2')}


@lru_cache(maxsize=4)
def _load(folder, manifest):
    return load_frames(folder, manifest).get(1, {})


@lru_cache(maxsize=16)
def _scaled(folder, manifest, sx, sy):
    """Scale then flip, exactly like the legacy native_art branch order."""
    entry = _load(folder, manifest)
    if not entry:
        return {}
    img, (px, py) = entry
    nw = max(1, round(img.get_width() * sx))
    nh = max(1, round(img.get_height() * sy))
    scaled = img if (nw, nh) == img.get_size() else \
        pygame.transform.smoothscale(img, (nw, nh))
    return {"left": scaled, "right": pygame.transform.flip(scaled, True, False),
            "pivot": (px * sx, py * sy)}


def draw_bullet(surface, clip_name, flipped, x, y, sx, sy):
    spec = _SPECS.get(clip_name)
    if spec is None:
        return False
    name, manifest = spec
    folder = os.environ.get(name)
    if not folder:
        return False
    art = _scaled(folder, manifest, sx, sy)
    if not art:
        return False
    img = art["right" if flipped else "left"]
    px, py = art["pivot"]
    if flipped:
        px = img.get_width() - px
    surface.blit(img, (round(x - px), round(y - py)))
    return True
