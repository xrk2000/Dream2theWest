r"""P1A 英雄动作导出：母带显示列表 -> 参数化逐帧绑定 + 共享附件图集。

契约（spine-animation-stash/docs/hero-p1-contract.md v2）§1/§3.2：动作持有逐帧插槽绑定（路径、
符号、深度、世界矩阵、可见性、绘制次序），外观编号与内部美术帧分开记录；
附件美术只存一份，键 = 部件/符号/内部帧/效果签名。运行时（P1B）按
(动作, 逻辑帧, 朝向, 衣武外观) 采样出可绘制层序。

结构时钟：衣容器冻结到帧 1（结构外观无关）、武器容器冻结到 177@f8 且
free_children（捕获武器 8 子树的最大结构）；二者均不随外观变化。衣与武器
1-7 的子树为静态闭合（P0.5-fix 已证），折叠为单张附件图；武器 8 子树按
母带自由时钟逐帧导出 170/174 内部帧与矩阵，174 合成帧自带 173 火花
（火花可见窗 = 174 内部 1-7，随合成图烘焙，无需运行时分支）。

附件图渲染复用 render.Compiler/ffdec：每张图一个 SWF 帧，另放一个移到
(-1000,-1000) 的登记标记，使画布最小角恒定 -> 登记点在画布中坐标恒定，
逐图独立裁剪得到表面与枢轴。空帧（如 cloth1 帧 1）导出为零尺寸图。

用法（输出目录必须不存在）：
    .venv\Scripts\python.exe -B -X utf8 -m tools.swf_rig.hero_export `
        --out <新目录> [--actions wait,jump2,hurt] [--no-art] [--inject KIND]
"""
from dataclasses import replace
from datetime import date
import hashlib
import json
from pathlib import Path

from .movie import Instance, Matrix, Movie, check
from . import render, scene
from .scene import Node, resolve

MASTER_SHA = "11cae2f4f4e63dbb1e7199b9d1a8ed432036138b72e2d04d1da974329133fbe7"
CLOTH_SYMBOLS = {143: "cloth2", 152: "cloth4", 160: "cloth3", 186: "cloth1"}
WEAPON_SYMBOL = 177
WEAPON_FRAMES = 8
MARK_OFFSET = -1000          # 登记标记世界坐标；画布最小角恒为其外扩 4px
PIVOT_BASE = -MARK_OFFSET + 4  # 标记半宽 4px：母带原点在画布中的位置
MAGENTA = (255, 0, 255, 255)


def _sig_hash(obj):
    payload = obj.color + obj.filters + bytes([obj.blend]) + obj.opaque
    return hashlib.sha256(payload).hexdigest()[:16]


def static_sig(node):
    """附件内容指纹：符号 + 内部帧 + 效果 + 子结构；不含矩阵（矩阵在绑定里）。"""
    obj = node.item
    parts = [obj.symbol, node.frame, _sig_hash(obj),
             tuple(static_sig(c) for c in node.children)]
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:16]


def check_matrix(m, where, allow_shear=False):
    """Flash 授权矩阵 = 旋转 ∘ 轴对齐缩放(可镜像) ∘ 平移；剪切或奇异即报错。

    allow_shear=True（--allow-shear 按动作 opt-in）：放行剪切并返回剪切量
    a*c+b*d 供绑定留痕——运行时 decompose 按既定契约丢弃剪切（与旧纸娃娃
    _affine 同口径），审计对母带（含剪切）的偏差走 review_over32 人工复核。
    奇异矩阵任何情况下仍拒绝。返回剪切量（未舍入）。
    """
    shear = m.a * m.c + m.b * m.d
    if abs(shear) >= 1e-4:
        check(allow_shear, f"Sheared matrix unsupported at {where}: {m.values()}")
    check(abs(m.a * m.d - m.b * m.c) > 1e-6, f"Singular matrix at {where}: {m.values()}")
    return shear


def inv_matrix(m):
    """2x3 仿射逆：M = R ∘ diag(scale) ∘ T 族；镜像 det<0 亦可逆。"""
    det = m.a * m.d - m.b * m.c
    check(abs(det) > 1e-6, f"Singular matrix {m.values()}")
    # 列主序存储 (a,c|b,d)：逆旋转 = 1/det [[d,-c],[-b,a]]，
    # 平移 = -inv_rot · t，按列主序即 -(a_i*x+c_i*y, b_i*x+d_i*y)。
    a, b, c, d = m.d / det, -m.b / det, -m.c / det, m.a / det
    return Matrix(a, b, c, d, -(a * m.x + c * m.y), -(b * m.x + d * m.y))


def mround(m):
    return [round(v, 4) for v in m.values()]


def containers(nodes, path="", found=None):
    """收集本帧的衣/武容器路径（时钟无关，pass1 用）。"""
    if found is None:
        found = {}
    for nd in nodes:
        obj = nd.item
        key = f"{path}/{obj.depth}" if path else str(obj.depth)
        if obj.symbol in CLOTH_SYMBOLS:
            found[key] = ("cloth", CLOTH_SYMBOLS[obj.symbol], obj.symbol)
        elif obj.symbol == WEAPON_SYMBOL:
            found[key] = ("weapon", "weapon1", obj.symbol)
        else:
            containers(nd.children, key, found)
    return found


