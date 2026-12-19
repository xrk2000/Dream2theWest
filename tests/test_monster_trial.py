import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from game.assets import Assets
from game.enemies import Monster
from tools.monster_bundle import STASH, ROOT, inspect_manifest, read, inside


class MonsterTrial(unittest.TestCase):
    def test_grab_target_overrides_player(self):
        m = Monster.__new__(Monster)
        m.action_spec = read(ROOT / "data/monsters.json")["23"]["actions"]["hit5"]
        m._world = NS(player=NS(hero="tangseng"))
        clip = NS(frames=[], frame_count=130)
        for hero, expected in m.action_spec["frame_variants"].items():
            m.grab_target = NS(hero=hero)
            for i, art in enumerate(expected, 1):
                m.frame = i
                self.assertEqual(m._display_frame_index(clip), art - 1)
                self.assertEqual(m.frame, i)
        m.frame = 46
        m.grab_target = None
        self.assertEqual(m._display_frame_index(clip), 46)
        m._world = None
        self.assertEqual(m._display_frame_index(clip), 45)

    def test_prepare_failure_restores_only_one_clip(self):
        name = "monster/6/wait"
        other = "monster/6/hit2"
        assets = Assets.__new__(Assets)
        assets.root = ROOT / "assets"
        assets.skeletal_pilot = None
        rig = Mock()
        rig.prepare.side_effect = ValueError("injected")
        registry = NS(rigs={name: rig, other: object()}, errors=[])
        assets.skeletal_monster = registry
        data = read(assets.root / "manifest.json")["clips"][name]
        with patch("game.assets.pygame.image.load"):
            self.assertEqual(len(assets._clip_from(name, data).frames), len(data["frames"]))
        self.assertEqual(set(registry.rigs), {other})
        self.assertEqual(registry.errors[0]["entry"], name)
        registry.rigs[name] = rig
        with self.assertRaises(ValueError):
            assets._clip_from(name, dict(data, frames=[]))

    def test_inventory_guards(self):
        manifest = STASH / "monster-pilot/production/manifest.json"
        if not manifest.exists():
            self.skipTest("requires production archive")
        entries = read(manifest)["rigs"]
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "manifest.json"
            first = str((manifest.parent / entries[0]).resolve())
            for items, error in (([], "Missing clips"), ([first, first], "duplicate"),
                                 ([str(file)], "Outside")):
                file.write_text(json.dumps({"rigs": items}))
                with self.assertRaisesRegex(ValueError, error):
                    inspect_manifest(file, STASH)
            with self.assertRaises(FileNotFoundError):
                inside(Path(tmp), Path(tmp) / "missing.png")
