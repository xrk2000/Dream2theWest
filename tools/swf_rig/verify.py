"""Compare three independent views: unsplit SWF, Rigby runtime and game PNG."""
import hashlib
import sys
from types import SimpleNamespace

import numpy as np
import pygame

from .movie import check
from .render import Track
from .scene import REPO, clip_info, read, write


def monster_renderer(job, plan):
    from game.skeletal_monster import SkeletalMonsterRig

    rig = SkeletalMonsterRig(job / "monster-pilot.json")
    width, height = plan["canvas"]
    ax, ay = plan["anchor"]
    clip = SimpleNamespace(width=width, height=height, frame_count=plan["frames"],
                           anchor_x=ax, anchor_y=ay)
    actor = SimpleNamespace(type=rig.enemy_type, action=rig.action, _clip=lambda _: clip)
    rig.prepare(clip)

    def draw(index, right):
        # Additive 槽位必须合成到不透明场景（BlendSnapshot 语义）。
        target = pygame.Surface((width, height), 0 if rig.additive else pygame.SRCALPHA)
        actor.frame, actor.facing = index+1, 1 if right else -1
        check(rig.draw(actor, target, width-ax if right else ax, ay, 255), "Rig declined clip")
        return target
    return draw, bool(rig.additive)


def preview_renderer(job, plan):
    from game.skeletal_raster_native import NativeRaster

    sys.path.insert(0, str(REPO / "third_party/rigby2d"))
    try:
        from rigby2d import AnimationState, Atlas, Pose, RegionLookup, RenderOutput, load_skeleton
    finally:
        sys.path.pop(0)
    config = read(job / "preview.json")
    atlas = Atlas.parse((job / config["atlas"]).read_text(encoding="utf8"))
    skeleton = load_skeleton((job / config["skeleton"]).read_bytes())
    lookup = RegionLookup(skeleton, atlas)
    raster = NativeRaster(job / config["library"], {
        i: (pygame.image.load(job / p.name), p.pma) for i, p in enumerate(atlas.pages)})
    output = RenderOutput()
    additive = any(slot.blend == "additive" for slot in skeleton.slots)

    def draw(index, right):
        pose, state = Pose(skeleton), AnimationState(skeleton)
        state.set_animation(0, config["animation"], False, 0)
        state.update(index/plan["fps"])
        state.apply(pose)
        w, h = plan["canvas"]
        # Additive 槽位必须合成到不透明目标，对比口径与 monster_renderer 一致。
        target = pygame.Surface((w, h), 0 if additive else pygame.SRCALPHA)
        transform = (-1, w, -1, h) if right else (1, 0, -1, h)
        raster.draw(target, output.build(pose, lookup, transform=transform))
        return target
    return draw, bool(additive)


def difference(a, b, rgb_only=False):
    # Premultiplied RGB on black plus alpha. Ignore undefined RGB in transparent pixels.
    # Additive 对比仅取 RGB：合成参考轨道在透明画布上烘焙 ADD 会留下不透明黑
    # （合成目标缺失的已知伪影），加色渲染里黑=零，只有颜色内容可比。
    def channels(s):
        if not s.get_flags() & pygame.SRCALPHA:
            staged = pygame.Surface(s.get_size(), pygame.SRCALPHA)
            staged.blit(s, (0, 0))
            s = staged
        rgba = np.frombuffer(pygame.image.tobytes(s, "RGBA_PREMULT"), np.uint8).reshape(-1, 4)
        return rgba[:, :3] if rgb_only else rgba
    delta = np.abs(channels(a).astype(np.int16) - channels(b))
    error = delta.max(axis=1)
    return dict(max=int(error.max()), over32=int((error > 32).sum()), mae=round(float(delta.mean()), 5))


def game_paths(plan, variant):
    clip = plan["clip"]
    paths = clip_info(clip)["frames"]
    table = None
    if clip.startswith("monster/"):
        _, mid, action = clip.split("/")
        spec = read(REPO / "data/monsters.json")[mid]["actions"].get(action, {})
        variants = spec.get("frame_variants") or {}
        table = variants.get(variant) or variants.get("wukong")
    if not table:
        check(len(paths) == plan["frames"], "Need an explicit logical-to-display mapping")
        table = list(range(1, len(paths)+1))
    check(len(table) == plan["frames"] and all(1 <= i <= len(paths) for i in table),
          "Invalid display mapping")
    return [REPO / "assets" / paths[i-1] for i in table]