def _leaf(node, world, effect=None):
    """静态叶附件渲染节点。effect=(filters,color,blend,opaque)：把带滤镜
    MovieClip 祖先（如 hit3 火焰 254 的外层辉光）烘焙进叶子 item——母带对
    该子树渲染 filter/color，导出侧折叠 MovieClip 时不能丢。effect 计入 sig。"""
    obj = node.item
    if effect is not None:
        obj = replace(obj, filters=effect[0], color=effect[1],
                      blend=effect[2], opaque=effect[3])
    eff_node = replace(node, item=obj)
    leaf = dict(world=world, inner=None,
                nodes=[replace(eff_node, item=replace(obj, matrix=Matrix()))],
                sig=static_sig(eff_node))
    if effect is not None:
        # 裸内容节点（无祖先 effect，保留自身属性）：game_feet 的 body 包围盒
        # 用裸尺寸/枢轴——烘焙图含滤镜辉光 padding，会让注册点随辉光漂移
        # （P5.4 hit3 实证：251 辉光使 game_feet.x 漂 +2.5，全身错位）。
        leaf["bare_nodes"] = [replace(node, item=replace(node.item, matrix=Matrix()))]
    return leaf


def weapon8_leaves(nodes, parent, path="", out=None):
    """武器 8 子树：170 静态叶 + 174 合成帧（含 173 火花）；内部帧记录。"""
    if out is None:
        out = []
    for nd in nodes:
        obj = nd.item
        key = f"{path}/{obj.depth}" if path else str(obj.depth)
        world = parent @ obj.matrix
        if nd.frame is None:
            check(not obj.mask, f"Mask unsupported at {key}")
            out.append((key, obj.symbol, None, _leaf(nd, world)))
        elif obj.symbol == 174:
            inner = nd.frame
            check(1 <= inner <= 30, f"174 inner frame out of range at {key}")
            leaf = _leaf(nd, world)
            leaf["inner"] = inner
            out.append((key, obj.symbol, inner, leaf))
        else:
            weapon8_leaves(nd.children, world, key, out)
    return out


