"""Render a monster action using game time. Cache only static attachment swaps.

Design (roadmap §3): the rig owns only the configured monster type/action;
everything else falls back to the PNG path untouched. Logic time stays on the
game side -- the pose is a pure function of the monster's logical frame, facing
and alpha, and drawing never mutates monster state.

Performance: when the exported animation only swaps or hides attachments
(no bone/color curves and no additive blend), every layer render is static, so
prepare() pre-renders all attachments at clip load and a frame draw is a
handful of cached blits (~0.2 ms) instead of a full-canvas raster (~6.7 ms,
measured). Additive-blend rigs replay frozen geometry through BlendSnapshot so
background-dependent blending composites onto the live scene; fade (alpha<255)
composites once before applying alpha so overlaps keep single-layer opacity.
Rigs outside those fast paths render per pose on the fly.
"""

import json
import math
import sys
from pathlib import Path

import pygame

from .skeletal_raster_native import NativeRaster

def _static_swaps(animation):
    return (set(animation) <= {"slots"} and
            all(set(track) <= {"attachment"} for track in animation.get("slots", {}).values()))


class SkeletalMonsterRig:
    def __init__(self, config_path):
        config_path = Path(config_path).resolve()
        config = json.loads(config_path.read_text(encoding="utf-8"))
        root = config_path.parent
        runtime = config.get("runtime")
        if runtime is None:
            # 缺省使用入仓的 vendor 副本；配置项保留为实验覆盖入口。
            runtime = Path(__file__).resolve().parents[1] / "third_party" / "rigby2d"
        else:
            runtime = (root / runtime).resolve()
        sys.path.insert(0, str(runtime))
        try:
            from rigby2d import (AnimationState, Atlas, Pose, RegionLookup,
                                 RenderOutput, load_skeleton)
        finally:
            sys.path.remove(str(runtime))

        atlas_file = root / config["atlas"]
        atlas = Atlas.parse(atlas_file.read_text(encoding="utf-8"))
        self.skeleton = load_skeleton((root / config["skeleton"]).read_bytes())
        self.lookup = RegionLookup(self.skeleton, atlas)
        self.pose = Pose(self.skeleton)
        self.output = RenderOutput()
        self.make_state = AnimationState
        self._pose_cls = Pose
        self.clip_name = config["clip"]
        self.action = self.clip_name.rsplit("/", 1)[-1]
        self.animation = config.get("animation", self.action)
        self.enemy_type = int(config["type"])
        self.raster = NativeRaster(root / config["library"], {
            index: (pygame.image.load(str(atlas_file.parent / page.name)),
                    page.pma)
            for index, page in enumerate(atlas.pages)
        })
        if self.clip_name != f"monster/{self.enemy_type}/{self.action}":
            raise ValueError("Monster type and clip disagree")
        data = json.loads((root / config["skeleton"]).read_bytes())
        self.additive = any(slot.blend == "additive" for slot in self.skeleton.slots)
        self.static = not self.additive and _static_swaps(data["animations"][self.animation])
        self.cache = {}

    def prepare(self, clip):
        self.width, self.height = clip.width, clip.height
        self.cache.clear()
        if self.static:
            for index, slot in enumerate(self.skeleton.slots):
                for name in slot.attachments:
                    surface, box = self._render_attachment(index, name)
                    if box:
                        self.cache[index, name] = (surface.subsurface(box).copy(), *box[:2])

    def _render_attachment(self, index, attachment_name):
        pose = self._pose_cls(self.skeleton)
        pose.attachment[:] = [None] * len(pose.attachment)
        pose.attachment[index] = attachment_name
        batches = self.output.build(pose, self.lookup,
                                    transform=(1, 0, -1, self.height))
        surface = pygame.Surface((self.width, self.height), pygame.SRCALPHA)
        self.raster.draw(surface, batches)
        # 三角形顶点并集即绘制区域（内容必在其内），免像素扫描。
        min_x, min_y, max_x, max_y = self.width, self.height, -1.0, -1.0
        for batch in batches:
            points = batch.points
            for i in range(0, len(points), 2):
                x, y = points[i], points[i + 1]
                min_x = min(min_x, x)
                min_y = min(min_y, y)
                max_x = max(max_x, x)
                max_y = max(max_y, y)
        if max_x < min_x:
            return surface, None
        x0 = max(0, int(math.floor(min_x)))
        y0 = max(0, int(math.floor(min_y)))
        x1 = min(self.width, int(math.ceil(max_x)))
        y1 = min(self.height, int(math.ceil(max_y)))
        return surface, (x0, y0, x1 - x0, y1 - y0) if x1 > x0 and y1 > y0 else None

    def will_draw(self, monster) -> bool:
        """True when the rig owns this monster's body for the current frame."""
        return (getattr(monster, "type", None) == self.enemy_type
                and getattr(monster, "action", None) == self.action)

    def draw(self, monster, surface, sx, sy, alpha) -> bool:
        if not self.will_draw(monster):
            return False
        clip = monster._clip(monster.action)
        frame = min(max(int(monster.frame) - 1, 0), clip.frame_count - 1)
        state = self.make_state(self.skeleton)
        state.set_animation(0, self.animation, False, 0)
        state.update(frame / 24.0)
        state.apply(self.pose)
        right = monster.facing > 0
        # Fade the composed image once to preserve opacity at overlaps.
        if not self.static or alpha < 255:
            return self._draw_pose(monster, surface, sx, sy, alpha)
        layers = []
        for index in self.pose.draw_order:
            attachment = self.pose.slot_attachment(index)
            if attachment is not None:
                layer = self.cache.get((index, attachment.name))
                if layer is None:
                    return self._draw_pose(monster, surface, sx, sy, alpha)
                layers.append(layer)
        ax = clip.width - clip.anchor_x if right else clip.anchor_x
        base_x, base_y = round(sx - ax), round(sy - clip.anchor_y)
        for crop, ox, oy in layers:
            if right:
                crop = pygame.transform.flip(crop, True, False)
                ox = clip.width - ox - crop.get_width()
            surface.blit(crop, (base_x + ox, base_y + oy))
        return True

    def _draw_pose(self, monster, surface, sx, sy, alpha):
        clip = monster._clip(monster.action)
        if self.additive:
            from .skeletal_snapshot import BlendSnapshot
            right = monster.facing > 0
            ax = clip.width - clip.anchor_x if right else clip.anchor_x
            transform = (-1 if right else 1, clip.width if right else 0, -1, clip.height)
            batches = self.output.build(self.pose, self.lookup, transform=transform)
            BlendSnapshot(self.raster, batches, (clip.width, clip.height)).draw(
                surface, (round(sx - ax), round(sy - clip.anchor_y)), alpha)
            return True
        batches = self.output.build(self.pose, self.lookup,
                                    transform=(1, 0, -1, self.height))
        body = pygame.Surface((self.width, self.height), pygame.SRCALPHA)
        self.raster.draw(body, batches)
        ax = clip.anchor_x
        if monster.facing > 0:
            body = pygame.transform.flip(body, True, False)
            ax = clip.width - ax
        if alpha < 255:
            body.set_alpha(alpha)
        surface.blit(body, (round(sx - ax), round(sy - clip.anchor_y)))
        return True
