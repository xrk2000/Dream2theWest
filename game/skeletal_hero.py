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
        self.base_dir = Path(base_dir)
        self.attach = export["attachments"]
        self._data_rows = data["frames_data"]
        self.version = version or hashlib.sha256(
            json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]
        self.overrides = [ov for ov in export.get("overrides", [])
                          if ov.get("scope", {}).get("action") == name]
        self.cache = OrderedDict()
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

    # ------------------------------------------------------------ 合成
    def compose(self, frame, cloth, weapon, facing=1, bake=0):
        """合成画布（缓存）。返回 (surface, anchor_in_canvas)；facing<0 整画布镜像。"""
        key = (frame, cloth, weapon, facing, bake, self.version)
        hit = self.cache.get(key)
        if hit is not None:
            self.cache.move_to_end(key)
            return hit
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
        if facing < 0:
            surface = pygame.transform.flip(surface, True, False)
            ox = canvas_w - ox
        # 锚点语义：返回 master 原点 (0,0) 在画布中的位置；游戏侧以其为
        # 精灵注册点对齐 (sx, sy)。P2 接线时再叠加玩家坐标换算。
        result = (surface, (ox, oy))
        self.cache[key] = result
        while len(self.cache) > MAX_CACHE:
            self.cache.popitem(last=False)
        return result

    def snapshot(self, frame, cloth, weapon, facing=1, bake=0):
        """透明快照 = 生成时画布的不可变副本（之后换装不影响）。"""
        surface, anchor = self.compose(frame, cloth, weapon, facing, bake)
        return surface.copy(), anchor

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
        self.export = export
        self.base_dir = path.parent
        self.version = export.get("version", hashlib.sha256(
            json.dumps(export, sort_keys=True).encode()).hexdigest()[:16])
        self.pilot = set(pilot_clips)
        self.entries = {}
        self.errors = []
        for name, data in export["actions"].items():
            try:
                self.entries[name] = HeroActionEntry(name, data, self.base_dir,
                                                     export, self.version)
            except Exception as exc:  # 与怪物注册表同口径：引用或结构损坏
                # 都只记一条并跳过，坏条目不发布也不拖垮注册表。
                self.errors.append({"entry": name, "error": str(exc)})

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

    def draw(self, hero_action, frame, cloth, weapon, surface, sx, sy,
             facing=1, alpha=255, bake=0):
        """绘制单帧；查无条目返回 False（调用方回退旧路径）。"""
        entry = self.entries.get(hero_action)
        if entry is None:
            return False
        canvas, anchor = entry.compose(frame, cloth, weapon, facing, bake)
        image = canvas
        if alpha < 255:
            image = canvas.copy()
            image.set_alpha(alpha)
        surface.blit(image, (round(sx - anchor[0]), round(sy - anchor[1])))
        return True
