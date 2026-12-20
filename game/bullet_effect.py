"""Optional SWF crop for Tang's basic bolt (bullet_role2_1, symbol 611).

Projectile owns motion and timing; this module only replaces the single
frame blit. Independent switch: ZMXY_BULLET_ROLE2_1 (never reuse the
column/round switches or their pinned hashes).
"""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path

import pygame


# Role_v7 symbol 611, 1 frame. Pin manifest and texture digests together.
_MANIFEST = "afe0358ef0b9005c155cc37c2022d9b5f6d2e36c79cfc928a157e762512f15f6"


@lru_cache(maxsize=2)
def _load(folder):
    try:
        root = Path(folder)
        raw = (root / "meta.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != _MANIFEST:
            return {}
        item = json.loads(raw)["1"]
        if item["png"] is None:
            return {}
        path = root / "attachments" / item["png"]
        if hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
            return {}
        image = pygame.image.load(str(path))
        if pygame.display.get_surface() is not None:
            image = image.convert_alpha()
        return image, item["pivot"]
    except (OSError, ValueError, pygame.error):
        return {}


@lru_cache(maxsize=8)
def _scaled(folder, sx, sy):
    """Scale then flip, exactly like the legacy native_art branch order."""
    entry = _load(folder)
    if not entry:
        return {}
    img, (px, py) = entry
    nw = max(1, round(img.get_width() * sx))
    nh = max(1, round(img.get_height() * sy))
    scaled = img if (nw, nh) == img.get_size() else \
        pygame.transform.smoothscale(img, (nw, nh))
    return {"left": scaled, "right": pygame.transform.flip(scaled, True, False),
            "pivot": (px * sx, py * sy)}


def draw_bullet(surface, flipped, x, y, sx, sy):
    folder = os.environ.get("ZMXY_BULLET_ROLE2_1")
    if not folder:
        return False
    art = _scaled(folder, sx, sy)
    if not art:
        return False
    img = art["right" if flipped else "left"]
    px, py = art["pivot"]
    if flipped:
        px = img.get_width() - px
    surface.blit(img, (round(x - px), round(y - py)))
    return True
