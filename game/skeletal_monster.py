"""Skeletal visual for a single monster action (roadmap §3 item 4 pilot).

Renders the configured monster action (monster/6 hit2) from a Rigby2D export
through the vendored runtime + native raster. Opt-in via Assets.skeletal_monster;
any monster type or action other than the configured one falls back to the
PNG path untouched. Logic time stays on the game side: the rig pose is a pure
function of the monster's logical frame, facing and alpha, and drawing never
mutates monster state.
"""

import json
import sys
from pathlib import Path

import pygame

from .skeletal_raster_native import NativeRaster

FRAME_COUNT = 83  # logical frames of monster/6 hit2 (44 unique poses)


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
        self.clip_name = config["clip"]
        self.action = self.clip_name.rsplit("/", 1)[-1]
        self.animation = config.get("animation", self.action)
        self.enemy_type = int(config["type"])
        self.raster = NativeRaster(root / config["library"], {
            index: (pygame.image.load(str(atlas_file.parent / page.name)),
                    page.pma)
            for index, page in enumerate(atlas.pages)
        })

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
        batches = self.output.build(self.pose, self.lookup,
                                    transform=(1, 0, -1, 423))
        body = pygame.Surface((815, 423), pygame.SRCALPHA)
        self.raster.draw(body, batches)
        ax = clip.anchor_x
        if monster.facing > 0:
            body = pygame.transform.flip(body, True, False)
            ax = clip.width - ax
        if alpha < 255:
            body.set_alpha(alpha)
        surface.blit(body, (round(sx - ax), round(sy - clip.anchor_y)))
        return True