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


if __name__ == "__main__":
    unittest.main()
