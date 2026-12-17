"""P5.0 tool gates: merge export rules, pivot provenance, nomination guard."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import pygame

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "tools/skeletal-hero"
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(REPO))

import merge_export  # noqa: E402
from game.skeletal_hero import SkeletalHeroRegistry  # noqa: E402


def _png(path, size=(2, 2), color=(255, 0, 0, 255)):
    path.parent.mkdir(parents=True, exist_ok=True)
    surf = pygame.Surface(size, pygame.SRCALPHA)
    surf.fill(color)
    pygame.image.save(surf, str(path))
    import hashlib
    return path.name, hashlib.sha256(path.read_bytes()).hexdigest()


def _export(base, actions, arts, stamp=None, art_key="A"):
    """Minimal export: actions = {name: frames}; arts = {key: (png, sha, pivot)}."""
    attachments = {}
    (base / "attachments").mkdir(parents=True, exist_ok=True)
    for key, (png, sha256, pivot) in arts.items():
        attachments[key] = dict(png=png, size=[0, 0] if png is None else [2, 2],
                                pivot=pivot, sha256=sha256 or "")
    rows = [{"frame": f, "internals": {},
             "entries": [{"path": "1", "symbol": 10, "role": "body",
                          "world": [1, 0, 0, 1, 0, 0], "vis": True,
                          "art": art_key},
                         {"path": "2", "symbol": 11, "role": "body",
                          "world": [1, 0, 0, 1, 0, 0], "vis": False,
                          "art": "E"}]}
            for f in range(1, actions[0][1] + 1)]
    data = dict(schema=1, unit="TEST", date="2026-12-14",
                master=dict(path="x", sha256="x"), actions={}, attachments=attachments,
                overrides=[], refs={})
    if stamp:
        data["pivots"] = stamp
    for name, frames in actions:
        data["actions"][name] = dict(frames=frames, loop=True, canvas=[8, 4],
                                     anchor=[0, 0], shift=[0, 0], sprite=1,
                                     frames_data=rows[:frames])
    (base / "hero_actions.json").write_text(json.dumps(data))
    return data


class MergeExportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        pygame.display.init()

    def test_merge_reuse_and_reject(self):
        base, add, out = self.root/"base", self.root/"add", self.root/"out"
        name, sha256 = _png(base/"attachments/A.png")
        _export(base, [("wukong/wait", 1)], {"A": (name, sha256, [1, 1])},
                stamp="origin-measured-v1")
        name2, sha2 = _png(add/"attachments/A.png", color=(0, 255, 0, 255))
        _export(add, [("wukong/walk", 1)], {"A": (name2, sha2, [1, 1])},
                stamp="origin-measured-v1")
        with self.assertRaises(SystemExit):
            merge_export.main(["--base", str(base), "--add", str(add),
                               "--out", str(out)])
        self.assertFalse(out.exists())  # refused: nothing written

    def test_merge_aa_tolerance(self):
        # FFDec 非确定性：同一附件在不同 track 渲染出少量 1 单位/通道的
        # 抗锯齿差（P5.4 hit3 cloth2/6 实证 4px）。尺寸/枢轴相同且差异
        # 占比极小 → 容忍并保留 base 版本；输出注明被容忍键。
        base, add, out = self.root/"base", self.root/"add", self.root/"out"
        surf = pygame.Surface((40, 40), pygame.SRCALPHA)
        surf.fill((255, 0, 0, 255))
        (base/"attachments").mkdir(parents=True, exist_ok=True)
        pygame.image.save(surf, str(base/"attachments/A.png"))
        import hashlib
        sha_base = hashlib.sha256((base/"attachments/A.png").read_bytes()).hexdigest()
        arr = pygame.image.tobytes(surf, "RGBA")
        noisy = pygame.image.frombytes(
            bytes(b ^ 1 if (i // 4) in (0, 5, 100, 900) else b
                  for i, b in enumerate(arr)), (40, 40), "RGBA")
        (add/"attachments").mkdir(parents=True, exist_ok=True)
        pygame.image.save(noisy, str(add/"attachments/A.png"))
        _export(base, [("wukong/wait", 1)], {"A": ("A.png", sha_base, [1, 1]),
                                             "E": (None, None, [1004, 1004])},
                stamp="origin-measured-v1")
        sha_add = hashlib.sha256((add/"attachments/A.png").read_bytes()).hexdigest()
        _export(add, [("wukong/walk", 1)], {"A": ("A.png", sha_add, [1, 1])},
                stamp="origin-measured-v1")
        merge_export.main(["--base", str(base), "--add", str(add),
                           "--out", str(out)])
        merged = json.loads((out/"hero_actions.json").read_bytes())
        self.assertEqual(merged["attachments"]["A"]["sha256"], sha_base)

    def test_merge_aa_budget_boundaries(self):
        # 行使预算分支（非 ±1 噪声路径）：>max_delta 的差异像素在预算内
        # → 容忍保留 base；超预算 → 拒绝合并（clash，输出目录不落盘）。
        import hashlib
        for changed, expect_tolerated in ((2, True), (20, False)):
            with self.subTest(changed=changed):
                root = self.root/f"budget_{changed}"
                base, add, out = root/"base", root/"add", root/"out"
                surf = pygame.Surface((40, 40), pygame.SRCALPHA)
                surf.fill((255, 0, 0, 255))
                (base/"attachments").mkdir(parents=True)
                pygame.image.save(surf, str(base/"attachments/A.png"))
                sha_base = hashlib.sha256(
                    (base/"attachments/A.png").read_bytes()).hexdigest()
                noisy = surf.copy()
                for i in range(changed):
                    noisy.set_at((i * 2, 0), (0, 0, 255, 255))  # 每通道差 255 > 1
                (add/"attachments").mkdir(parents=True)
                pygame.image.save(noisy, str(add/"attachments/A.png"))
                sha_add = hashlib.sha256(
                    (add/"attachments/A.png").read_bytes()).hexdigest()
                _export(base, [("wukong/wait", 1)],
                        {"A": ("A.png", sha_base, [1, 1]),
                         "E": (None, None, [1004, 1004])},
                        stamp="origin-measured-v1")
                _export(add, [("wukong/walk", 1)],
                        {"A": ("A.png", sha_add, [1, 1]),
                         "E": (None, None, [1004, 1004])},
                        stamp="origin-measured-v1")
                if expect_tolerated:
                    merge_export.main(["--base", str(base), "--add", str(add),
                                       "--out", str(out)])
                    merged = json.loads((out/"hero_actions.json").read_bytes())
                    self.assertEqual(
                        merged["attachments"]["A"]["sha256"], sha_base,
                        "within budget: base version must be kept")
                else:
                    with self.assertRaises(SystemExit):
                        merge_export.main(["--base", str(base), "--add", str(add),
                                           "--out", str(out)])
                    self.assertFalse(out.exists())

    def test_merge_merges_and_stamps(self):
        # 带戳 add 直接按戳发布（旧表哈希烘焙路径由 P5 作业产物间接覆盖）。
        base, add, out = self.root/"base", self.root/"add", self.root/"out"
        name, sha256 = _png(base/"attachments/A.png")
        _export(base, [("wukong/wait", 1)], {"A": (name, sha256, [1, 1]),
                                            "E": (None, None, [1004, 1004])})
        name2, sha2 = _png(add/"attachments/B.png", color=(0, 0, 255, 255))
        _export(add, [("wukong/walk", 1)], {"B": (name2, sha2, [2, 2])},
                stamp="origin-measured-v1", art_key="B")
        merge_export.main(["--base", str(base), "--add", str(add),
                           "--out", str(out)])
        merged = json.loads((out/"hero_actions.json").read_bytes())
        self.assertEqual(sorted(merged["actions"]), ["wukong/wait", "wukong/walk"])
        self.assertEqual(merged["pivots"], "origin-measured-v1")
        reg = SkeletalHeroRegistry(out/"hero_actions.json")
        self.assertEqual(reg.errors, [])
        for action in ("wukong/wait", "wukong/walk"):
            self.assertIsNotNone(reg.get(action))


class PivotProvenanceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        pygame.display.init()

    def _write(self, data):
        (self.root/"attachments").mkdir(exist_ok=True)
        (self.root/"hero_actions.json").write_text(json.dumps(data))

    def test_stamped_and_unknown(self):
        (self.root / "attachments").mkdir(parents=True)
        name, sha256 = _png(self.root/"attachments/A.png")
        data = dict(schema=1, pivots="origin-measured-v1",
                    actions={"wukong/x": dict(frames=1, loop=True, canvas=[8, 4],
                                              anchor=[0, 0], shift=[0, 0], sprite=1,
                                              frames_data=[dict(frame=1, internals={},
                                                                entries=[])]),
                             "wukong/y": dict(frames=1, loop=True, canvas=[8, 4],
                                              anchor=[0, 0], shift=[0, 0], sprite=1,
                                              frames_data=[dict(frame=1, internals={},
                                                                entries=[])]),
                             },
                    attachments={"A": dict(png=name, size=[2, 2], pivot=[1, 1],
                                           sha256=sha256)})
        self._write(data)
        reg = SkeletalHeroRegistry(self.root/"hero_actions.json")
        self.assertFalse(reg.legacy_table)
        self.assertIn("wukong/x", reg.entries)
        # 无戳且非钉定存档表 -> 毒化：全部不发布，可观察错误
        del data["pivots"]
        self._write(data)
        reg2 = SkeletalHeroRegistry(self.root/"hero_actions.json")
        self.assertTrue(reg2.legacy_table)
        self.assertEqual(reg2.entries, {})
        self.assertTrue(reg2.errors and "provenance" in reg2.errors[0]["error"])


class NominationGuardTest(unittest.TestCase):
    def test_candidate_accepts_non_nominated(self):
        import build_release
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cand = Path(tmp.name)/"cand.json"
        cand.write_text(json.dumps({"accepted": ["wukong/definitely_not_nominated"],
                                    "rejected": {}, "fingerprints": {}}))
        p = build_release.argparse.Namespace(
            candidate=cand, withdraw=None, variant="slim", export=None,
            approval=None, out=None, mode="check")
        with self.assertRaises(SystemExit):
            build_release.resolve_actions(p)


class ShearGuardTest(unittest.TestCase):
    """P5.4 hit3：衣层剪切矩阵 --allow-shear 按动作放行，默认仍 fail-closed。

    母带 hit3 实证剪切只在 cloth 层（f3 cloth3 ≈-0.177、f5-f11 cloth2 ≈+0.077）；
    放行仅作用于衣容器 check_matrix，body/weapon 仍拒绝。运行时 decompose 丢弃
    剪切（与旧纸娃娃 _affine 同口径），审计对母带偏差走 review_over32 复核。
    """

    def setUp(self):
        pygame.display.init()

    def _sheared(self):
        from tools.swf_rig.movie import Matrix
        # hit3 f3 cloth3 实测矩阵（shear = a*c + b*d ≈ -0.177）
        return Matrix(1.13, -0.084, -0.082, 1.009, 35.55, 52.15)

    def test_shear_rejected_by_default(self):
        from tools.swf_rig.hero_export import check_matrix
        with self.assertRaises(ValueError):
            check_matrix(self._sheared(), "test")

    def test_shear_allowed_returns_amount(self):
        from tools.swf_rig.hero_export import check_matrix
        shear = check_matrix(self._sheared(), "test", allow_shear=True)
        self.assertAlmostEqual(shear, -0.177, places=2)

    def test_singular_rejected_even_when_allowed(self):
        from tools.swf_rig.hero_export import check_matrix
        from tools.swf_rig.movie import Matrix
        with self.assertRaises(ValueError):
            check_matrix(Matrix(0, 0, 0, 0, 0, 0), "test", allow_shear=True)

    def test_orthogonal_matrix_unaffected(self):
        from tools.swf_rig.hero_export import check_matrix
        from tools.swf_rig.movie import Matrix
        self.assertAlmostEqual(check_matrix(Matrix(1, 0, 0, 1, 5, 5), "test"), 0.0)
        # 旋转+缩放（无剪切）也不受影响
        import math
        ct, st = math.cos(0.5), math.sin(0.5)
        self.assertAlmostEqual(
            check_matrix(Matrix(2 * ct, 2 * st, -3 * st, 3 * ct, 0, 0), "test"), 0.0)


class HeroExportFxTest(unittest.TestCase):
    """P5.4 hit3：带滤镜 body MovieClip 折叠时把 effect 烘焙进唯一静态子
    附件（_leaf effect，sig 变化 → 新 art key），裸内容节点供 game_feet
    稳定口径——注册点不随辉光 padding 漂移（实证 251 辉光曾使
    game_feet.x 漂 +2.5，全身错位）。"""

    def setUp(self):
        from tools.swf_rig.movie import Instance, Matrix
        from tools.swf_rig.scene import Node
        self.Instance, self.Matrix, self.Node = Instance, Matrix, Node
        pygame.display.init()

    def _leaf(self, effect=None):
        from tools.swf_rig.hero_export import _leaf
        obj = self.Instance(depth=7, symbol=251, born=1)
        return _leaf(self.Node(obj, None), self.Matrix(x=3, y=4), effect)

    def test_bake_changes_sig_and_keeps_bare(self):
        bare = self._leaf()
        baked = self._leaf(effect=(b"fx", b"col", 0, b""))
        self.assertNotIn("bare_nodes", bare)                      # 无滤镜不受影响
        self.assertNotEqual(bare["sig"], baked["sig"])            # sig 变化 → 新 art key
        self.assertEqual(baked["nodes"][0].item.filters, b"fx")   # 烘焙生效
        self.assertEqual(baked["bare_nodes"][0].item.filters, b"")  # 裸节点无祖先 effect
        self.assertEqual(baked["nodes"][0].item.matrix, self.Matrix())  # 渲染矩阵归零
        self.assertEqual(baked["world"].values(), [1, 0, 0, 1, 3, 4])   # world 不变

    def test_hit3_bake_structure(self):
        # 真实母带：hit3 的 254（火焰，f1-9 有子、f10-11 空帧）逐帧烘焙；
        # 245 的逐帧变体同样带裸节点（246 逐帧 filter/color）→ 共 11 个。
        from tools.swf_rig.movie import Movie
        from tools.swf_rig import scene
        from tools.swf_rig.hero_export import export_action
        master = REPO.parent / "zmxy1_swf/母带/角色/已还原/Role_v7.swf"
        if not master.is_file():
            self.skipTest("master SWF not available")
        _m, plan = scene.discover("wukong/hit3", swf=master)
        movie = Movie(master.read_bytes())
        bindings, art_nodes, bare_nodes, bake_frames = export_action(
            movie, "hit3", plan["sprite"], 11, scene.root_matrix(plan),
            allow_shear=True)
        self.assertEqual(len(bindings), 11)
        self.assertEqual(len(bare_nodes), 11)  # 5 个火焰帧 art + 245 的 6 个逐帧变体
        # hit3 每帧含静态衣/武/叶子（非 FX-only）→ 不触发画布烘焙。
        self.assertEqual(bake_frames, {})
        for key, nodes in bare_nodes.items():
            self.assertIn(key, art_nodes)
            baked = art_nodes[key][2][0].item
            self.assertTrue(baked.filters or baked.color or baked.blend
                            or baked.opaque)

    def test_hit7_canvas_bake_candidates(self):
        # 真实母带：hit7 f3–f9 顶层仅动画 clip（338/205）→ 结构烘焙候选；
        # f1/f2/f10–12 含 cloth/weapon 容器（top_animated_only=False）不是
        # 候选。主流程 out_of_canvas ∧ far_from_identity 双门再剔除 f9（单位
        # 尺度不溢出画布）留 f3–8（端到端证据：批报告 §11，审计 f3–8 全
        # 576 行 over32=0）。
        from tools.swf_rig.movie import Movie
        from tools.swf_rig import scene
        from tools.swf_rig.hero_export import export_action
        master = REPO.parent / "zmxy1_swf/母带/角色/已还原/Role_v7.swf"
        if not master.is_file():
            self.skipTest("master SWF not available")
        _m, plan = scene.discover("wukong/hit7", swf=master)
        movie = Movie(master.read_bytes())
        bindings, art_nodes, bare_nodes, bake_frames = export_action(
            movie, "hit7", plan["sprite"], 12, scene.root_matrix(plan))
        self.assertEqual(sorted(bake_frames), [3, 4, 5, 6, 7, 8, 9])
        # 双门输入区分：f3 首 entry 放置矩阵极端拉伸（4.6/0.782），f9 单位
        # 尺度 → far_from_identity/out_of_canvas 只放行 f3–8。
        w3 = bindings[2]["entries"][0]["world"]
        w9 = bindings[8]["entries"][0]["world"]
        self.assertAlmostEqual(w3[0], 4.6, places=3)
        self.assertAlmostEqual(w3[3], 0.782, places=3)
        self.assertEqual(w9[0], 1.0)
        self.assertEqual(w9[3], 1.0)

    def test_hit10_empty_frames_negative_case(self):
        # 真实母带：hit10 身体 clip f3-70 真值空帧（战斗语义全在引擎事件），
        # f1/f2 顶层含 cloth 容器（非 FX-only）→ 无画布烘焙候选；
        # 70 行中仅 f1/f2 有 entries（审计空帧负例口径的事实基础，
        # 见 jobs/hero-p5-wukong-hit10-20261217-01/NOTES.md）。
        from tools.swf_rig.movie import Movie
        from tools.swf_rig import scene
        from tools.swf_rig.hero_export import export_action
        master = REPO.parent / "zmxy1_swf/母带/角色/已还原/Role_v7.swf"
        if not master.is_file():
            self.skipTest("master SWF not available")
        _m, plan = scene.discover("wukong/hit10", swf=master)
        movie = Movie(master.read_bytes())
        bindings, art_nodes, bare_nodes, bake_frames = export_action(
            movie, "hit10", plan["sprite"], 70, scene.root_matrix(plan),
            allow_shear=True)
        self.assertEqual(bake_frames, {})
        with_entries = [i + 1 for i, fd in enumerate(bindings) if fd["entries"]]
        self.assertEqual(with_entries, [1, 2])
        shears = [e["shear"] for fd in bindings for e in fd["entries"]
                  if "shear" in e]
        self.assertEqual(shears, [0.0581, 0.0581])


if __name__ == "__main__":
    unittest.main()
