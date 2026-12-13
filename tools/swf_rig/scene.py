"""Resolve static display lists into timed trees. All public frame numbers start at 1."""
from dataclasses import dataclass, replace
import json
from pathlib import Path

from .movie import Matrix, Movie, check

REPO = Path(__file__).resolve().parents[2]
STASH = REPO.parent / "spine-animation-stash"
SWF_ROOT = REPO.parent / "zmxy1_swf"


def read(path):
    return json.loads(Path(path).read_bytes())


def write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")


def clip_info(clip):
    return read(REPO / "assets/manifest.json")["clips"][clip]


def discover(clip, swf=None, outer=None, sprite=None, label=None):
    hero, _, action = clip.rpartition("/")
    info = clip_info(clip)
    if hero.startswith("monster/"):
        data = read(REPO / "data/monsters.json")[hero.split("/")[1]]
        module = data["module"]
        symbol_class = "export.monster." + data["cls"]
        folder = "怪物"
        logic = data["actions"].get(action) or {}
    else:
        module, folder, logic = "Role_v7", "角色", {}
        symbol_class = {"wukong": "export.hero.Role1", "tangseng": "export.hero.Role2"}.get(hero)
    if swf is None:
        parent = SWF_ROOT / "母带" / folder
        swf = parent / "已还原" / (module + ".swf")
        if not swf.exists():
            swf = parent / (module + ".swf")
    movie = Movie(Path(swf).read_bytes())
    label = label or action
    outer = outer or movie.classes.get(symbol_class)
    start = None
    if sprite is None:
        check(outer, "No matching outer class. Specify --outer or --sprite.")
        tl = movie.timeline(outer)
        check(label in tl.labels, f"Choose --label from {list(tl.labels)}")
        start = tl.labels[label]
        choices = [i for i in tl.frames[start-1] if i.name == "body"]
        check(len(choices) == 1, "Expected exactly one body. Select --sprite explicitly.")
        sprite = choices[0].symbol
        transform = choices[0].matrix
        if choices[0].color or choices[0].filters or choices[0].blend:
            movie.warnings.add("Body has a parent effect. Only its matrix is imported.")
    else:
        transform = Matrix(x=info.get("body_offset", [0, 0])[0],
                           y=info.get("body_offset", [0, 0])[1])
    tl = movie.timeline(sprite)
    n = info.get("logical_frames", len(info["frames"]))
    fps = info["fps"]
    if not (len(tl.frames) == n):
        movie.warnings.add("Frame counts differ. Fill frame_map before build.")
    if fps != movie.fps:
        movie.warnings.add(f"SWF fps {movie.fps} differs from clip {fps}. Review frame_map.")
    if logic.get("frames", n) != n or logic.get("frame_variants"):
        movie.warnings.add("Check logic/display frame remapping before game integration.")
    plan = dict(schema=1, clip=clip, swf=str(Path(swf).resolve()), sha256=movie.sha256,
                outer=outer, label=label, label_frame=start, sprite=sprite,
                canvas=[info["width"], info["height"]], fps=fps,
                anchor=[info["anchor_x"], info["anchor_y"]], body=transform.values(),
                shift=[0, -45 if hero in ("wukong", "tangseng") else 0],
                frames=n, source_frames=len(tl.frames), hide=[],
                frame_map=list(range(1, n+1)) if len(tl.frames) == n else [],
                loop=logic.get("loop", info["loop"]), clocks={}, expand=[],
                groups=[])
    plan["groups"] = auto_groups(((str(obj.depth), Node(obj, None)) for frame in tl.frames
                                  for obj in frame), [])
    return movie, plan


@dataclass(frozen=True)
class Node:
    item: object
    frame: int | None
    children: tuple = ()
    age: int = 0


