"""Optional SWF crops for Tang's water burst. Projectile owns timing."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path

import pygame


# Role_v7 symbol 657. Pin pivots, empty frames and texture digests together.
_MANIFEST = "263e6bb1737a9a067f9be36beae8e95fb93ca57ee0b776dd0a586b7534da1884"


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
            frames[frame] = image, pygame.transform.flip(image, True, False), item["pivot"]
        return frames
    except (OSError, ValueError, pygame.error):
        return {}


def draw_column(surface, frame, flipped, x, y):
    folder = os.environ.get("ZMXY_HIT4_COLUMN")
    if not folder:
        return False
    frames = _load(folder)
    if frame not in frames:
        return False
    if frames[frame] is not None:
        left, right, (px, py) = frames[frame]
        if flipped:
            px = left.get_width() - px
        surface.blit(right if flipped else left, (round(x - px), round(y - py)))
    return True