def export_action(movie, action, sprite, frames_n, root, allow_shear=False):
    """返回 (bindings, art_nodes, bare_nodes)；bindings 为逐帧参数化绑定列表。
    root = scene.root_matrix(plan)：与 render/trace 同一根变换，世界坐标
    因此与母带参考同一空间。allow_shear：仅放行衣容器剪切（hit3 实证剪切
    只在 cloth 层），body/weapon 仍拒绝；剪切量记入绑定 entry.shear 留痕。
    带滤镜/着色的 body MovieClip（hit3 火焰 254 外层辉光、hit1/2 的 203）
    折叠时把其 effect 烘焙进唯一静态子附件（_leaf effect），与母带 filter
    渲染一致；嵌套或多子滤镜 clip fail-closed。"""
    bindings, art_nodes, bare_nodes = [], {}, {}
    bake_frames = {}
    for f in range(1, frames_n + 1):
        bare = resolve(movie, sprite, f, {})
        found = containers(bare)
        clocks = {}
        for key, (kind, _part, sym) in found.items():
            if kind == "weapon":
                clocks[f"{key}@{WEAPON_SYMBOL}"] = dict(
                    mode="freeze", offset=WEAPON_FRAMES - 1, free_children=True)
            else:
                clocks[f"{key}@{sym}"] = dict(mode="freeze", offset=0)
        nodes = resolve(movie, sprite, f, clocks)
        entries = []
        internals = {}
        # FX-only 帧检测：body 只由动画 clip 组成（顶层无静态衣/武/叶子）。
        # 此类帧的拉伸附件由运行时数学缩放重放时与母带矢量栅格化发散
        # （hit7 烈焰闪 f3-8 实证：master=旧版逐像素一致 0.48%，运行时
        # 数学缩放偏差 36%），导出侧按参考同路径画布烘焙交付（见 main
        # 的 render_bake）。
        top_animated_only = True

        def add_art(art_key, leaf, role, path, sym, inner=None, local=None):
            art_nodes.setdefault(art_key, (action, f"frame{f}", leaf["nodes"], sym))
            if "bare_nodes" in leaf:
                bare_nodes.setdefault(art_key, leaf["bare_nodes"])
            entries.append(dict(path=path, symbol=sym, role=role, inner=inner,
                                world=mround(leaf["world"]),
                                local=mround(local) if local is not None else None,
                                vis=True, art=art_key))

        def walk(tree, parent, path="", effect=None, top=True):
            nonlocal top_animated_only
            for nd in tree:
                obj = nd.item
                key = f"{path}/{obj.depth}" if path else str(obj.depth)
                world = parent @ obj.matrix
                kind = found.get(key)
                if kind and kind[0] == "cloth":
                    if top:
                        top_animated_only = False
                    shear = check_matrix(world, f"{action} f{f} {key}",
                                         allow_shear=allow_shear)
                    entry = dict(path=key, symbol=obj.symbol, role="cloth",
                                 part=kind[1], world=mround(world),
                                 vis=obj.visible)
                    if abs(shear) >= 1e-4:
                        entry["shear"] = round(shear, 4)
                    entries.append(entry)
                elif kind and kind[0] == "weapon":
                    if top:
                        top_animated_only = False
                    check_matrix(world, f"{action} f{f} {key}")
                    entries.append(dict(path=key, symbol=obj.symbol, role="weapon",
                                        world=mround(world),
                                        local=mround(inv_matrix(parent) @ world),
                                        vis=obj.visible))
                    inv_c = inv_matrix(world)
                    for wkey, sym, inner, leaf in weapon8_leaves(nd.children, world, key):
                        check_matrix(leaf["world"], f"{action} f{f} w8 {wkey}")
                        suffix = f"/{inner}" if inner is not None else ""
                        add_art(f"weapon8/{sym}{suffix}/{leaf['sig']}", leaf,
                                "weapon8", wkey, sym, inner,
                                local=inv_c @ leaf["world"])
                elif obj.symbol in CLOTH_SYMBOLS or obj.symbol == WEAPON_SYMBOL:
                    raise AssertionError(f"Unregistered container {obj.symbol} at {key}")
                elif nd.frame is None:
                    if top:
                        top_animated_only = False
                    check(not obj.mask, f"Mask unsupported at {key}")
                    check_matrix(world, f"{action} f{f} {key}")
                    leaf = _leaf(nd, world, effect)
                    add_art(f"body/{obj.symbol}/{leaf['sig']}", leaf,
                            "body", key, obj.symbol)
                else:
                    internals[key] = nd.frame
                    if obj.filters or obj.color or obj.blend or obj.opaque:
                        check(effect is None,
                              f"Nested filtered clip {obj.symbol} unsupported at {key}")
                        # 空帧（如 254 f10+）无子=无内容，effect 无处烘焙，walk 空转。
                        check(len(nd.children) <= 1,
                              f"Filtered clip {obj.symbol} must wrap at most one child at {key}")
                        if nd.children:
                            check(nd.children[0].frame is None,
                                  f"Filtered clip {obj.symbol} must wrap a static child at {key}")
                        child_effect = (obj.filters, obj.color, obj.blend, obj.opaque)
                    else:
                        child_effect = effect
                    walk(nd.children, world, key, child_effect, top=False)
        walk(nodes, root)
        bindings.append(dict(frame=f, entries=entries, internals=internals))
        if top_animated_only and internals:
            # 画布空间 pose（世界矩阵已组合）；多动画 clip 时全帧一并烘焙。
            bake_frames[f] = tuple(replace(n, item=replace(
                n.item, matrix=root @ n.item.matrix)) for n in nodes)
    return bindings, art_nodes, bare_nodes, bake_frames


def _placeholder(symbol, name):
    return Instance(depth=1, symbol=symbol, born=1, matrix=Matrix(), name=name)


def _first_leaf_symbol(nodes):
    for nd in nodes:
        if not nd.children:
            return nd.item.symbol
        got = _first_leaf_symbol(nd.children)
        if got is not None:
            return got
    return None


def appearance_art_nodes(movie, action):
    """衣 1-6 与武器 1-7 的附件渲染节点（冻结到对应内部帧）。"""
    art_nodes = {}
    for sym, part in CLOTH_SYMBOLS.items():
        check(len(movie.timeline(sym).frames) >= 6, f"cloth {part} timeline shorter than 6")
        for appearance in range(1, 7):
            children = resolve(movie, sym, appearance, {})
            art_nodes[f"cloth/{part}/{appearance}"] = (
                action, f"cloth{appearance}",
                [Node(_placeholder(sym, part), appearance, children)], sym)
    check(len(movie.timeline(WEAPON_SYMBOL).frames) >= WEAPON_FRAMES,
          "weapon 177 timeline shorter than 8")
    for weapon in range(1, WEAPON_FRAMES):
        children = resolve(movie, WEAPON_SYMBOL, weapon, {})
        art_nodes[f"weapon/{weapon}"] = (
            action, f"weapon{weapon}",
            [Node(_placeholder(WEAPON_SYMBOL, "weapon1"), weapon, children)],
            _first_leaf_symbol(children))
    return art_nodes


def compiler_build(movie, compiler):
    """与 render.Compiler.build 同构的最小 SWF（单轨道、无分组）。"""
    import struct
    import zlib
    header = render.packed(render.signed([0, 1200 * 20, 0, 1200 * 20]))
    data = [header, render.ui(24 * 256), render.ui(1), render.tag(69, bytes(4))]
    data.extend(render.tag(code, payload) for code, payload in movie.dictionary)
    data.extend(compiler.definitions)
    data.extend([render.tag(1), render.tag(0)])
    body = b"".join(data)
    return b"CWS" + bytes([max(movie.version, 10)]) + struct.pack("<I", len(body) + 8) + zlib.compress(body)


