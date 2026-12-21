import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import pygame

from game.effect_registry import EFFECTS, load_frames


class EffectRegistryTest(unittest.TestCase):
    def test_independent_packages(self):
        self.assertEqual(len(EFFECTS), 9)
        self.assertEqual(len({s.switch for s in EFFECTS.values()}), 9)
        self.assertEqual(len({s.manifest for s in EFFECTS.values()}), 9)

    def test_atomic_load_and_blank_tail(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "attachments").mkdir()
        image = root / "attachments" / "1.png"
        pygame.image.save(pygame.Surface((4, 4)), image)
        item = dict(png=image.name, size=[4, 4], pivot=[1, 2],
                    sha256=hashlib.sha256(image.read_bytes()).hexdigest())
        meta = root / "meta.json"
        data = {"1": item, "2": dict(item, png="2.png"), "3": {"png": None}}
        raw = json.dumps(data).encode()
        digest = hashlib.sha256(raw).hexdigest()
        meta.write_bytes(raw)
        self.assertEqual(load_frames(root, digest), {})
        second = image.with_name("2.png")
        second.write_bytes(image.read_bytes())
        frames = load_frames(root, digest)
        self.assertEqual(frames[1][1], [1, 2])
        self.assertIsNone(frames[3])
        meta.write_bytes(raw + b" ")
        self.assertEqual(load_frames(root, digest), {})
        meta.write_bytes(raw)
        second.write_bytes(b"broken")
        self.assertEqual(load_frames(root, digest), {})
