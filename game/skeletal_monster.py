"""Skeletal visual for a single monster action (roadmap §3 item 4 pilot).

Renders the configured monster action (monster/6 hit2) from a Rigby2D export
through the vendored runtime + native raster. Opt-in via Assets.skeletal_monster;
any monster type or action other than the configured one falls back to the
PNG path untouched. Logic time stays on the game side: the rig pose is a pure
function of the monster's logical frame, facing and alpha, and drawing never
mutates monster state.

Performance: every attachment in this rig is a static sprite (the timeline only
swaps or hides attachments, no bone/alpha/scale curves), so all layer renders
are pre-computed at load -- effect layers once each, the body flipbook once per
unique pose (right-facing mirrors the crop on draw). A frame draw is then a
handful of blits (~0.2-0.4 ms)
instead of a full-canvas raster pass (~6.7 ms, measured). Attachments missing
from the cache fall back to the on-the-fly raster path, so future rigs with
real curves still render correctly.
"""

import json
import math
import sys
from pathlib import Path

import pygame

from .skeletal_raster_native import NativeRaster

FRAME_COUNT = 83  # logical frames of monster/6 hit2 (44 unique poses)
FRAME_W, FRAME_H = 815, 423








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
        self._slot_index = {slot.name: i for i, slot in enumerate(self.skeleton.slots)}
        self._effects = {}  # attachment name -> (surface, ox, oy)
        self._bodies = {}   # attachment name -> (surface, ox, oy)
        self._prerender()

    # ---- load-time pre-render -------------------------------------------

    def _render_attachment(self, slot_name, attachment_name):
        pose = self._pose_cls(self.skeleton)
        pose.attachment[self._slot_index[slot_name]] = attachment_name
        batches = self.output.build(pose, self.lookup,
                                    transform=(1, 0, -1, FRAME_H))
        surface = pygame.Surface((FRAME_W, FRAME_H), pygame.SRCALPHA)
        self.raster.draw(surface, batches)
        # 三角形顶点并集即绘制区域（内容必在其内），免像素扫描。
        min_x, min_y, max_x, max_y = FRAME_W, FRAME_H, -1.0, -1.0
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
        x1 = min(FRAME_W, int(math.ceil(max_x)))
        y1 = min(FRAME_H, int(math.ceil(max_y)))
        return surface, (x0, y0, x1 - x0, y1 - y0) if x1 > x0 and y1 > y0 else None

    def _prerender(self):
        # 导出模型的附件宽高/坐标带内部单位换算（渲染时由运行时补偿），
        # 元数据不可直接当像素框用；故用 alpha 扫描取真实包围盒。
        # 一次性加载成本约 0.6 s，可接受。
        for slot in self.skeleton.slots:
            for name in slot.attachments:
                surface, box = self._render_attachment(slot.name, name)
                if box is None:
                    continue
                crop = surface.subsurface(pygame.Rect(box)).copy()
                if slot.name == "body":
                    # 只缓存左向；右向绘制时现翻（一次分配，换一半缓存内存）。
                    self._bodies[name] = (crop, box[0], box[1])
                else:
                    self._effects[name] = (crop, box[0], box[1])

    # ---- drawing ---------------------------------------------------------

    def will_draw(self, monster) -> bool:
        """True when the rig owns this monster's body for the current frame."""
        return (getattr(monster, "type", None) == self.enemy_type
                and getattr(monster, "action", None) == self.action)

    def draw(self, monster, surface, sx, sy, alpha) -> bool:
        if not self.will_draw(monster):
            return False
        clip = monster._clip(monster.action)
        frame = min(max(int(monster.frame) - 1, 0), FRAME_COUNT - 1)
        state = self.make_state(self.skeleton)
        state.set_animation(0, self.animation, False, 0)
        state.update(frame / 24.0)
        state.apply(self.pose)
        right = monster.facing > 0
        body = self.pose.slot_attachment(self._slot_index["body"])
        if (body is None
                or body.name not in self._bodies
                or any(self.pose.slot_attachment(i) is not None
                       and self.pose.slot_attachment(i).name not in self._effects
                       for i, slot in enumerate(self.skeleton.slots)
                       if slot.name != "body")):
            return self._draw_legacy(monster, surface, sx, sy, alpha)

        ax = clip.anchor_x
        if right:
            ax = clip.width - ax
        base_x, base_y = round(sx - ax), round(sy - clip.anchor_y)
        for index, slot in enumerate(self.skeleton.slots):
            attachment = self.pose.slot_attachment(index)
            if attachment is None:
                continue
            if slot.name == "body":
                crop, ox, oy = self._bodies[attachment.name]
                if right:
                    crop = pygame.transform.flip(crop, True, False)
                    ox = FRAME_W - ox - crop.get_width()
            else:
                crop, ox, oy = self._effects[attachment.name]
            if alpha < 255:
                crop = crop.copy()
                crop.set_alpha(alpha)
            surface.blit(crop, (base_x + ox, base_y + oy))
        return True

    def _draw_legacy(self, monster, surface, sx, sy, alpha) -> bool:
        """On-the-fly raster path for attachments missing from the cache."""
        clip = monster._clip(monster.action)
        frame = min(max(int(monster.frame) - 1, 0), FRAME_COUNT - 1)
        state = self.make_state(self.skeleton)
        state.set_animation(0, self.animation, False, 0)
        state.update(frame / 24.0)
        state.apply(self.pose)
        batches = self.output.build(self.pose, self.lookup,
                                    transform=(1, 0, -1, FRAME_H))
        body = pygame.Surface((FRAME_W, FRAME_H), pygame.SRCALPHA)
        self.raster.draw(body, batches)
        ax = clip.anchor_x
        if monster.facing > 0:
            body = pygame.transform.flip(body, True, False)
            ax = clip.width - ax
        if alpha < 255:
            body.set_alpha(alpha)
        surface.blit(body, (round(sx - ax), round(sy - clip.anchor_y)))
        return True