import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from game.effect_registry import EFFECTS, configure_packaged_effects


class BundledEffectTests(unittest.TestCase):
    def test_default_and_per_clip_withdrawal(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        configure_packaged_effects(root)
        self.assertTrue(all(s.switch not in os.environ for s in EFFECTS.values()))
        folder = root / "skeletal" / "effects"
        folder.mkdir(parents=True)
        os.environ["ZMXY_FX_CURE"] = "0"
        configure_packaged_effects(root)
        for clip, spec in EFFECTS.items():
            if clip == "cure":
                self.assertFalse(os.environ.get(spec.switch))
            else:
                self.assertEqual(Path(os.environ[spec.switch]), folder / clip)