def resolve(movie, sid, frame, clocks, path="", stack=(), budget=None, extra=0, hide=()):
    if budget is None:
        budget = [10000]
    check(sid not in stack and len(stack) < 48, f"Recursive or too deep at {path}")
    tl = movie.timeline(sid)
    check(1 <= frame <= len(tl.frames), f"Invalid frame {frame} in {sid}")
    nodes = []
    for obj in tl.frames[frame-1]:
        budget[0] -= 1
        check(budget[0] >= 0, "Too many placements in one frame")
        key = f"{path}/{obj.depth}" if path else str(obj.depth)
        check(obj.symbol in movie.defs, f"Unknown symbol {obj.symbol} at {key}")
        subframe, children = None, ()
        # A persistent child keeps playing when a one-frame wrapper repeats
        # or a parent is held on its last frame.
        age = frame - obj.born + extra
        if key in hide or f"{key}@{obj.symbol}" in hide:
            check(not obj.mask, f"Cannot hide a mask at {key}")
            obj = replace(obj, visible=False)
        if movie.defs[obj.symbol][0] == 39:
            n = len(movie.timeline(obj.symbol).frames)
            clock = clocks.get(f"{key}@{obj.symbol}", clocks.get(key, {}))
            check(set(clock) <= {"mode", "offset", "free_children"}, f"Unknown clock option {key}")
            mode = clock.get("mode", "loop")
            offset = clock.get("offset", 0)
            check(type(offset) is int and mode in ("hold", "loop", "freeze"), f"Bad clock {key}")
            free_children = bool(clock.get("free_children", False))
            check(not free_children or mode == "freeze", f"free_children requires freeze at {key}")
            tick = age + offset
            if mode == "freeze":
                check(0 <= offset < n, f"Invalid frozen frame {offset+1} at {key}@{obj.symbol}")
                tick = offset
            subframe = 1 + (tick % n if mode == "loop" else min(n-1, max(0, tick)))
            if mode == "freeze" and free_children:
                # 外观帧冻结，但后代按节点真实年龄继续推进（武器 8 的
                # 176/175/174/173 自由播放时钟；父级重放置时随 age 归零）。
                carry = age
            else:
                carry = max(0, tick-n+1) if mode == "hold" or (mode == "loop" and n == 1) else 0
            children = resolve(movie, obj.symbol, subframe, clocks, key, stack+(sid,), budget,
                               carry, hide)
        nodes.append(Node(obj, subframe, children, age))
    return tuple(nodes)


def root_matrix(plan):
    x, y = plan["anchor"]
    dx, dy = plan["shift"]
    return Matrix(x=x+dx, y=y+dy) @ Matrix(*plan["body"])


def trace(nodes, parent, path=""):
    for node in nodes:
        obj = node.item
        key = f"{path}/{obj.depth}" if path else str(obj.depth)
        matrix = parent @ obj.matrix
        yield dict(path=key, name=obj.name, symbol=obj.symbol, born=obj.born, frame=node.frame,
                   age=node.age,
                   local=obj.matrix.values(), world=matrix.values(), clip_depth=obj.mask,
                   blend=obj.blend, filters=bool(obj.filters), visible=obj.visible,
                   color=obj.color.hex(), ratio=obj.ratio.hex())
        yield from trace(node.children, matrix, key)


def split(nodes, expand, parent=Matrix(), path=""):
    """Resolve explicitly expanded depths only when no parent compositing is lost."""
    for node in nodes:
        obj = node.item
        key = f"{path}/{obj.depth}" if path else str(obj.depth)
        matrix = parent @ obj.matrix
        if key in expand:
            check(node.frame is not None and obj.visible and not (
                obj.color or obj.filters or obj.mask or obj.blend > 1 or obj.opaque),
                f"Cannot expand {key} without losing effects or shape")
            check(not any(p.item.depth < obj.depth <= p.item.mask for p in nodes),
                  f"Masked path {key} cannot be expanded")
            yield from split(node.children, expand, matrix, key)
        else:
            yield key, replace(node, item=replace(obj, matrix=matrix))


