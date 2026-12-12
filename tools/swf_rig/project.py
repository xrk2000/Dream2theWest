"""Write Rigby snapshots. A moving layer keeps its local pivot and full affine keys."""
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import zipfile

from .movie import check
from .render import Track
from .scene import STASH, write


def angle(degrees):
    return (degrees + 180) % 360 - 180


# Flash PlaceObject blend modes with a runtime equivalent. Others (difference,
# invert, alpha, ...) stay unsupported and fail the build instead of mis-rendering.
FLASH_BLEND = {3: "multiply", 4: "screen", 8: "additive"}


def decompose(m, height):
    # Flash y-down to Rigby y-up. Keep reflections on the Y scale.
    det = m.a*m.d - m.b*m.c
    check(abs(det) > 1e-9, "Singular motion matrix. Use motion=false for this group.")
    rotation = math.degrees(math.atan2(-m.b, m.a))
    second = math.degrees(math.atan2(m.d, -m.c))
    shear = angle(second - rotation - 90 - (180 if det < 0 else 0))
    return dict(x=m.x, y=height-m.y, rotation=rotation, scale_x=math.hypot(m.a, m.b),
                scale_y=math.copysign(math.hypot(m.c, m.d), det), shear_y=shear)


def key(keys, frame, fps, value):
    if not keys or keys[-1]["value"] != value:
        keys.append(dict(time=max(0, frame/fps - .0001), value=value, curve="stepped"))


def bone_motion(transforms, height, fps):
    visible = [t for t in transforms if t is not None]
    # motion 组所有帧都缺席（全部 None）时无法取基准姿态：显式报错而非裸 StopIteration。
    check(visible, "Motion group has no visible frames to anchor its setup pose")
    first = visible[0]
    setup = decompose(first, height)
    curves = dict(translate=[], rotate=[], scale=[], shear=[])
    for i, matrix in enumerate(transforms):
        if matrix is None:
            continue
        p = decompose(matrix, height)
        key(curves["translate"], i, fps, [p["x"]-setup["x"], p["y"]-setup["y"]])
        key(curves["rotate"], i, fps, angle(p["rotation"]-setup["rotation"]))
        key(curves["scale"], i, fps, [p["scale_x"]/setup["scale_x"], p["scale_y"]/setup["scale_y"]])
        key(curves["shear"], i, fps, [0, angle(p["shear_y"]-setup["shear_y"])])
    return setup, {k: v for k, v in curves.items() if len(v) > 1}


