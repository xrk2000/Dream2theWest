"""Run an offscreen preview with a local Rigby2D checkout."""

import argparse
import math
from pathlib import Path
from statistics import median
import sys
from time import perf_counter

import pygame

from .skeletal_raster import draw_batches


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path, help="Directory containing rigby2d/")
    parser.add_argument("skeleton", type=Path)
    parser.add_argument("atlas", type=Path)
    parser.add_argument("animation")
    parser.add_argument("output", type=Path, help="Output PNG contact sheet")
    parser.add_argument("--skin")
    parser.add_argument("--frames", type=int, default=12)
    parser.add_argument("--scale", type=float, default=0.5)
    parser.add_argument("--mirror", action="store_true")
    parser.add_argument("--backend", choices=("reference", "numpy", "native"), default="reference")
    parser.add_argument("--native-library", type=Path)
    args = parser.parse_args()
    if args.frames < 1 or not math.isfinite(args.scale) or args.scale <= 0:
        parser.error("frames and scale must be positive")
    if not (args.runtime / "rigby2d" / "__init__.py").is_file():
        parser.error("runtime must contain the Rigby2D Python package")
    if args.backend == "native" and args.native_library is None:
        parser.error("native backend requires --native-library")

    sys.path.insert(0, str(args.runtime.resolve()))
    from rigby2d import AnimationState, Atlas, Pose, RegionLookup, RenderOutput, load_skeleton

    skeleton = load_skeleton(args.skeleton.read_bytes())
    atlas = Atlas.parse(args.atlas.read_text(encoding="utf-8"))
    lookup = RegionLookup(skeleton, atlas)
    pages = {
        index: (pygame.image.load(str(args.atlas.parent / page.name)), page.pma)
        for index, page in enumerate(atlas.pages)
    }
    rasterize = draw_batches
    if args.backend == "numpy":
        from . import skeletal_raster_numpy

        pages = skeletal_raster_numpy.prepare_pages(pages)
        rasterize = skeletal_raster_numpy.draw_batches
    elif args.backend == "native":
        from .skeletal_raster_native import NativeRaster

        rasterize = NativeRaster(args.native_library, pages).draw
    pose = Pose(skeleton)
    if args.skin:
        pose.skin = skeleton.find_skin(args.skin)
        if pose.skin is None:
            parser.error(f"unknown skin: {args.skin}")
    if not any(animation.name == args.animation for animation in skeleton.animations):
        parser.error(f"unknown animation: {args.animation}")
    state = AnimationState(skeleton)
    state.set_animation(0, args.animation, True, 0)
    renderer = RenderOutput()
    size = 256
    columns = min(4, args.frames)
    sheet = pygame.Surface((columns * size, math.ceil(args.frames / columns) * size))
    frame = pygame.Surface((size, size))
    background = (39, 45, 51)
    sheet.fill(background)
    frame.fill(background)
    empty = pygame.image.tobytes(frame, "RGB")
    distinct = set()
    elapsed = []
    for index in range(args.frames):
        frame.fill(background)
        start = perf_counter()
        state.update(1 / 24)
        state.apply(pose)
        scale_x = -args.scale if args.mirror else args.scale
        batches = renderer.build(pose, lookup, transform=(scale_x, 128, -args.scale, 200))
        if args.backend == "native":
            rasterize(frame, batches)
        else:
            rasterize(frame, batches, pages)
        elapsed.append((perf_counter() - start) * 1000)
        pixels = pygame.image.tobytes(frame, "RGB")
        if pixels != empty:
            distinct.add(pixels)
        sheet.blit(frame, (index % columns * size, index // columns * size))
    if not distinct:
        parser.error("no visible pixels, check skin and scale")
    pygame.image.save(sheet, str(args.output))
    p95 = sorted(elapsed)[math.ceil(len(elapsed) * 0.95) - 1]
    print(f"{args.frames} frames at {size}x{size}, {len(distinct)} distinct visible poses")
    print(f"Update + geometry + raster, median {median(elapsed):.2f} ms, P95 {p95:.2f} ms")


if __name__ == "__main__":
    main()
