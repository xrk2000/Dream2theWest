"""Defer background-dependent blends until the scene is available."""
from dataclasses import dataclass, replace

import pygame


@dataclass(frozen=True)
class FrozenBatch:
    page: int
    blend: str
    points: tuple
    indices: tuple
    attributes: tuple


class BlendSnapshot:
    """Freeze geometry, not scene pixels. The owning raster retains the atlas."""

    def __init__(self, raster, batches, size):
        self.raster = raster
        self.size = size
        self.batches = tuple(FrozenBatch(b.page, b.blend, tuple(b.points),
                                         tuple(b.indices), tuple(b.attributes))
                             for b in batches)

    def coverage(self):
        """Only for glow silhouettes, where emitted light contributes coverage."""
        mask = pygame.Surface(self.size, pygame.SRCALPHA)
        self.raster.draw(mask, [replace(b, blend="normal") if b.blend == "additive" else b
                                for b in self.batches])
        return mask

    def draw(self, target, pos, alpha=255, flash=None):
        if alpha <= 0:
            return
        if target.get_flags() & pygame.SRCALPHA:
            raise ValueError("Replay additive snapshots onto the final opaque scene")
        rect = pygame.Rect(pos, self.size)
        visible = target.get_clip().clip(rect)
        if not visible:
            return
        scene = pygame.Surface(self.size)
        local = visible.move(-rect.x, -rect.y)
        scene.set_clip(local)
        scene.blit(target, local, visible)
        self.raster.draw(scene, self.batches)
        if flash:
            light = self.coverage()
            light.fill((255, 255, 255), special_flags=pygame.BLEND_RGB_MAX)
            light.fill((*flash, 0), special_flags=pygame.BLEND_RGB_MULT)
            scene.blit(light.premul_alpha(), (0, 0), special_flags=pygame.BLEND_RGB_ADD)
        if alpha < 255:
            scene.set_alpha(alpha)
        target.blit(scene, visible, local)
