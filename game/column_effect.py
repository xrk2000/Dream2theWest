"""Optional SWF crops for Tang's water burst. Projectile owns timing."""
from functools import lru_cache
import os

import pygame

from .effect_registry import EFFECTS, load_frames


_SWITCH, _MANIFEST = EFFECTS["hit4_falldown"]


@lru_cache(maxsize=2)
def _load(folder):
    frames = load_frames(folder, _MANIFEST)
    for frame, art in frames.items():
        if art is not None:
            image, pivot = art
            frames[frame] = image, pygame.transform.flip(image, True, False), pivot
    return frames


def draw_column(surface, frame, flipped, x, y):
    folder = os.environ.get(_SWITCH)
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
