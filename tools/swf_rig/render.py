"""Compile sampled trees into inert, co-registered FFDec sprite tracks."""
from dataclasses import replace
import os
from pathlib import Path
import shutil
import struct
import subprocess
import zlib

from .movie import Instance, Matrix, check
from .scene import SWF_ROOT, group_frames, root_matrix


def ui(n):
    return struct.pack("<H", n)


def tag(code, payload=b""):
    return struct.pack("<HI", code * 64 + 63, len(payload)) + payload


def signed(values, prefix=5):
    width = max(1, max((n if n >= 0 else ~n).bit_length()+1 for n in values))
    check(width < 1 << prefix, "Field too large for SWF")
    return format(width, f"0{prefix}b") + "".join(format(n % (1 << width), f"0{width}b") for n in values)


def packed(bits):
    bits += "0" * (-len(bits) % 8)
    return int(bits, 2).to_bytes(len(bits)//8, "big")


def matrix_bytes(m):
    bits = ""
    for a, b, default in ((m.a, m.d, 1), (m.b, m.c, 0)):
        if (a, b) == (default, default):
            bits += "0"
        else:
            bits += "1" + signed([round(a*65536), round(b*65536)])
    return packed(bits + signed([round(m.x*20), round(m.y*20)]))


def placement(obj):
    flags = 6 | (8 if obj.color else 0) | (16 if obj.ratio else 0) | (64 if obj.mask else 0)
    extra = (1 if obj.filters else 0) | (2 if obj.blend else 0) | (64 if obj.opaque else 0)
    payload = bytes([flags, extra] if extra else [flags])
    payload += ui(obj.depth) + ui(obj.symbol) + matrix_bytes(obj.matrix)
    payload += obj.color + obj.ratio + (ui(obj.mask) if obj.mask else b"")
    payload += obj.filters + (bytes([obj.blend]) if obj.blend else b"") + obj.opaque
    return tag(70 if extra else 26, payload)


def marker(sid):
    # Solid 8px square in an extra frame. Its center is the registration point.
    rect = packed(signed([-80, 80, -80, 80]))
    style = bytes([1, 0, 255, 0, 255, 255, 0, 16])
    bits = "000101" + signed([-80, -80]) + "1"
    for dx, dy in ((160, 0), (0, 160), (-160, 0), (0, -160)):
        bits += "11" + "0111" + "1" + format(dx % 512, "09b") + format(dy % 512, "09b")
    return tag(32, ui(sid) + rect + style + packed(bits + "000000"))


def subtree_blend(node):
    """该子树绘制内容承载的混合集合。遮罩件不绘制；blend>1 的单元整体吸收
    内部内容（其烘焙件以加色重放时黑=零）；普通叶子形状记 0。"""
    if node.item.mask or not node.item.visible:
        return set()
    if node.item.blend:
        return {node.item.blend}
    marks = set()
    for child in node.children:
        marks |= subtree_blend(child)
    if not node.children and node.frame is None:
        marks.add(0)
    return marks


class Compiler:
    def __init__(self, movie):
        self.movie = movie
        # SWF id 上限 65534；耗尽时给出明确报错而不是裸 StopIteration。
        check(max(movie.defs) + 1 < 65534,
              "SWF definition ids nearly exhausted; input cannot be compiled")
        self.ids = iter(i for i in range(max(movie.defs)+1, 65535))
        self.mark = next(self.ids)
        self.definitions = [marker(self.mark)]
        self.frozen = {}
        self.tracks = []

    def still(self, nodes):
        """Collapse a nested movie clip to the selected pose, with child effects intact."""
        payload = self.display(nodes)
        if payload not in self.frozen:
            sid = next(self.ids)
            self.definitions.append(tag(39, ui(sid)+ui(1)+payload+tag(1)+tag(0)))
            self.frozen[payload] = sid
        return self.frozen[payload]

    def display(self, nodes):
        data = []
        for node in nodes:
            obj = node.item
            if not obj.visible:
                check(not obj.mask, "Hidden mask needs manual review")
                continue
            if node.frame is not None:
                obj = replace(obj, symbol=self.still(node.children))
            else:
                kind = self.movie.defs[obj.symbol][0]
                check(kind in (2, 22, 32, 83, 46, 84, 6, 20, 21, 35, 36, 90),
                      f"Unsupported rendered symbol {obj.symbol}, tag {kind}")
            data.append(placement(obj))
        return b"".join(data)

    def track(self, poses):
        seen, sequence, commands = {}, [], []
        for nodes in poses:
            if not nodes:
                sequence.append(None)
                continue
            sid = self.still(nodes)
            if sid not in seen:
                seen[sid] = len(seen) + 1
                commands.append(placement(Instance(1, sid, 1)) + tag(1) + tag(28, ui(1)))
            sequence.append(seen[sid])
        commands.append(placement(Instance(1, self.mark, 1)) + tag(1))
        self.tracks.append((sequence, ui(len(commands)) + b"".join(commands) + tag(0)))

    def build(self, plan, frames):
        root = root_matrix(plan)
        # Apply the parent's matrix once. Identity wrappers keep group depths local.
        def world(nodes):
            return tuple(replace(n, item=replace(n.item, matrix=root @ n.item.matrix)) for n in nodes)

        self.track(world(nodes) for nodes in frames)
        layers = list(group_frames(plan, frames))
        motions, blends = [], []
        for index, group in enumerate(plan["groups"]):
            poses, transforms = [], []
            seen = set()
            for row in layers:
                nodes = row[index]
                for n in nodes:
                    seen |= subtree_blend(n)
                if nodes and group["motion"]:
                    node, = nodes
                    check(not node.item.filters and not node.item.mask,
                          "Moving filtered or masked layers must stay in canvas space")
                    transforms.append(root @ node.item.matrix)
                    poses.append((replace(node, item=replace(node.item, matrix=Matrix())),))
                else:
                    transforms.append(None)
                    # A group expanded from two parents can repeat numeric depths.
                    depths = [n.item.depth for n in nodes]
                    if sorted(set(depths)) != depths:
                        check(not any(n.item.mask for n in nodes), "Do not regroup expanded masks")
                        nodes = [replace(n, item=replace(n.item, depth=i))
                                 for i, n in enumerate(nodes, 1)]
                    poses.append(world(nodes))
            rest = seen - {0}
            check(len(rest) <= 1 and not (rest and 0 in seen),
                  f"Mixed blend content {sorted(seen)} in group {group['name']}. "
                  f"Keep blend layers in their own group.")
            motions.append(transforms)
            blends.append(next(iter(rest), 0))
            self.track(poses)
        self.group_blends = blends
        swf, tracks = self.finish(plan["canvas"], plan["fps"])
        return swf, tracks, motions

    def finish(self, canvas, fps):
        """Serialize tracks, including independent unsplit reference tracks."""
        tracks = {}
        for sequence, payload in self.tracks:
            sid = next(self.ids)
            self.definitions.append(tag(39, ui(sid) + payload))
            tracks[sid] = sequence
        header = packed(signed([0, canvas[0]*20, 0, canvas[1]*20]))
        # A new dictionary with no source scripts, external imports or live timeline.
        data = [header, ui(round(fps*256)), ui(1), tag(69, bytes(4))]
        data.extend(tag(code, payload) for code, payload in self.movie.dictionary)
        data.extend(self.definitions)
        data.extend([tag(1), tag(0)])
        body = b"".join(data)
        swf = b"CWS" + bytes([max(self.movie.version, 10)]) + struct.pack("<I", len(body)+8)
        return swf + zlib.compress(body), tracks


def export(out, tracks):
    java = os.getenv("SWF_JAVA") or next((SWF_ROOT / "jre").glob("*/bin/java.exe"), None)
    java = java or shutil.which("java")
    jar = Path(os.getenv("SWF_FFDEC") or SWF_ROOT / "ffdec/ffdec-cli.jar")
    check(java and jar.is_file(), "Set SWF_JAVA and SWF_FFDEC to the local java and ffdec-cli.jar")
    cache = out / "tmp"
    cache.mkdir()
    cmd = [str(java), "-Xmx3g", "-Djava.awt.headless=true", f"-Djava.io.tmpdir={cache}",
           f"-Djna.tmpdir={cache}", f"-Duser.home={cache}", "-jar", str(jar),
           "-selectid", f"{min(tracks)}-{max(tracks)}", "-export", "sprite",
           str(out / "render"), str(out / "poses.swf")]
    with (out / "ffdec.log").open("wb") as log:
        subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=True, cwd=out)


