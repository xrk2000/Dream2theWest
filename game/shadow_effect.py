"""Optional SWF crops for Tang's shadow split (silhouette clips).

The shadow's own Animation still drives frame timing; this module only
replaces the blit in Player.draw_shadow. Each clip keeps its own switch
and pinned manifest hash:

- shadow_walk  (symbol 1050): ZMXY_SHADOW_WALK   (C1, 16 frames)
- shadow_hit3  (symbol 1081): ZMXY_SHADOW_HIT3   (C2, 50 frames)
- shadow_hit5  (symbol 1131): ZMXY_SHADOW_HIT5   (C3, 50 frames)
"""
from functools import lru_cache
import os

import pygame

from .effect_registry import EFFECTS, load_frames


_SPECS = {key: EFFECTS[key] for key in ('shadow_walk', 'shadow_hit3', 'shadow_hit5')}


@lru_cache(maxsize=4)
def _load(folder, manifest):
    return load_frames(folder, manifest)


@lru_cache(maxsize=64)
def _flip(folder, manifest, frame):
    frames = _load(folder, manifest)
    entry = frames.get(frame)
    if not entry:
        return {}
    img, (px, py) = entry
    # draw_shadow legacy order: base first, flip on demand (no scaling).
    return {"left": img, "right": pygame.transform.flip(img, True, False),
            "pivot": (px, py), "width": img.get_width()}


def draw_shadow_clip(surface, clip_name, frame, facing_positive,
                     x, y, camera_x):
    """Blit like Player.draw_shadow: flip when facing>0 (reverse of
    Projectile's rule), anchor = exported pivot, no scaling."""
    spec = _SPECS.get(clip_name)
    if spec is None:
        return False
    name, manifest = spec
    folder = os.environ.get(name)
    if not folder:
        return False
    art = _flip(folder, manifest, frame)
    if not art:
        return False
    img = art["right" if facing_positive else "left"]
    px, py = art["pivot"]
    if facing_positive:
        px = art["width"] - px
    surface.blit(img, (round(x - camera_x - px), round(y - py)))
    return True
