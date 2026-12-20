"""Optional SWF crops for Tang's shadow split (silhouette clips).

The shadow's own Animation still drives frame timing; this module only
replaces the blit in Player.draw_shadow. Each clip keeps its own switch
and pinned manifest hash:

- shadow_walk  (symbol 1050): ZMXY_SHADOW_WALK   (C1, 16 frames)
- shadow_hit3  (symbol 1081): ZMXY_SHADOW_HIT3   (C2, 50 frames)
- shadow_hit5  (symbol 1131): ZMXY_SHADOW_HIT5   (C3, 50 frames)
"""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path

import pygame


# Role_v7 clip manifests: symbol → (switch env var, meta.json sha256).
_SPECS = {
    "shadow_walk": (
        "ZMXY_SHADOW_WALK",
        "722c44a8c2481313948b8ef83a1748818dd72c61ec07dc7c088746460186fdc3",
    ),
    "shadow_hit3": (
        "ZMXY_SHADOW_HIT3",
        "53ab90b633fca7f44eb5a994ef7fe59b5540da47d95dde2a1e23104bcb33c384",
    ),
    "shadow_hit5": (
        "ZMXY_SHADOW_HIT5",
        "c4ff54fba2fba0dcd360d653fc4be710fd5b1144a0f1fed25055852f68e666bc",
    ),
}


@lru_cache(maxsize=4)
def _load(folder, manifest):
    try:
        root = Path(folder)
        raw = (root / "meta.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != manifest:
            return {}
        frames = {}
        for key, item in json.loads(raw).items():
            frame = int(key)
            if item["png"] is None:
                frames[frame] = None
                continue
            path = root / "attachments" / item["png"]
            if hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
                return {}
            image = pygame.image.load(str(path))
            if pygame.display.get_surface() is not None:
                image = image.convert_alpha()
            frames[frame] = image, item["pivot"]
        return frames
    except (OSError, ValueError, pygame.error):
        return {}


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