def render_art(movie, out, art_nodes, bare_nodes=None):
    """一次 ffdec 调用渲染全部附件图；返回 {art_key: {png,size,pivot,sha256}}。

    bare_nodes：{art_key: 裸内容节点}（烘焙附件的无 effect 版本，见 _leaf）。
    同轨道加渲染裸变体，尺寸/枢轴记入 meta["bare"]：game_feet 的 body 包围
    盒用它，注册点不随辉光 padding 漂移；放置仍用烘焙图自身 size/pivot。"""
    import pygame
    import numpy as np
    compiler = render.Compiler(movie)
    keys = sorted(art_nodes)
    items = []
    for art_key in keys:
        _action, _where, nodes, _sym = art_nodes[art_key]
        items.append((art_key, nodes, False))
        if bare_nodes is not None and art_key in bare_nodes:
            items.append((art_key, bare_nodes[art_key], True))
    commands = []
    for _key, nodes, _bare in items:
        sid = compiler.still(nodes)
        marker = replace(Instance(2, compiler.mark, 1),
                         matrix=Matrix(x=MARK_OFFSET, y=MARK_OFFSET))
        commands.append(render.placement(Instance(1, sid, 1)) + render.placement(marker)
                        + render.tag(1) + render.tag(28, render.ui(1))
                        + render.tag(28, render.ui(2)))
    track_sid = next(compiler.ids)
    payload = render.ui(len(commands)) + b"".join(commands) + render.tag(0)
    compiler.definitions.append(render.tag(39, render.ui(track_sid) + payload))
    (out / "poses.swf").write_bytes(compiler_build(movie, compiler))
    render.export(out, {track_sid: list(range(1, len(keys) + 1))})
    attach_dir = out / "attachments"
    attach_dir.mkdir(exist_ok=True)
    result = {}
    for index, (art_key, _nodes, is_bare) in enumerate(items, 1):
        path = out / "render" / f"DefineSprite_{track_sid}" / f"{index}.png"
        check(path.is_file(), f"ffdec missing art frame {path}")
        image = pygame.image.load(str(path))
        width, height = image.get_size()
        arr = np.frombuffer(pygame.image.tobytes(image, "RGBA"), dtype=np.uint8
                            ).reshape(height, width, 4)
        mr, mg, mb, ma = MAGENTA
        magenta = (arr[:, :, 0] == mr) & (arr[:, :, 1] == mg) & (arr[:, :, 2] == mb) & (arr[:, :, 3] == ma)
        content = (arr[:, :, 3] > 0) & ~magenta
        # FFDec may pad the track. Measure the marker instead of assuming zero padding.
        my, mx = np.nonzero(magenta)
        check(len(mx) == 64 and int(mx.max()-mx.min()) == 7 and int(my.max()-my.min()) == 7,
              f"{art_key}: missing or ambiguous registration marker")
        origin = (int(mx.min())+4-MARK_OFFSET, int(my.min())+4-MARK_OFFSET)
        if is_bare:
            # 裸内容尺寸/枢轴（无裁剪落盘）：game_feet 稳定口径。
            if content.any():
                ys, xs = np.nonzero(content)
                result[art_key]["bare"] = dict(
                    size=[int(xs.max()-xs.min()+1), int(ys.max()-ys.min()+1)],
                    pivot=[int(origin[0]-int(xs.min())), int(origin[1]-int(ys.min()))])
            continue
        if content.any():
            ys, xs = np.nonzero(content)
            x0, x1, y0, y1 = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
            surface = image.subsurface((x0, y0, x1 - x0 + 1, y1 - y0 + 1)).copy()
            pivot = (origin[0] - x0, origin[1] - y0)
        else:
            # 空帧（如 cloth1 帧 1、174 内部 8-30）：不落盘，运行时跳过。
            result[art_key] = dict(png=None, size=[0, 0], pivot=[PIVOT_BASE, PIVOT_BASE],
                                   sha256=hashlib.sha256(b"").hexdigest())
            continue
        target = attach_dir / f"{art_key.replace('/', '_')}.png"
        pygame.image.save(surface, str(target))
        # P7.A：pivot 保留亚像素（旋转部件的枢轴截断会放大成整圈边缘差）
        result[art_key] = dict(png=target.name, size=list(surface.get_size()),
                               pivot=[float(pivot[0]), float(pivot[1])],
                               sha256=hashlib.sha256(target.read_bytes()).hexdigest())
    return result


