"""Optional SWF attachment for the first phase of Tang's water burst."""
import os

import pygame

from .effect_registry import EFFECTS, read_frames


class RoundEffect:
    def __init__(self, folder):
        self.frames = {}
        self.draws = 0
        self.error = None
        if not folder:
            return
        try:
            frames = read_frames(folder, EFFECTS["round_mc"].manifest)
            for frame, (image, (x, y)) in frames.items():
                frames[frame] = (image, pygame.transform.flip(image, True, False), x, y)
            self.frames = frames
        except (OSError, ValueError, KeyError, TypeError, pygame.error) as exc:
            self.error = str(exc)

    def draw(self, surface, frame, origin, offset, facing, camera_x):
        if frame not in self.frames:
            return False
        left, right, px, py = self.frames[frame]
        # The SWF pivot already includes the local placement and filter padding.
        x = origin[0] - facing * abs(offset[0]) - camera_x
        y = origin[1] - offset[1]
        if facing > 0:
            px = left.get_width() - px
        surface.blit(right if facing > 0 else left, (round(x - px), round(y - py)))
        self.draws += 1
        return True


def load_round_effect():
    return RoundEffect(os.environ.get(EFFECTS["round_mc"].switch))
