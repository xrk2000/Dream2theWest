# -*- coding: utf-8 -*-
"""P6.3 负例语义锁定（工具级，合成数据，不依赖母带环境）：

1. validate_rows：错误检查点/重复检查点/缺检查点必须拒绝；
   review_over32 行仅在人工复核覆盖时放行。
2. review_evidence.check_inheritance：同键换图（哈希变更）与新增键
   必须拒绝自动继承；完全一致的行放行。
3. 运行时 png=None 静默跳过契约（合法空件形态）——正因如此，
   伪造 0×0 的拦截点在签收面（audit/candidates/build），见 P6.3 报告。
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

TOOLS = Path(__file__).resolve().parents[1] / "tools" / "skeletal-hero"
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # 兄弟模块 _make_export

from approval import validate_rows  # noqa: E402
from review_evidence import check_inheritance, verified_rows  # noqa: E402

from game.skeletal_hero import SkeletalHeroRegistry  # noqa: E402
from test_skeletal_hero import _make_export  # noqa: E402


def row(key, errors=(), over32=0):
    return {"key": list(key), "errors": list(errors), "over32": over32,
            "source_sha256": "a" * 64, "draw_sha256": "b" * 64}


KEY = ("wukong/hurt", 1, 1, 1, 1, "battle")


class ValidateRowsTest(unittest.TestCase):
    def test_failed_checkpoint_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            validate_rows([row(KEY, errors=["layers"])], ["wukong/hurt"])
        self.assertIn("Duplicate, failed or unexpected checkpoint", str(ctx.exception))

    def test_duplicate_checkpoint_rejected(self):
        rows = [row(KEY, errors=["review_over32"]), row(KEY,
                                                        errors=["review_over32"])]
        with self.assertRaises(ValueError) as ctx:
            validate_rows(rows, ["wukong/hurt"], reviewed={KEY})
        self.assertIn("Duplicate", str(ctx.exception))

    def test_review_over32_passes_only_when_reviewed(self):
        rows = [row(KEY, errors=["review_over32"], over32=2500)]
        # 未复核：该行按失败检查点拒绝
        with self.assertRaises(ValueError):
            validate_rows(rows, ["wukong/hurt"])
        # 复核覆盖：该行放行（最终因缺其余检查点报 Missing，属预期）
        with self.assertRaises(ValueError) as ctx:
            validate_rows(rows, ["wukong/hurt"], reviewed={KEY})
        self.assertTrue(str(ctx.exception).startswith("Missing"))


class CheckInheritanceTest(unittest.TestCase):
    def setUp(self):
        self.prior = {KEY: row(KEY, errors=["review_over32"], over32=2500)}

    def test_identical_row_passes(self):
        check_inheritance(self.prior, {KEY: row(KEY, errors=["review_over32"],
                                                over32=2500)})

    def test_changed_image_hash_rejected(self):
        current = row(KEY, errors=["review_over32"], over32=2500)
        current["draw_sha256"] = "c" * 64  # 同键换图后的运行时哈希
        with self.assertRaises(ValueError) as ctx:
            check_inheritance(self.prior, {KEY: current})
        self.assertIn("needs manual review", str(ctx.exception))

    def test_new_key_rejected(self):
        new_key = ("wukong/wait", 1, 1, 1, 1, "battle")
        current = {new_key: row(new_key, errors=["review_over32"])}
        with self.assertRaises(ValueError) as ctx:
            check_inheritance(self.prior, current)
        self.assertIn("needs manual review", str(ctx.exception))


class VerifiedRowsBindingTest(unittest.TestCase):
    def test_duplicate_checkpoint_detected(self):
        d = Path(tempfile.mkdtemp(prefix="p63_vr_"))
        self.addCleanup(shutil.rmtree, d, True)
        rows = [row(KEY), row(KEY)]
        (d / "rows.json").write_bytes(json.dumps(rows).encode())
        (d / "audit.json").write_bytes(json.dumps(
            {"results_sha256": __import__("hashlib").sha256(
                (d / "rows.json").read_bytes()).hexdigest()}).encode())
        with self.assertRaises(ValueError) as ctx:
            verified_rows(d)
        self.assertIn("Duplicate checkpoint", str(ctx.exception))


class ForgedEmptyPartRuntimeContractTest(unittest.TestCase):
    """png=None（伪造 0×0 的运行时形态）被静默跳过且不报错——合法空件
    cloth1/1 同机制；因此签收面（audit empty/layers + candidates/build）
    是伪造件的唯一拦截点（端到端见 negatives/N2）。"""

    @classmethod
    def setUpClass(cls):
        pygame.init()
        cls.addClassCleanup(pygame.quit)

    def test_none_png_layer_skipped_silently(self):
        tmp = Path(tempfile.mkdtemp(prefix="p63_silent_"))
        self.addClassCleanup(shutil.rmtree, tmp, True)
        export = _make_export(tmp)
        export["attachments"]["cloth/cloth1/2"]["png"] = None
        export["attachments"]["cloth/cloth1/2"]["size"] = [0, 0]
        (tmp / "hero_actions.json").write_text(json.dumps(export),
                                               encoding="utf8")
        reg = SkeletalHeroRegistry(tmp / "hero_actions.json")
        entry = reg.get("hero/test")
        _frame, layers = entry.sample(1, cloth=2, weapon=8)
        # 采样层即静默丢弃 None-png 部件（对照 test_sample_appearance_selection
        # 的三层基线）：伪造 0×0 在运行时不可见、不报错——拦截只能在签收面。
        self.assertEqual([l.art_key for l in layers], ["A", "W8"])
        self.assertIsNone(entry.art_surface("cloth/cloth1/2"))
        surf, _anchor = entry.compose(1, 2, 8)  # 不抛错
        self.assertIsNotNone(surf)


if __name__ == "__main__":
    unittest.main()