def assemble(out, plan, tracks, motions, blends=None):
    import pygame

    # blends 与 plan["groups"] 必须一一对齐；缺省 None 表示全部不混合。
    # 长度失配时显式失败，避免静默把某组的 blend 当成 0（错画而非报错）。
    if blends is not None:
        check(len(blends) == len(plan["groups"]),
              f"blends length {len(blends)} != groups {len(plan['groups'])}")
    name = plan["clip"].replace("monster/", "monster").replace("/", "_")
    check(re.fullmatch(r"[a-zA-Z0-9_-]+", name), "Unsafe clip name")
    fps, height = plan["fps"], plan["canvas"][1]
    animation = dict(name=plan["clip"].split("/")[-1], duration=plan["frames"]/fps,
                     bones=[], slots=[], drawOrder=[])
    root = dict(name="root", length=0, x=0, y=0, rotation=0, scale_x=1, scale_y=1)
    project = dict(format="rigby-snapshot/1", name=name, header=dict(version="4.2.00"),
                   bones=[root], slots=[], skins=[], animations=[animation], images=[])
    blobs, unique, report = {}, {}, []
    for i, (sid, sequence) in enumerate(tracks.items()):
        track = Track(out, sid, sequence)
        meta = dict(sid=sid, sequence=sequence, origin=track.origin, size=track.size)
        report.append(meta)
        if not i:
            continue  # the unsplit reference never becomes an attachment
        group = plan["groups"][i-1]
        title = group["name"]
        check(title != "root" and re.fullmatch(r"[\w-]+", title), f"Unsafe group name {title}")
        meta["group"] = title
        blend = blends[i-1] if blends else 0
        if blend:
            check(blend in FLASH_BLEND, f"Blend {blend} at {title} has no runtime mapping")
            meta["blend"] = blend
        poses, attachments, keys = {}, {}, []
        for index, frame in enumerate(sequence):
            if frame not in poses:
                crop = track.crop(frame)
                poses[frame] = None
                if crop:
                    image, x, y = crop
                    w, h = image.get_size()
                    digest = w, h, hashlib.sha256(pygame.image.tobytes(image, "RGBA")).digest()
                    if digest not in unique:
                        texture = f"img_{len(unique):04d}"
                        unique[digest] = texture
                        buf = io.BytesIO()
                        pygame.image.save(image, buf, "image.png")
                        blobs[texture] = buf.getvalue()
                        project["images"].append(dict(name=texture, width=w, height=h))
                    texture = unique[digest]
                    pos = (texture, x, y)
                    if pos not in attachments:
                        label = f"{title}_{len(attachments):03d}"
                        top = 0 if group["motion"] else height
                        attachments[pos] = dict(name=label, image=texture, x=x+w/2, y=top-y-h/2,
                                                rotation=0, scale_x=1, scale_y=1, width=w, height=h)
                    poses[frame] = attachments[pos]["name"]
            key(keys, index, fps, poses[frame])
        meta["attachments"] = len(attachments)
        if not attachments:
            continue
        bone = dict(root, name=title, parent=0)
        bone_id = len(project["bones"])
        if group["motion"]:
            setup, curves = bone_motion(motions[i-1], height, fps)
            bone.update(setup)
            if curves:
                animation["bones"].append(dict(bone=bone_id, **curves))
        project["bones"].append(bone)
        animation["slots"].append(dict(slot=len(project["slots"]), attachment=keys))
        project["slots"].append(dict(name=title, bone=bone_id, attachments=list(attachments.values()),
                                     attachment=keys[0]["value"], color=[1, 1, 1, 1]))
    check(blobs, "No visible layers in this action")
    with zipfile.ZipFile(out / (name+".rigby"), "w", zipfile.ZIP_DEFLATED) as zf:
        for filename, data in [("project.json", json.dumps(project).encode()),
                               *((f"images/{k}.png", v) for k, v in blobs.items())]:
            zf.writestr(zipfile.ZipInfo(filename), data, compress_type=zipfile.ZIP_DEFLATED)
    return dict(name=name, tracks=report, images=len(blobs), slots=len(project["slots"]),
                animated_bones=len(animation["bones"]))


def convert(out, plan, name, report=None):
    node = shutil.which("node")
    cli = Path(os.getenv("SWF_RIGBY") or STASH / "rigby2d/bin/rigby.js")
    check(node and cli.is_file(), "Need node and Rigby2D bin/rigby.js (SWF_RIGBY)")
    source = out / (name+".rigby")
    skeleton = out / (name+".json")
    with (out / "rigby.log").open("wb") as log:
        for args in (["validate", source], ["export", source, "-F", "json", "-V", "4.2", "-o", skeleton]):
            subprocess.run([node, cli, *args], cwd=out, stdout=log, stderr=subprocess.STDOUT, check=True)
    atlas = skeleton.with_suffix(".atlas")
    check(skeleton.exists() and atlas.exists(), "Incomplete export, check rigby.log")
    if report:
        # rigby.js 不识别 slot blend；把组级混合直接写进运行时用的 skeleton。
        marks = {t["group"]: t["blend"] for t in report["tracks"] if t.get("blend")}
        if marks:
            data = json.loads(skeleton.read_text(encoding="utf8"))
            slots = data.get("slots", [])
            index = {s.get("name"): i for i, s in enumerate(slots)}
            for title, blend in marks.items():
                check(title in index, f"Missing exported slot {title}")
                slots[index[title]]["blend"] = FLASH_BLEND[blend]
            skeleton.write_text(json.dumps(data, separators=(",", ":")), encoding="utf8")
    config = dict(clip=plan["clip"], skeleton=skeleton.name, atlas=atlas.name,
                  animation=plan["clip"].split("/")[-1],
                  library=os.path.relpath(STASH / "skeletal_pixels_v2.dll", out).replace(os.sep, "/"))
    if plan["clip"].startswith("monster/"):
        config["type"] = int(plan["clip"].split("/")[1])
        write(out / "monster-pilot.json", config)
    else:
        write(out / "preview.json", config)