class Track:
    def __init__(self, out, sid, sequence):
        import pygame

        self.sequence = sequence
        self.paths = {}
        for file in (out / "render").rglob("*.png"):
            prefix = file.parent.name.split("_")
            if prefix[:2] != ["DefineSprite", str(sid)]:
                continue
            frame = int(file.stem)
            check(frame not in self.paths, f"Duplicate frame {file}")
            self.paths[frame] = file
        last = max((s or 0 for s in sequence), default=0) + 1
        check(set(self.paths) == set(range(1, last+1)), f"Track {sid}: missing frames, check ffdec.log")
        image = pygame.image.load(str(self.paths[last]))
        mark = image.get_bounding_rect(min_alpha=128)
        check(7 <= mark.width <= 9 and 7 <= mark.height <= 9 and
              image.get_at(mark.center)[:3] == (255, 0, 255), f"Bad registration mark {sid}: {mark}")
        self.origin = mark.center
        self.size = image.get_size()

    def crop(self, frame):
        import pygame

        if frame is None:
            return None
        image = pygame.image.load(str(self.paths[frame]))
        check(image.get_size() == self.size, f"Changing canvas at {self.paths[frame]}")
        box = image.get_bounding_rect(min_alpha=1)
        if not box:
            return None
        return (image.subsurface(box).copy(), box.x-self.origin[0], box.y-self.origin[1])