def render_bake(movie, out, bake_items, canvas):
    """FX-only 帧画布烘焙：经 compiler.track（与母带参考完全同路径）逐帧
    渲染画布空间 pose，裁内容、末帧登记标记定枢轴。bake_items: {key:
    (action, where, nodes, sym)}，nodes = 世界矩阵已组合（root @ 节点矩阵，
    即母带渲染空间）的顶层 pose。返回 {key: {png,size,pivot,sha256}}；
    pivot = 烘焙空间 (0,0)，绑定 world 恒为恒等平移（见 main）。"""
    import pygame
    import numpy as np
    compiler = render.Compiler(movie)
    keys = sorted(bake_items)
    poses = [bake_items[k][2] for k in keys]
    compiler.track(poses)
    swf, tracks = compiler.finish(canvas, 24.0)
    bdir = out / "bake_render"
    bdir.mkdir(parents=True, exist_ok=True)
    (bdir / "poses.swf").write_bytes(swf)
    track_sid, sequence = next(iter(tracks.items()))
    render.export(bdir, {track_sid: sequence})
    attach_dir = out / "attachments"
    attach_dir.mkdir(exist_ok=True)

    def load(idx):
        path = bdir / "render" / f"DefineSprite_{track_sid}" / f"{idx}.png"
        check(path.is_file(), f"ffdec missing bake frame {path}")
        image = pygame.image.load(str(path))
        return image, np.frombuffer(
            pygame.image.tobytes(image, "RGBA"), dtype=np.uint8).reshape(
                image.get_height(), image.get_width(), 4)

    # track 帧号 = 唯一 still 序号（dedup：同姿态帧共用一帧，hit7 f3-8
    # 即 6 帧并 1）；marker 在末帧（compiler.track 口径，同母带参考
    # Track）：origin 全轨共享。marker 位于身份位（非 render_art 的
    # (-1000,-1000)），故 origin = 标记中心画布坐标 = 烘焙空间 (0,0)
    # 的画布位置，不适用 MARK_OFFSET 修正。
    _mimg, marr = load(max(sequence) + 1)
    mr, mg, mb, ma = MAGENTA
    magenta = ((marr[:, :, 0] == mr) & (marr[:, :, 1] == mg)
               & (marr[:, :, 2] == mb) & (marr[:, :, 3] == ma))
    my, mx = np.nonzero(magenta)
    check(len(mx) == 64 and int(mx.max() - mx.min()) == 7
          and int(my.max() - my.min()) == 7,
          "bake track: missing or ambiguous registration marker")
    origin = (int(mx.min()) + 4, int(my.min()) + 4)
    result = {}
    for index, key in enumerate(keys, 1):
        image, arr = load(sequence[index - 1])
        content = arr[:, :, 3] > 0
        if content.any():
            ys, xs = np.nonzero(content)
            x0, x1, y0, y1 = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
            surface = image.subsurface((x0, y0, x1 - x0 + 1, y1 - y0 + 1)).copy()
            pivot = (origin[0] - x0, origin[1] - y0)
        else:
            result[key] = dict(png=None, size=[0, 0],
                               pivot=[PIVOT_BASE, PIVOT_BASE],
                               sha256=hashlib.sha256(b"").hexdigest())
            continue
        target = attach_dir / f"{key.replace('/', '_')}.png"
        pygame.image.save(surface, str(target))
        result[key] = dict(png=target.name, size=list(surface.get_size()),
                           pivot=[int(pivot[0]), int(pivot[1])],
                           sha256=hashlib.sha256(target.read_bytes()).hexdigest())
    return result


def validate(export, base, check_files=True):
    """导出完整性校验：附件存在、键被引用（静态绑定或外观参数化）、
    内部帧在界内、覆盖可解析。cloth/<part>/<1-6> 与 weapon/<1-7> 由运行时
    按外观解析，静态绑定里衣/武槽不带 art，故单独认参数化引用。"""
    import re
    problems = []
    param = re.compile(r"^cloth/(cloth[1-4])/([1-6])$|^weapon/([1-7])$")
    attachments = export["attachments"]
    if check_files:
        for key, meta in attachments.items():
            if meta.get("png") is None:
                if meta.get("size") != [0, 0]:
                    problems.append(f"empty attachment {key} must have size [0, 0]")
            elif not (base / "attachments" / meta["png"]).is_file():
                problems.append(f"missing attachment file for {key}: {meta['png']}")
    seen = set()
    for action, data in export["actions"].items():
        for frame in data["frames_data"]:
            for entry in frame["entries"]:
                inner = entry.get("inner")
                if inner is not None and not 1 <= inner <= 30:
                    problems.append(f"{action} f{frame['frame']} {entry['path']}: inner frame {inner} out of range")
                art = entry.get("art")
                if art is None:
                    continue
                if art not in attachments:
                    problems.append(f"{action} f{frame['frame']} {entry['path']}: unknown art {art}")
                seen.add(art)
    extra = set(attachments) - seen
    extra = {k for k in extra if not param.match(k)}
    extra -= {a for ov in export.get("overrides", []) for a in ov.get("art", [])}
    if extra:
        problems.append(f"attachments never referenced: {sorted(extra)[:5]}")
    for ov in export["overrides"]:
        for key in ov.get("art", []):
            if key not in attachments:
                problems.append(f"override {ov.get('scope')} references missing art {key}")
    return problems


