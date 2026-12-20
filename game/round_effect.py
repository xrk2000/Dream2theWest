"""Optional SWF attachment for the first phase of Tang's water burst."""
import hashlib
import json
import os
from pathlib import Path

import pygame


class RoundEffect:
    def __init__(self, folder):
        self.frames = {}
        self.draws = 0
        self.error = None
        if not folder:
            return
        try:
            root = Path(folder)
            meta = json.loads((root / "meta.json").read_bytes())
            frames = {}
            for frame in range(10, 43):
                item = meta[str(frame)]
                path = root / "attachments" / f"{frame}.png"
                if hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
                    raise ValueError(f"Bad attachment {frame}")
                image = pygame.image.load(str(path))
                if list(image.get_size()) != item["size"]:
                    raise ValueError(f"Bad dimensions {frame}")
                x, y = map(float, item["pivot"])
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
    return RoundEffect(os.environ.get("ZMXY_ROUND_MC"))
