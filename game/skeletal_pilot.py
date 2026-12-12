"""Opt-in player visual using a local Rigby2D export and native raster DLL.

试点边界（见 spine-animation-stash/animation-roadmap-todo.md §3）：

- 128×128 画框、锚点 (64, 112) 与 scale 1.5 为硬编码；正式素材的锚点与
  尺寸应取自 clip 的 anchor_x / anchor_y / colipse_bottom。
- ``set_animation`` 固定不循环；actions.loop 与图片 clip loop 不一致的
  动作（见施工审计）需分别处理循环语义。
- 姿态按 ``frame_index / fps`` 推进：导出动画时长必须与逻辑帧数对齐，
  否则尾帧 hold。
- 试点绘制接管 ``player._draw_actor`` 后**不再绘制换装（paperdoll）层**：
  只显示 config 中两套骨骼皮肤。这是试点边界而非回归；正式化时需要把
  装备层合成进骨骼渲染或叠加绘制。
"""

import json
import sys
from pathlib import Path

import pygame

from .skeletal_raster_native import NativeRaster


class SkeletalPilot:
    def __init__(self, config_path):
        config_path = config_path.resolve()
        config = json.loads(config_path.read_text(encoding="utf-8"))
        root = config_path.parent
        runtime = config.get("runtime")
        if runtime is None:
            # 缺省使用入仓的 vendor 副本；配置项保留为实验覆盖入口。
            runtime = Path(__file__).resolve().parents[1] / "third_party" / "rigby2d"
        else:
            runtime = (root / runtime).resolve()
        runtime = str(runtime)
        sys.path.insert(0, runtime)
        try:
            from rigby2d import AnimationState, Atlas, Pose, RegionLookup, RenderOutput, load_skeleton
        finally:
            sys.path.remove(runtime)

        atlas_file = root / config["atlas"]
        atlas = Atlas.parse(atlas_file.read_text(encoding="utf-8"))
        self.skeleton = load_skeleton((root / config["skeleton"]).read_bytes())
        self.lookup = RegionLookup(self.skeleton, atlas)
        self.pose = Pose(self.skeleton)
        self.output = RenderOutput()
        self.make_state = AnimationState
        self.move = config["animation"]
        self.additive = any(slot.blend == "additive" for slot in self.skeleton.slots)
        self.clip_name = config["clip"]
        if self.clip_name != "wukong/jump2":
            raise ValueError("The skeletal pilot supports only wukong/jump2")
        self.skins = [self.skeleton.find_skin(name) for name in config["skins"]]
        if len(self.skins) != 2 or any(skin is None for skin in self.skins):
            raise ValueError("Skeletal pilot requires two named skins")
        self.raster = NativeRaster(root / config["library"], {
            index: (pygame.image.load(str(atlas_file.parent / page.name)), page.pma)
            for index, page in enumerate(atlas.pages)
        })

    def _batches(self, animation, facing, weapon):
        self.pose.skin = self.skins[int(weapon) % len(self.skins)]
        state = self.make_state(self.skeleton)
        state.set_animation(0, self.move, False, 0)
        state.update(animation.frame_index / animation.clip.fps)
        state.apply(self.pose)
        scale_x = -1.5 if facing > 0 else 1.5
        return self.output.build(self.pose, self.lookup, transform=(scale_x, 64, -1.5, 112))

    def snapshot(self, animation, facing, weapon):
        from .skeletal_snapshot import BlendSnapshot
        return BlendSnapshot(self.raster, self._batches(animation, facing, weapon), (128, 128))

    def draw(self, target, animation, x, y, facing, weapon, alpha, flash):
        if animation.clip.name != self.clip_name:
            return False
        if self.additive:
            self.snapshot(animation, facing, weapon).draw(
                target, (round(x - 64), round(y - 112)), alpha, flash)
            return True
        frame = pygame.Surface((128, 128), pygame.SRCALPHA)
        batches = self._batches(animation, facing, weapon)
        self.raster.draw(frame, batches)
        if flash is not None:
            overlay = pygame.Surface(frame.get_size(), pygame.SRCALPHA)
            overlay.fill((*flash, 0))
            frame.blit(overlay, (0, 0), special_flags=pygame.BLEND_RGBA_ADD)
        if alpha < 255:
            frame.set_alpha(alpha)
        target.blit(frame, (round(x - 64), round(y - 112)))
        return True