def reverse_index(export):
    """反向索引：附件键 -> 引用它的 动作/帧/路径（失效范围核对用）。"""
    index = {}
    for action, data in export["actions"].items():
        for frame in data["frames_data"]:
            for entry in frame["entries"]:
                art = entry.get("art")
                if art:
                    index.setdefault(art, []).append(f"{action}:f{frame['frame']}:{entry['path']}")
    return {key: sorted(refs) for key, refs in sorted(index.items())}


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="P1A hero action export")
    ap.add_argument("--out", required=True)
    ap.add_argument("--actions", default="wait,jump2,hurt")
    ap.add_argument("--allow-shear", default="",
                    help="逗号分隔动作名单：这些动作的衣(cloth)容器剪切矩阵放行"
                         "（如 hit3）；剪切量记入绑定 entry.shear，运行时按既定"
                         "契约丢弃（与旧纸娃娃同口径）。默认空=全部拒绝剪切。")
    ap.add_argument("--canvas-bake", default="",
                    help="逗号分隔动作名单：这些动作的 FX-only 帧（拉伸内容"
                         "溢出声明画布且放置矩阵远离单位缩放）按参考同路径"
                         "（compiler.track 画布空间）烘焙为单一画布锚定附件"
                         "（hit7 烈焰闪 f3-8 实证；E3：烘焙=母带逐像素一致 "
                         "over32=0）。默认空=不烘焙。")
    ap.add_argument("--no-art", action="store_true", help="仅结构绑定，不渲染附件图")
    ap.add_argument("--inject", choices=["unknown_art", "frame_oob", "missing_override"],
                    help="故障注入：校验必须报错")
    ap.add_argument("--override",
                    help="局部覆盖 JSON：[{scope:{action,frame?,part?,appearance?}, "
                         "art, png, pivot?}]；png 缺失即导出期报错（样例 4 同分支）")
    args = ap.parse_args(argv)
    out = Path(args.out)
    check(not out.exists(), f"Refusing existing output dir {out}")
    master = Path(scene.SWF_ROOT / "母带/角色/已还原/Role_v7.swf")
    movie = Movie(master.read_bytes())
    check(movie.sha256 == MASTER_SHA, "Master sha changed")
    here = Path(__file__).parent
    export = dict(schema=1, unit="P1A", date=date.today().isoformat(),
                  master=dict(path=str(master), sha256=movie.sha256),
                  # P5.0.4 枢轴溯源戳：本导出的 pivot 均由登记标记实测中心
                  # 计算（P4.5 起导出器口径），运行时按原值使用，不再补偿。
                  pivots="origin-measured-v1",
                  tooling={name: hashlib.sha256((here / name).read_bytes()).hexdigest()
                           for name in ("movie.py", "scene.py", "render.py", "hero_export.py")},
                  actions={}, attachments={}, overrides=[], refs={})
    all_art = {}
    all_bare = {}
    shear_ok = {a.strip().removeprefix("wukong/")
                for a in args.allow_shear.split(",") if a.strip()}
    bake_ok = {a.strip().removeprefix("wukong/")
               for a in args.canvas_bake.split(",") if a.strip()}
    all_bake = {}
    for action in args.actions.split(","):
        action = action.strip()
        info = scene.clip_info(f"wukong/{action}")
        _movie, plan = scene.discover(f"wukong/{action}", swf=master)
        sprite = plan["sprite"]
        root = scene.root_matrix(plan)
        frames_n = info.get("logical_frames", len(info["frames"]))
        bindings, art_nodes, bare, bake_frames = export_action(
            movie, action, sprite, frames_n, root,
            allow_shear=action in shear_ok)
        all_art.update(art_nodes)
        all_bare.update(bare)
        if bake_frames and action in bake_ok:
            all_bake[f"wukong/{action}"] = (bake_frames, root)
        if not args.no_art:
            all_art.update(appearance_art_nodes(movie, action))
        export["actions"][f"wukong/{action}"] = dict(
            frames=frames_n, loop=bool(info.get("loop", True)),
            canvas=[info["width"], info["height"]],
            # 游戏接线坐标（P1D.2）：旧 clip 以 (sx−anchor_x, sy−anchor_y) 贴 PNG，
            # PNG 内 master 原点位于 root_matrix(plan) 的平移处；故英雄画布贴到
            # (sx + delta, sy + delta) 时 master 原点与旧路径完全同点。
            # delta = root.t − anchor = (shift_x+body_tx, shift_y+body_ty)。
            root_delta=[round(root.x - plan["anchor"][0], 4),
                        round(root.y - plan["anchor"][1], 4)],
            anchor=[info["anchor_x"], info["anchor_y"]], shift=list(plan["shift"]),
            sprite=sprite, frames_data=bindings)
    for key, (action, where, _nodes, sym) in all_art.items():
        export["attachments"].setdefault(key, dict(source=f"{action}:{where}",
                                                   symbol=sym))
    out.mkdir(parents=True)
    if args.override:
        import shutil
        import pygame
        (out / "attachments").mkdir(exist_ok=True)
        for spec in json.loads(Path(args.override).read_bytes()):
            src = Path(spec["png"])
            check(src.is_file(), f"override art missing: {src}")
            art_key = spec["art"]
            check(art_key not in export["attachments"],
                  f"override art key collides with master attachment: {art_key}")
            image = pygame.image.load(str(src))
            w, h = image.get_size()
            target = out / "attachments" / f"{art_key.replace('/', '_')}.png"
            shutil.copy(src, target)
            export["attachments"][art_key] = dict(
                png=target.name, size=[w, h],
                pivot=spec.get("pivot", [w // 2, h // 2]),
                sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
                source=f"override:{src.name}")
            export["overrides"].append(dict(scope=spec["scope"], art=[art_key]))
    if not args.no_art:
        for key, meta in render_art(movie, out, all_art, all_bare).items():
            export["attachments"][key].update(meta)
    # FX-only 帧画布烘焙：顶层只由动画 clip 组成的帧，运行时以「附件图 ×
    # 放置矩阵」数学缩放重放拉伸内容时与母带矢量栅格化发散（hit7 烈焰闪
    # f3-8 实证：master=旧版逐像素一致 0.48%，运行时数学缩放偏差 36%；
    # E3 实证：参考同路径 compiler.track 画布空间 pose = 母带逐像素一致
    # over32=0）。此处按参考同路径烘焙为单一画布锚定附件，运行时零改动。
    # 触发双门：①拉伸附件包围盒溢出声明画布 ②放置矩阵远离单位缩放
    # （|偏差|>0.05——极端缩放嵌套栅格化发散的判别特征；hit9 风火环
    # 单位缩放无发散不触发）。
    # 几何：pose 已含完整 root 组合（root @ 节点矩阵），烘焙图即母带渲染
    # 空间（审计以 feet 绝对锚定，Track 空间 (0,0) ≡ 运行时 master
    # (0,0)）；登记标记末帧实测 pivot = 烘焙空间 (0,0)，故绑定 world 恒为
    # 恒等平移，与 root 形态无关。
    for aname, (bfs, _aroot) in sorted(all_bake.items()):
        if not bfs:
            continue
        act = export["actions"][aname]
        cw, ch = act["canvas"]
        overflow = {}
        for f, nodes in sorted(bfs.items()):
            frame = act["frames_data"][f - 1]
            out_of_canvas = False
            far_from_identity = False
            for entry in frame["entries"]:
                ea, eb, ec, ed, ex, ey = entry["world"]
                if (abs(ea - 1) > 0.05 or abs(ed - 1) > 0.05
                        or abs(eb) > 0.05 or abs(ec) > 0.05):
                    far_from_identity = True
                meta = export["attachments"].get(entry.get("art") or "")
                if not meta:
                    continue
                # 溢出检测用**显示图**（meta 本体，含色变烘焙 padding）；
                # meta["bare"] 只是 game_feet 的注册口径，不代表渲染范围。
                use = meta
                if use.get("size") in (None, [0, 0]):
                    continue
                bw, bh = use["size"]
                bpx, bpy = use["pivot"]
                for lx, ly in ((-bpx, -bpy), (bw - bpx, -bpy),
                               (-bpx, bh - bpy), (bw - bpx, bh - bpy)):
                    wx, wy = ea * lx + ec * ly + ex, eb * lx + ed * ly + ey
                    if wx < 0 or wy < 0 or wx > cw or wy > ch:
                        out_of_canvas = True
                        break
                if out_of_canvas:
                    break
            if out_of_canvas and far_from_identity:
                overflow[f] = nodes
        if not overflow:
            continue
        # 键命名空间：帧内唯一非空叶符号——审计层序比对母带叶集合与运行时
        # 绘制层集合（actual() 取 art 键前两段），画布烘焙单层只能映射回该
        # 符号；空叶（size [0,0]）被审计 empty_body 排除，不参与。多符号帧
        # 无法用单层表示，fail-closed 拒绝。
        leaf_syms = set()
        for f in overflow:
            for entry in act["frames_data"][f - 1]["entries"]:
                meta = export["attachments"].get(entry.get("art") or "")
                if meta and meta.get("size") not in (None, [0, 0]):
                    leaf_syms.add(entry["symbol"])
        check(len(leaf_syms) == 1,
              f"canvas bake needs exactly one non-empty leaf symbol at {aname}: "
              f"{sorted(leaf_syms)}")
        sym = leaf_syms.pop()
        bake_items = {}
        for f in sorted(overflow):
            bake_items[f"body/{sym}/bake/{f}"] = (aname, f"frame{f}",
                                                  overflow[f], sym)
        for key, meta in render_bake(movie, out, bake_items, act["canvas"]).items():
            export["attachments"][key] = dict(source=f"{aname}:canvas-bake",
                                              symbol=sym)
            export["attachments"][key].update(meta)
        # 同姿态去重：hit7 f3-8 在母带参考 seq 并帧为同一 still（still()
        # 按 payload 去重，6 帧指向同一渲染帧）——保留最小帧号键为规范键，
        # 其余帧改指规范键，删除重复附件条目与文件。
        groups = {}
        for key in sorted(bake_items):
            meta = export["attachments"][key]
            if meta.get("png") is not None:
                groups.setdefault(meta["sha256"], []).append(key)
        canonical = {}
        for keys in groups.values():
            for k in keys[1:]:
                canonical[k] = keys[0]
        for key in canonical:
            png = export["attachments"].pop(key).get("png")
            if png:
                (out / "attachments" / png).unlink(missing_ok=True)
        for f in sorted(overflow):
            frame = act["frames_data"][f - 1]
            frame["entries"] = [dict(
                path="1", symbol=sym, role="body",
                world=[1.0, 0.0, 0.0, 1.0, 0.0, 0.0],
                vis=True,
                art=canonical.get(f"body/{sym}/bake/{f}",
                                  f"body/{sym}/bake/{f}"))]
            frame["internals"] = {}
    # 烘焙替换后的孤儿清理：不再被任何绑定引用、非衣/武参数化键、无覆盖
    # 引用的附件（如 hit7 f3-8 烘焙前的 body/337 拉伸色变附件——f9 用另一
    # 色变叶，烘焙后无任何引用）。衣/武参数化键由运行时按外观解析，恒保留。
    import re as _re
    _param = _re.compile(r"^cloth/(cloth[1-4])/([1-6])$|^weapon/([1-7])$")
    _seen = set()
    for _act in export["actions"].values():
        for _frame in _act["frames_data"]:
            for _entry in _frame["entries"]:
                if _entry.get("art"):
                    _seen.add(_entry["art"])
    for _ov in export["overrides"]:
        _seen.update(_ov.get("art", []))
    for _key in list(export["attachments"]):
        if _key in _seen or _param.match(_key):
            continue
        _png = export["attachments"].pop(_key).get("png")
        if _png:
            (out / "attachments" / _png).unlink(missing_ok=True)
    # P1D.2 游戏注册点：旧 clip 的 anchor 是「身体脚中心」约定（wait anchor
    # (40.5,135.2) ≈ 旧版裸身 PNG 内容中心 (39.5,139)）。英雄路径把 master 空间
    # 身体脚中心放到 (sx, sy)；game_feet = 第 1 帧 body 层世界包围盒的
    # (中心 x, 底边 y)。画布边距 (ox0/oy0) 只影响裁切，不影响注册。
    for name, act in export["actions"].items():
        mnx = mny = 1e9
        mxx = mxy = -1e9
        for entry in act["frames_data"][0]["entries"]:
            if entry.get("role") != "body":
                continue
            meta = export["attachments"].get(entry.get("art") or "")
            if not meta or meta.get("size") in (None, [0, 0]):
                continue
            # 烘焙附件用裸尺寸/枢轴（meta["bare"]）：注册点不随辉光漂移。
            use = meta.get("bare") or meta
            w, h = use["size"]
            px, py = use["pivot"]
            a, b, c, d, x, y = entry["world"]
            for lx, ly in ((-px, -py), (w - px, -py), (-px, h - py), (w - px, h - py)):
                wx, wy = a * lx + c * ly + x, b * lx + d * ly + y
                mnx, mxx = min(mnx, wx), max(mxx, wx)
                mny, mxy = min(mny, wy), max(mxy, wy)
        if mnx < 1e9:
            act["game_feet"] = [round((mnx + mxx) / 2, 2), round(mxy, 2)]
    if args.inject == "unknown_art":
        for frame in export["actions"]["wukong/wait"]["frames_data"]:
            for entry in frame["entries"]:
                if entry.get("art"):
                    entry["art"] = "body/999/deadbeef"
                    break
            else:
                continue
            break
    elif args.inject == "frame_oob":
        done = False
        for frame in export["actions"]["wukong/wait"]["frames_data"]:
            for entry in frame["entries"]:
                if entry.get("inner"):
                    entry["inner"] = 999
                    done = True
                    break
            if done:
                break
    elif args.inject == "missing_override":
        export["overrides"].append(dict(scope=dict(action="wukong/wait", frame=1),
                                        art=["weapon/99"]))
    problems = validate(export, out, check_files=not args.no_art)
    if args.inject:
        check(problems, f"injection did not produce problems: {args.inject}")
        (out / "injection.log").write_text("\n".join(problems) + "\n", encoding="utf8")
        print("INJECTION DETECTED:", len(problems), "problem(s)")
        return 0
    check(not problems, "Export validation failed: " + "; ".join(problems[:5]))
    export["refs"] = reverse_index(export)
    (out / "hero_actions.json").write_text(json.dumps(export, ensure_ascii=False, indent=1),
                                           encoding="utf8")
    print("export ok:", len(export["actions"]), "actions,",
          len(export["attachments"]), "attachments,",
          sum(len(d["frames_data"]) for d in export["actions"].values()), "frame rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
