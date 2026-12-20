"""Optional SWF crops for Tang's frost ring (bullet_role2_3, symbol 604).

Projectile owns the 46-frame static body, hit identity switching, screen
shake and all combat timing; this module only replaces the per-frame
blit. Independent switch: ZMXY_BULLET_ROLE2_3 (never reuse the round /
column / bolt switches or their pinned hashes).
"""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path

import pygame


# Role_v7 symbol 604, 46 frames. Pin manifest and texture digests together.
_MANIFEST = "be91e8720bacafc5ecb76f121a88ada66134877069667efebc194f9c239fff1f"


@lru_cache(maxsize=2)
def _load(folder):
    try:
        root = Path(folder)
        raw = (root / "meta.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != _MANIFEST:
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
    folder = os.environ.get("ZMXY_BULLET_ROLE2_3")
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
