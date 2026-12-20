"""Optional SWF crops for Tang's bolts (single-frame projectiles).

Projectile owns motion and timing; this module only replaces the single
frame blit. Each clip keeps its own switch and pinned manifest hash —
never reuse another clip's switch, folder or digest:

- bullet_role2_1 (symbol 611): ZMXY_BULLET_ROLE2_1
- bullet_role2_2 (symbol 608): ZMXY_BULLET_ROLE2_2
"""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path

import pygame


# Role_v7 clip manifests: symbol → (switch env var, meta.json sha256).
_SPECS = {
    "bullet_role2_1": (
        "ZMXY_BULLET_ROLE2_1",
        "afe0358ef0b9005c155cc37c2022d9b5f6d2e36c79cfc928a157e762512f15f6",
    ),
    "bullet_role2_2": (
        "ZMXY_BULLET_ROLE2_2",
        "c12b5d1581a2a1872d537a7e81f48144d6f59e16226fa1a75c48e4f439a7ff66",
    ),
}


@lru_cache(maxsize=4)
def _load(folder, manifest):
    try:
        root = Path(folder)
        raw = (root / "meta.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != manifest:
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