def compare(job, plan, out, variant):
    build = read(job / "build.json")
    for name, digest in {**build["sha256"], **build.get("reference_sha256", {})}.items():
        check(hashlib.sha256((job / name).read_bytes()).hexdigest() == digest, f"Changed export: {name}")
    ref = build["tracks"][0]
    track = Track(job, ref["sid"], ref["sequence"])
    monster = plan["clip"].startswith("monster/")
    if monster:
        draw, additive = monster_renderer(job, plan)
    else:
        draw, additive = preview_renderer(job, plan)
    paths = game_paths(plan, variant)
    size = tuple(plan["canvas"])
    rows = []
    samples = {}
    n = plan["frames"]
    picks = {round(i*(n-1)/4) for i in range(5)}
    worst, prev = -1, None
    for i, path in enumerate(paths):
        original = pygame.image.load(path)
        check(original.get_size() == size, f"Wrong game PNG size {path}")
        rendered, mirrored = draw(i, False), draw(i, True)
        source = pygame.Surface(size, pygame.SRCALPHA)
        crop = track.crop(track.sequence[i])
        bounds = None
        if crop:
            image, x, y = crop
            bounds = image.get_rect(topleft=(x, y))
            source.blit(image, (x, y))
        row = dict(frame=i+1, source=plan["frame_map"][i], png=path.name,
                   swf_bounds=list(bounds) if bounds else None,
                   clipped=bool(bounds and not source.get_rect().contains(bounds)),
                   game_bounds=list(original.get_bounding_rect()),
                   rig_bounds=list(rendered.get_bounding_rect()),
                   swf_rig=difference(source, rendered, additive),
                   swf_game=difference(source, original),
                   rig_game=difference(rendered, original, additive),
                   mirror=difference(mirrored, pygame.transform.flip(rendered, True, False),
                                     additive))
        rows.append(row)
        if row["rig_game"]["over32"] > worst:
            if prev is not None and prev not in picks:
                del samples[prev]
            worst, prev = row["rig_game"]["over32"], i
        if i in picks or i == prev:
            samples[i] = (source, rendered, original)
    summary = dict(clip=plan["clip"], frames=n, variant=variant if monster else None,
                   build_sha256=hashlib.sha256((job / "build.json").read_bytes()).hexdigest(),
                   renderer="SkeletalMonsterRig" if monster else "NativeRaster preview",
                   additive_compare=additive,
                   clipped_frames=sum(row["clipped"] for row in rows),
                   empty_rig_frames=sum(not row["rig_bounds"][2] for row in rows),
                   sheet_frames=[i+1 for i in sorted(samples)])
    for metric in ("swf_rig", "swf_game", "rig_game", "mirror"):
        peak = max(rows, key=lambda row: row[metric]["over32"])
        summary[metric] = dict(peak_over32=peak[metric]["over32"], peak_frame=peak["frame"],
                               max=max(row[metric]["max"] for row in rows),
                               total_over32=sum(row[metric]["over32"] for row in rows))
    write(out / "comparison.json", dict(summary=summary, frames=rows))
    print(summary)
    pygame.font.init()
    font = pygame.font.Font(None, 20)
    scale = min(2, 420/size[0], 195/size[1])
    w, h = [round(value*scale) for value in size]
    sheet = pygame.Surface((3*(w+4), (h+25)*len(samples)))
    sheet.fill((34, 39, 46))
    for index, frame in enumerate(sorted(samples)):
        for c, label in enumerate(("SWF", "Rigby", "Game")):
            x, y = c*(w+4), index*(h+25)
            sheet.blit(font.render(f"{label}   f{frame+1}", True, "white"), (x+3, y+3))
            sheet.blit(pygame.transform.smoothscale(samples[frame][c], (w, h)), (x, y+21))
    pygame.image.save(sheet, out / "contact.png")
