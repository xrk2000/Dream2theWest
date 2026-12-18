# -*- coding: utf-8 -*-
"""P6.1 背包连续换装测量：48 外观组合 × 3 遍构建背包预览面。

与包内背包同一渲染代码路径（Backpack.build_preview_surface）。
冻结两包对称执行：full（无英雄 payload，旧纸娃娃路径）与 slim（英雄
骨骼 compose 路径）各自记录逐次耗时、工作集曲线、进程峰值与英雄缓存
终态，写入 JSON（--perf-dress <path>）。
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path


class _PMC_EX(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t)]


def _mem():
    """(当前工作集, 进程峰值工作集) 字节；非 Windows 返回 (0, 0)。"""
    if sys.platform != "win32":
        return 0, 0
    pmc = _PMC_EX()
    pmc.cb = ctypes.sizeof(_PMC_EX)
    if not ctypes.windll.psapi.GetProcessMemoryInfo(
            wintypes.HANDLE(-1), ctypes.byref(pmc), pmc.cb):
        return 0, 0
    return int(pmc.WorkingSetSize), int(pmc.PeakWorkingSetSize)


def _surf_bytes(surf) -> int:
    try:
        return surf.get_width() * surf.get_height() * surf.get_bytesize()
    except Exception:
        return 0


def _cache_stats(rig):
    """英雄缓存内存口径，与 GameApp._hero_cache_stats 一致。"""
    entries = total = parts = part_total = 0
    if rig is not None:
        for e in rig.entries.values():
            entries += len(e.cache)
            for item in e.cache.values():
                total += _surf_bytes(item[0])
            part_cache = getattr(e, "_surface_cache", None) or {}
            parts += len(part_cache)
            for s in part_cache.values():
                if s is not None:
                    part_total += _surf_bytes(s)
    return {"cache_entries": entries, "cache_bytes": total,
            "part_entries": parts, "part_bytes": part_total}


def run(app, out_path: Path, passes: int = 3) -> dict:
    from game import backpack as BP

    rig = getattr(app.assets, "skeletal_hero", None)
    times_ms, ws_samples = [], []
    peak = 0
    t_all = time.perf_counter()
    for _ in range(passes):
        for cloth in range(1, 7):
            for weapon in range(1, 9):
                t0 = time.perf_counter()
                BP.build_preview_surface(app.assets, "wukong", 10, cloth, weapon)
                times_ms.append((time.perf_counter() - t0) * 1000.0)
                ws, pk = _mem()
                ws_samples.append(ws)
                peak = max(peak, pk)
    total_s = time.perf_counter() - t_all
    times = sorted(times_ms)
    n = len(times)
    out = {"combos": n, "passes": passes,
           "build_median_ms": times[n // 2],
           "build_p95_ms": times[int(n * 0.95) - 1],
           "build_max_ms": times[-1],
           "times_ms": times_ms,
           "peak_working_set": peak,
           "working_set_last": ws_samples[-1] if ws_samples else 0,
           "working_set_min": min(ws_samples) if ws_samples else 0,
           "rig": rig is not None,
           "scene": getattr(app, "state", ""),
           "total_s": total_s,
           **_cache_stats(rig)}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(out_path) + ".tmp")
    tmp.write_text(json.dumps(out), encoding="utf8")
    os.replace(tmp, out_path)
    return out