def auto_groups(items, motion):
    paths, masks = set(), []
    for key, node in items:
        paths.add(key)
        if node.item.mask:
            masks.append((key.rpartition("/")[0], node.item.depth, node.item.mask))
    groups = []
    for path in sorted(paths, key=lambda p: tuple(map(int, p.split("/")))):
        parent, _, depth = path.rpartition("/")
        if any(parent == p and lo < int(depth) <= hi for p, lo, hi in masks):
            groups[-1]["paths"].append(path)
        else:
            groups.append(dict(name="depth_" + path.replace("/", "_"),
                               paths=[path], motion=path in motion))
    check(set(motion) <= {g["paths"][0] for g in groups if len(g["paths"]) == 1},
          "Unknown or masked motion path")
    return groups


def group_frames(plan, frames):
    groups = plan["groups"]
    names = [g["name"] for g in groups]
    check(groups and len(set(names)) == len(groups) and all(names), "Duplicate or empty group")
    owner = {}
    for i, group in enumerate(groups):
        check(type(group["motion"]) is bool, "motion must be true or false")
        check(group["paths"] and (len(group["paths"]) == 1 or not group["motion"]),
              "Motion needs one path per bone")
        for key in group["paths"]:
            check(key not in owner, f"Repeated path {key}")
            owner[key] = i
    seen = set()
    for nodes in frames:
        layers = [[] for _ in groups]
        last = -1
        flat = list(split(nodes, plan["expand"]))
        for key, node in flat:
            check(key in owner, f"Missing layer path {key}")
            seen.add(key)
            i = owner[key]
            check(i >= last, f"Out of order or interleaved at {key}")
            last = i
            obj = node.item
            if obj.mask:
                for other, sibling in flat:
                    if (key.rpartition("/")[0] == other.rpartition("/")[0] and
                            obj.depth < sibling.item.depth <= obj.mask):
                        check(owner.get(other) == i, f"Split mask at {key}")
            if obj.blend > 1:
                # 混合层必须独占一组：组轨道单独烘焙，slot 按层携带 blend，
                # 运行时按 slot 混合合成到场景（跨组混合会丢合成目标）。
                check(len(groups[owner[key]]["paths"]) == 1,
                      f"Blend {obj.blend} at {key} needs its own single-path group. "
                      f"Expand it or keep it alone.")
            layers[i].append(node)
        yield layers
    check(set(owner) == seen, f"Unused layer paths {set(owner)-seen}")


def sample(movie, plan, inspect=False):
    check(plan["schema"] == 1 and plan["sha256"] == movie.sha256, "Input fingerprint changed")
    check(len(movie.timeline(plan["sprite"]).frames) == plan["source_frames"], "Wrong timeline")
    mapping = plan["frame_map"]
    if inspect and not mapping:
        mapping = list(range(1, plan["source_frames"]+1))
    else:
        check(len(mapping) == plan["frames"] and mapping, "Set one source frame per game frame in frame_map")
    check(all(type(i) is int for i in mapping), "Frame indices must be integers")
    frames, detail, paths, targets = [], [], set(), set()
    for n, i in enumerate(mapping, 1):
        nodes = resolve(movie, plan["sprite"], i, plan["clocks"], hide=plan.get("hide", []))
        entries = list(trace(nodes, root_matrix(plan)))
        for e in entries:
            keys = (e["path"], f'{e["path"]}@{e["symbol"]}')
            targets.update(keys)
            if e["frame"] is not None:
                paths.update(keys)
        frames.append(nodes)
        detail.append(dict(sample=n, source=i, nodes=entries))
    check(set(plan["clocks"]) <= paths, "Clock refers to an absent sprite")
    check(set(plan.get("hide", [])) <= targets, "Hide refers to an absent placement")
    check(all(p in paths and "@" not in p for p in plan["expand"]), "Invalid expansion path")
    check(all("/" not in p or p.rpartition("/")[0] in plan["expand"] for p in plan["expand"]),
          "Expand each ancestor explicitly")
    return frames, detail
