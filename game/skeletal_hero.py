r"""P1B 英雄运行时：按 hero/action 注册、24 Hz 采样、缓存、快照与整动作回退。

契约（spine-animation-stash/docs/hero-p1-contract.md v2）§3.2：注册与准备按动作完成解析与验证后
才发布可用条目；逻辑与采样由游戏传入动作、逻辑帧、朝向和衣武外观，本模块
只据动作数据得出本帧附件、层序与姿态——不增设驱动战斗的动画时钟。绘制同
一姿态可直接 blit，也可取透明快照（缓存画布的不可变副本，冻结生成时的
姿态/朝向/装备）；缓存键 = (动作版本, 逻辑帧, 装备, 朝向, 烘入效果)，换装
立即失效由键中装备项天然保证；缓存有上限，避免预烘 48 套整帧常驻。

回退：注册表查无条目（或准备失败拒绝发布）时 will_draw/draw 返回 False，
调用方走原有旧图/纸娃娃路径（整动作全有或全无）。与旧 --skeletal-pilot
争用同一动作时在 prepare 明确拒绝（raise PilotConflict）。

矩阵约定（与 P1A 导出一致）：世界矩阵 [a,b,c,d,x,y] = 旋转 ∘ 轴对齐缩放
∘ 平移，det<0 表示镜像（纵向翻转）。分解：sx=hypot(a,b)、sy=hypot(c,d)、
theta=atan2(b,a)、mirror=det<0；合成顺序 = 先镜像(纵翻)再缩放再旋转，
与导出期剪切校验的矩阵族一一对应。
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from collections import OrderedDict
from pathlib import Path

import pygame

MAX_CACHE = 512


class PilotConflict(RuntimeError):
    """英雄动作与旧 --skeletal-pilot 争用同一 clip。"""


class HeroEntryError(RuntimeError):
    """动作条目准备/解析失败（引用缺失、覆盖损坏等），附完整定位。"""


def decompose(world):
    """[a,b,c,d,x,y] -> (sx, sy, theta, mirror, tx, ty)；剪切族在导出期已拒。"""
    a, b, c, d, x, y = world
    sx = math.hypot(a, b)
    sy = math.hypot(c, d)
    theta = math.atan2(b, a)
    mirror = (a * d - b * c) < 0
    return sx, sy, theta, mirror, x, y


class Layer:
    # inner/part 为 P1B.3（闪色/混合按内部帧或部件定位）预留的定位字段，
    # 当前绘制只消费 art_key/world/vis/role；先随采样透传，避免二次解析。
    __slots__ = ("art_key", "world", "vis", "role", "inner", "part")

    def __init__(self, art_key, world, vis, role, inner=None, part=None):
        self.art_key = art_key
        self.world = world
        self.vis = vis
        self.role = role
        self.inner = inner
        self.part = part


class HeroActionEntry:
    """单动作条目：采样 -> 层序 -> 合成画布（带缓存）。"""

    def __init__(self, name, data, base_dir, export, version=None):
        self.name = name
        self.frames = int(data["frames"])
        self.loop = bool(data["loop"])
        self.canvas = tuple(data["canvas"])
        self.anchor = tuple(data["anchor"])
        # 预留（P1B.3 烘入效果/画布偏移）：随 JSON 透传，运行时暂未读取。
        self.shift = tuple(data.get("shift", [0, 0]))
        # 游戏接线坐标（P2/P1D.2）：master 原点在旧路径落在 (sx+delta) 处；
        # delta = root_matrix(plan).t − anchor = shift + body 平移。
        # 仅留档：运行时注册走 game_feet/blit_pos，本字段无消费方。
        self.root_delta = tuple(data.get("root_delta",
                                         [self.shift[0], self.shift[1]]))
        # 脚中心注册点（master 空间）：旧 clip anchor 即此约定；绘制时把该点
        # 放到 (sx, sy)，镜像轴同样过该点（见 blit_pos）。
        self.game_feet = tuple(data.get("game_feet", [0.0, 0.0]))
        self.base_dir = Path(base_dir)
        self.attach = export["attachments"]
        self._data_rows = data["frames_data"]
        self.appearances = tuple(map(tuple, data.get("appearances", ())))
        # P5 悟空导出缺少朝向字段。保留旧 compose 的素材坐标约定供 UI 和母带审计使用。
        self.legacy_left_art = name.startswith("wukong/") and "source_facing" not in data
        self.source_facing = data.get("source_facing", 1)
        if self.source_facing not in (-1, 1):
            raise HeroEntryError(f"{name}: invalid source facing")
        self.version = version or hashlib.sha256(
            json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]
        self.overrides = [ov for ov in export.get("overrides", [])
                          if ov.get("scope", {}).get("action") == name]
        self.cache = OrderedDict()
        # P6.2 计量：缓存容量探针可按条目覆盖（默认仍 MAX_CACHE，行为不变）。
        self.cache_cap = MAX_CACHE
        self.stats = {"hits": 0, "misses": 0, "evictions": 0,
                      "rebuild_ms": 0.0}
        self._surface_cache = {}
        self._bounds_min = [0.0, 0.0]
        self._bounds_max = [0.0, 0.0]
        self.margin = 24
        self._prepare()

    # ------------------------------------------------------------ 准备与校验
    def _prepare(self):
        """发布前校验：所有静态引用与覆盖引用必须可解析（契约样例 4/5）。
        同时按世界矩阵包围盒算画布边距（内容可越出 master 原点负侧）。"""
        # 帧数据行数必须与声明帧数一致：loop 回绕索引 (frame-1) % frames
        # 在行数不足时会越界；工具产出恒一致，这里防手改 JSON。
        if len(self._data_rows) != self.frames:
            raise HeroEntryError(
                f"{self.name}: frames_data rows {len(self._data_rows)} != frames {self.frames}")
        for row in self._rows():
            for entry in row["entries"]:
                art = entry.get("art")
                if art is None:
                    continue
                self._require_art(art, f"{self.name} f{row['frame']} {entry['path']}")
                meta = self.attach.get(art)
                if meta is None or meta.get("size") == [0, 0]:
                    continue
                w, h = meta["size"]
                px, py = meta["pivot"]
                a, b, c, d, x, y = entry["world"]
                for lx, ly in ((-px, -py), (w - px, -py), (-px, h - py), (w - px, h - py)):
                    wx, wy = a * lx + c * ly + x, b * lx + d * ly + y
                    self._bounds_min = [min(self._bounds_min[0], wx),
                                        min(self._bounds_min[1], wy)]
                    self._bounds_max = [max(self._bounds_max[0], wx),
                                        max(self._bounds_max[1], wy)]
        for ov in self.overrides:
            for art in ov.get("art", []):
                self._require_art(art, f"{self.name} override {ov.get('scope')}")
        self.ox0 = -int(math.floor(self._bounds_min[0])) + 4
        self.oy0 = -int(math.floor(self._bounds_min[1])) + 4
        self.size = (int(math.ceil(self._bounds_max[0])) - int(math.floor(self._bounds_min[0])) + 8,
                     int(math.ceil(self._bounds_max[1])) - int(math.floor(self._bounds_min[1])) + 8)

    def _require_art(self, art_key, where):
        meta = self.attach.get(art_key)
        if meta is None:
            raise HeroEntryError(f"{where}: unknown attachment {art_key}")
        if meta.get("png") is not None and not (self.base_dir / "attachments" / meta["png"]).is_file():
            raise HeroEntryError(f"{where}: missing attachment file {meta['png']}")

    def _rows(self):
        return self._data_rows

    # ------------------------------------------------------------ 采样
    def sample(self, frame, cloth, weapon):
        """逻辑帧 -> 绘制层序（含可见性判定与局部覆盖）。帧号 1 起。"""
        index = (frame - 1) % self.frames if self.loop else min(max(frame, 1), self.frames) - 1
        row = self._data_rows[index]
        layers = []
        for entry in row["entries"]:
            role = entry["role"]
            if role == "part":
                slot = entry["slot"]
                if slot not in (None, "cloth", "weapon"):
                    raise HeroEntryError(f"{self.name}: invalid slot {slot}")
                if slot and entry["value"] != (cloth if slot == "cloth" else weapon):
                    continue
            if role == "cloth":
                part = entry["part"]
                art_key = f"cloth/{part}/{cloth}"
            elif role == "weapon":
                art_key = f"weapon/{weapon}"
            elif role == "weapon8":
                if weapon != 8:
                    continue  # 子树仅在武器外观 8 时出现
                art_key = entry["art"]
            else:
                art_key = entry["art"]
            if not entry.get("vis", True):
                continue
            meta = self.attach.get(art_key)
            if meta is None or meta.get("size") == [0, 0]:
                continue  # 合法隐藏/空帧：不画且不报错
            layer = Layer(art_key, entry["world"], True, role,
                          inner=entry.get("inner"), part=entry.get("part"))
            for ov in self.overrides:
                scope = ov.get("scope", {})
                if "frame" in scope and scope["frame"] != row["frame"]:
                    continue
                if "part" in scope:
                    have = entry.get("part") or (
                        "weapon" if role in ("weapon", "weapon8") else None)
                    if scope["part"] != have:
                        continue
                if "appearance" in scope and scope["appearance"] not in (cloth, weapon):
                    continue
                arts = ov.get("art", [])
                if arts:
                    layer = Layer(arts[0], entry["world"], True, role,
                                  inner=entry.get("inner"), part=entry.get("part"))
            layers.append(layer)
        return row["frame"], layers

    # ------------------------------------------------------------ 附件表面
    def art_surface(self, art_key):
        surf = self._surface_cache.get(art_key)
        if surf is None:
            meta = self.attach[art_key]
            if meta.get("png") is None:
                surf = None
            else:
                image = pygame.image.load(str(self.base_dir / "attachments" / meta["png"]))
                try:
                    surf = image.convert_alpha()
                except pygame.error:
                    surf = image  # 无显示环境（测试/离屏）：直接用加载表面
            self._surface_cache[art_key] = surf
        return surf

    def preload(self, report=None):
        """P2.1 启动接线：把本条目引用的附件全部预载入缓存。

        report 回调收到每个 PNG 的字节数，与 Assets.load_step 的进度口径一致。
        """
        seen = set()
        for row in self._data_rows:
            for e in row["entries"]:
                key = e.get("art")
                if not key or key in seen or key not in self.attach:
                    continue
                seen.add(key)
                meta = self.attach[key]
                if meta.get("png") is None:
                    continue
                self.art_surface(key)
                if report is not None:
                    report((self.base_dir / "attachments" / meta["png"]).stat().st_size)

    # ------------------------------------------------------------ 合成
    def compose(self, frame, cloth, weapon, facing=1, bake=0, *, keep=True):
        """合成画布（缓存）。返回 (surface, anchor_in_canvas)；facing<0 整画布镜像。

        keep=False（P6.2 守卫探针用）：照常合成验证但不驻留缓存、不触发逐出。
        """
        key = (frame, cloth, weapon, facing, bake, self.version)
        hit = self.cache.get(key)
        if hit is not None:
            self.cache.move_to_end(key)
            self.stats["hits"] += 1
            return hit
        self.stats["misses"] += 1
        t0 = time.perf_counter()
        row_frame, layers = self.sample(frame, cloth, weapon)
        canvas_w, canvas_h = self.size
        ox, oy = self.ox0, self.oy0
        surface = pygame.Surface((canvas_w, canvas_h), pygame.SRCALPHA)
        for layer in layers:
            base = self.art_surface(layer.art_key)
            if base is None:
                continue
            placed = self._placed(base, layer)
            if placed is None:
                continue
            surface.blit(placed[0], (placed[1][0] + ox, placed[1][1] + oy))
        if facing * self.source_facing < 0:
            surface = pygame.transform.flip(surface, True, False)
            ox = canvas_w - ox
        # 锚点语义：返回 master 原点 (0,0) 在画布中的位置；游戏侧以其为
        # 精灵注册点对齐 (sx, sy)。P2 接线时再叠加玩家坐标换算。
        result = (surface, (ox, oy))
        self.stats["rebuild_ms"] += (time.perf_counter() - t0) * 1000.0
        if not keep:
            return result
        self.cache[key] = result
        while len(self.cache) > self.cache_cap:
            self.cache.popitem(last=False)
            self.stats["evictions"] += 1
        return result

    def snapshot(self, frame, cloth, weapon, facing=1, bake=0):
        """透明快照 = 生成时画布的不可变副本（之后换装不影响）。"""
        surface, anchor = self.compose(frame, cloth, weapon, facing, bake)
        return surface.copy(), anchor

    def blit_pos(self, sx: float, sy: float, facing: int = 1, scale: float = 1.0):
        """合成画布相对游戏注册点 (sx, sy) 的 blit 原点。

        master 脚中心 (game_feet) 落在 (sx, sy)；facing<0 时镜像轴同样过该点
        （画布先左右翻转再平移，故朝向切换不改变落脚位置）。scale 用于片头
        等放大场景：脚中心与画布整体同比例放大。
        """
        fx, fy = self.game_feet
        ox0, oy0 = self.ox0, self.oy0
        w = self.size[0]
        cx = (fx + ox0) if facing * self.source_facing > 0 else (w - fx - ox0)
        return (sx - scale * cx, sy - scale * (fy + oy0))

    def _placed(self, base, layer):
        """按世界矩阵把附件摆到画布：返回 (transformed, (x, y))。"""
        sx, sy, theta, mirror, tx, ty = decompose(layer.world)
        meta = self.attach[layer.art_key]
        px, py = meta["pivot"]
        w, h = base.get_size()
        surf = base
        if mirror:
            surf = pygame.transform.flip(surf, False, True)
            py = h - py
        if (sx, sy) != (1, 1):
            surf = pygame.transform.scale(surf, (max(1, round(w * sx)), max(1, round(h * sy))))
            px, py = px * sx, py * sy
        if abs(theta) > 1e-9:
            # pygame.transform.rotate 输出即旋转包围盒尺寸，内部不裁切；
            # 枢轴按"绕中心旋转"映射到新画布中心。
            phi = -math.degrees(theta)
            rad = math.radians(phi)
            w, h = surf.get_size()
            surf = pygame.transform.rotate(surf, phi)
            rw, rh = surf.get_size()
            dx, dy = px - w / 2, py - h / 2
            px = rw / 2 + dx * math.cos(rad) + dy * math.sin(rad)
            py = rh / 2 - dx * math.sin(rad) + dy * math.cos(rad)
        dest = (tx - px, ty - py)
        return surf, (round(dest[0]), round(dest[1]))


class SkeletalHeroRegistry:
    """hero/action 注册表：查表、准备、绘制、回退。"""

    def __init__(self, export_path, pilot_clips=()):
        path = Path(export_path)
        export = json.loads(path.read_bytes())
        self.bundle = "heroes" in export
        if self.bundle:
            self._load_bundle(path, export, pilot_clips)
            return
        # P5.0.4 枢轴溯源三分支：
        #   a) 带 origin-measured-v1 戳（hero_export 新口径 / merge_export
        #      规范化副本）：pivot 即实测值，直接使用；
        #   b) 无戳且整表哈希命中 P1A 存档表：沿用运行时 FFDec padding
        #      补偿（pivot+2）——仅精确匹配该存档，防误补偿他表；
        #   c) 其余（混表/漏规范化/未知来源）：发布任何动作——枢轴口径
        #      无法判定，宁可不发布。开发态全回退旧路径，冻结态由进场
        #      守卫明确失败。
        table = export["attachments"]
        table_hash = hashlib.sha256(
            json.dumps(table, sort_keys=True).encode()).hexdigest()
        stamp = export.get("pivots")
        self.legacy_table = False
        if stamp == "origin-measured-v1":
            pass
        elif table_hash == (
                "50e1f735b936b8b335cbaca5ef90cfce49c8a13c33cc83a33dc1b2731f09ea56"):
            for art in table.values():
                if art.get("png"):
                    art["pivot"] = [v + 2 for v in art["pivot"]]
        else:
            export = dict(export, actions={})
            self.legacy_table = True
        self.export = export
        self.base_dir = path.parent
        self.version = export.get("version", hashlib.sha256(
            json.dumps(export, sort_keys=True).encode()).hexdigest()[:16])
        self.pilot = set(pilot_clips)
        self.entries = {}
        self.errors = []
        if self.legacy_table:
            self.errors.append({
                "entry": "<attachments>",
                "error": "untracked pivot provenance (no origin-measured-v1 "
                         "stamp, not the pinned P1A archive table); regenerate "
                         "via tools/skeletal-hero/merge_export.py"})
        for name, data in export["actions"].items():
            try:
                self.entries[name] = HeroActionEntry(name, data, self.base_dir,
                                                     export, self.version)
            except Exception as exc:  # 与怪物注册表同口径：引用或结构损坏
                # 都只记一条并跳过，坏条目不发布也不拖垮注册表。
                self.errors.append({"entry": name, "error": str(exc)})

    def _load_bundle(self, path, export, pilot_clips):
        """Separate attachment roots, caches and failure domains per hero."""
        self.entries, self.errors, self.pilot = {}, [], set(pilot_clips)
        self.base_dir = path.resolve().parent
        self.export = {"actions": {}}
        self.legacy_table = False
        self.version = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        if export.get("schema") != 1 or set(export["heroes"]) != {"wukong", "tangseng"}:
            raise HeroEntryError("invalid hero bundle")
        for hero, spec in export["heroes"].items():
            names = spec["actions"]
            if not names or any(not n.startswith(hero + "/") for n in names):
                raise HeroEntryError(f"{hero}: invalid action list")
            self.export["actions"].update(dict.fromkeys(names))
            try:
                root = self.base_dir / hero
                src = root / "hero_actions.json"
                if not src.resolve().is_relative_to(self.base_dir):
                    raise HeroEntryError("invalid manifest path")
                raw = src.read_bytes()
                data = json.loads(raw)
                if ("heroes" in data or data.get("hero",hero) != hero
                        or set(data["actions"]) != set(names)
                        or hashlib.sha256(raw).hexdigest() != spec["sha256"]):
                    raise HeroEntryError("manifest mismatch")
                damaged = set()
                for key, meta in data["attachments"].items():
                    png = meta["png"]
                    if png is None:
                        continue
                    file = root / "attachments" / png
                    if (Path(png).name != png or not file.resolve().is_relative_to(root.resolve())
                            or not file.is_file()
                            or hashlib.sha256(file.read_bytes()).hexdigest() != meta["sha256"]):
                        damaged.add(key)
                child = SkeletalHeroRegistry(src, pilot_clips)
                for name, entry in child.entries.items():
                    used = {e.get("art") for row in entry._rows() for e in row["entries"]}
                    used.update(key for ov in entry.overrides for key in ov.get("art", []))
                    if used & damaged:
                        self.errors.append({"entry":name,"error":f"invalid art {sorted(used & damaged)}"})
                    else:
                        self.entries[name] = entry
                self.errors.extend(child.errors)
            except (ValueError, OSError, KeyError, TypeError, HeroEntryError) as exc:
                self.errors.append({"entry": hero, "error": str(exc)})

    def get(self, hero_action):
        return self.entries.get(hero_action)

    def prepare(self, hero_action):
        """准备/验证条目；与旧 pilot 争用同一 clip 时明确拒绝。"""
        if hero_action in self.pilot:
            raise PilotConflict(f"{hero_action} already served by --skeletal-pilot")
        if hero_action not in self.entries:
            detail = ("; ".join(f"{e['entry']}: {e['error']}" for e in self.errors)
                      or "not in export")
            raise HeroEntryError(f"unknown or unpublished hero action {hero_action}: {detail}")
        entry = self.entries[hero_action]
        entry._prepare()
        return entry

    def will_draw(self, hero_action):
        return hero_action in self.entries

    def png_paths(self):
        """全部已发布条目引用的附件 PNG 路径（去重），用于启动进度统计。"""
        seen = set()
        out = []
        for entry in self.entries.values():
            for row in entry._data_rows:
                for e in row["entries"]:
                    key = e.get("art")
                    if not key or (entry.base_dir, key) in seen:
                        continue
                    meta = entry.attach.get(key)
                    if meta and meta.get("png") is not None:
                        seen.add((entry.base_dir, key))
                        out.append(entry.base_dir / "attachments" / meta["png"])
        return out

    def preload(self, report=None):
        for entry in self.entries.values():
            entry.preload(report)

    def draw(self, hero_action, frame, cloth, weapon, surface, sx, sy,
             facing=1, alpha=255, bake=0, flash=None):
        """绘制单帧；查无条目返回 False（调用方回退旧路径）。

        flash 与旧 pilot 同口径：对合成画布整幅 BLEND_RGBA_ADD 叠色
        （受击闪白等），不进缓存键。
        """
        entry = self.entries.get(hero_action)
        if entry is None:
            return False
        # anchor 是 master 原点语义（导出字段），运行时注册统一走 blit_pos，
        # 此处显式弃用。
        canvas, _anchor = entry.compose(frame, cloth, weapon, facing, bake)
        image = canvas
        if flash is not None:
            image = canvas.copy()
            overlay = pygame.Surface(image.get_size(), pygame.SRCALPHA)
            overlay.fill((*flash, 0))
            image.blit(overlay, (0, 0), special_flags=pygame.BLEND_RGBA_ADD)
        if alpha < 255:
            if image is canvas:
                image = canvas.copy()
            image.set_alpha(alpha)
        bx, by = entry.blit_pos(sx, sy, facing)
        surface.blit(image, (round(bx), round(by)))
        return True
