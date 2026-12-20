"""Optional SWF crops for the Tang heal angel effect (symbol 702, "cure").

The fx list entry (position/scale/ttl) and the 33-tick pending_cures
settlement stay on the legacy path; this module only replaces the blit
inside World.draw / Arena.draw fx loops. Single clip, own switch:

- cure (symbol 702): ZMXY_FX_CURE   (34 frames; scales 1.0 and 1.6x GXP)
"""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path

import pygame


# Role_v7 clip manifest: (switch env var, meta.json sha256).
_CURE = (
    "ZMXY_FX_CURE",
    "951dd93f0a0d28a561a0305c06d79db6690c58ac5ec5a50b808d7913bb39f28f",
)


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


@lru_cache(maxsize=128)
def _variant(folder, manifest, frame, flip, sx, sy):
    """Scale first, then flip — same order as the legacy fx loop."""
    frames = _load(folder, manifest)
    entry = frames.get(frame)
    if not entry:
        return {}
    img, (px, py) = entry
    ax, ay = px * sx, py * sy
    if (sx, sy) != (1.0, 1.0):
        img = pygame.transform.smoothscale(
            img, (max(1, round(img.get_width() * sx)),
                  max(1, round(img.get_height() * sy))))
    if flip:
        img = pygame.transform.flip(img, True, False)
        ax = img.get_width() - ax
    return {"img": img, "ax": ax, "ay": ay}


def draw_cure(surface, frame, flipped, x, y, camera_x, sx=1.0, sy=1.0):
    name, manifest = _CURE
    folder = os.environ.get(name)
    if not folder:
        return False
    art = _variant(folder, manifest, frame, flipped, sx, sy)
    if not art:
        return False
    surface.blit(art["img"], (round(x - camera_x - art["ax"]),
                              round(y - art["ay"])))
    return True
