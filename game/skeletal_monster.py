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

# 骨骼动画在导出时按固定帧率烘焙（swf_rig 强制 plan fps=24，游戏侧
# ANIM_FPS 亦为 24）。state.update() 用 帧号/该帧率 把游戏逻辑帧映射到
# 骨骼时间轴；三者一旦不一致，姿态就会与游戏帧错位。集中为一个常量，
# 改任意一处前必须先核对另外两处。
RIG_FPS = 24.0


def _static_swaps(animation):
    return (set(animation) <= {"slots"} and
            all(set(track) <= {"attachment"} for track in animation.get("slots", {}).values()))


class SkeletalMonsterRig:
    def __init__(self, config, base_dir=None):
        if isinstance(config, (str, Path)):
            cfg_path = Path(config).resolve()
            config = json.loads(cfg_path.read_text(encoding="utf-8"))
            root = Path(base_dir).resolve() if base_dir is not None else cfg_path.parent
        else:
            if base_dir is None:
                raise ValueError("inline config requires base_dir")
            root = Path(base_dir).resolve()
        self.root = root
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
        skeleton_bytes = (root / config["skeleton"]).read_bytes()
        self.skeleton = load_skeleton(skeleton_bytes)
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
        data = json.loads(skeleton_bytes)
        self.additive = any(slot.blend == "additive" for slot in self.skeleton.slots)
        self.static = not self.additive and _static_swaps(data["animations"][self.animation])
        if self.static and len(self.skeleton.skins) > 1:
            # 预渲染缓存只按默认皮肤烘焙；多皮肤 rig 若走缓存路径会把
            # 所有皮肤画成默认皮肤。退回逐帧整图合成，保证正确性。
            self.static = False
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
        # Offline renderers pass raw artwork indices without gameplay variants.
        if (getattr(monster, "action_spec", None) or {}).get("frame_variants"):
            frame = monster._display_frame_index(clip)
        else:
            frame = min(max(int(monster.frame) - 1, 0), clip.frame_count - 1)
        state = self.make_state(self.skeleton)
        state.set_animation(0, self.animation, False, 0)
        state.update(frame / RIG_FPS)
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


class SkeletalMonsterRegistry:
    """Per-action registry of SkeletalMonsterRig keyed by monster/{type}/{action}.

    The master manifest references one config per action: a path (relative to the
    manifest directory) or an inline mapping. A failing entry — including a
    duplicate clip key — is recorded in ``errors`` and skipped so that action
    falls back to PNG (for duplicates the first rig wins). The host is
    expected to surface ``errors``; the production smoke requires it empty.
    An empty manifest keeps the plain PNG path.
    """

    def __init__(self, manifest_path):
        path = Path(manifest_path).resolve()
        data = json.loads(path.read_text(encoding="utf-8"))
        self.root = path.parent
        self.rigs: dict[str, SkeletalMonsterRig] = {}
        self.errors: list[dict] = []
        if isinstance(data, dict) and "rigs" in data:
            entries = data["rigs"]
        elif isinstance(data, list):
            entries = data
        else:
            entries = [data]
        for entry in entries:
            # 条目来自 json.loads，只可能是 str/dict；label 仅用于错误上报。
            if isinstance(entry, dict):
                label = entry.get("clip", "?")
            else:
                label = str(entry)
            try:
                if isinstance(entry, str):
                    rig = SkeletalMonsterRig((self.root / entry).resolve())
                else:
                    rig = SkeletalMonsterRig(entry, base_dir=self.root)
                if rig.clip_name in self.rigs:
                    raise ValueError(f"duplicate clip {rig.clip_name}")
                self.rigs[rig.clip_name] = rig
            except Exception as exc:  # 单条失败只回退该动作，不拖垮其余。
                self.errors.append({"entry": str(label), "error": str(exc)})

    def get(self, clip_name):
        return self.rigs.get(clip_name)

    # 单动作门面：清单只有一条记录时，让既有单 clip 工具（verify_monster、
    # probe_monster、release_check）无需改动即可继续工作。
    @property
    def clip_name(self):
        return next(iter(self.rigs)) if len(self.rigs) == 1 else None

    @property
    def action(self):
        rig = next(iter(self.rigs.values())) if len(self.rigs) == 1 else None
        return rig.action if rig is not None else None

    @property
    def enemy_type(self):
        rig = next(iter(self.rigs.values())) if len(self.rigs) == 1 else None
        return rig.enemy_type if rig is not None else None

    def _key(self, monster):
        return f"monster/{getattr(monster, 'type', None)}/{getattr(monster, 'action', None)}"

    def will_draw(self, monster) -> bool:
        return self._key(monster) in self.rigs

    def prepare(self, clip):
        rig = self.rigs.get(clip.name)
        if rig is not None:
            rig.prepare(clip)

    def draw(self, monster, surface, sx, sy, alpha) -> bool:
        rig = self.rigs.get(self._key(monster))
        if rig is None:
            return False
        return rig.draw(monster, surface, sx, sy, alpha)
