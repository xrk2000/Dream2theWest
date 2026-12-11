"""Smoke test: vendored runtime default resolves and the pilot config loads.

Skips when the stash pilot assets are absent so the suite stays portable.
"""

import json
import sys
from pathlib import Path
import unittest

REPO = Path(__file__).resolve().parents[1]
STASH = REPO.parent / "spine-animation-stash"
PILOT = STASH / "original-pilot"


class SkeletalPilotVendoredRuntimeTest(unittest.TestCase):
    def test_vendored_runtime_loads_courier(self):
        if not (PILOT / "after.json").is_file():
            self.skipTest("stash pilot assets missing")
        sys.modules.pop("rigby2d", None)
        from game.skeletal_pilot import SkeletalPilot

        config = json.loads((PILOT / "game-pilot.json").read_text(encoding="utf-8"))
        config.pop("runtime", None)  # 走 vendored 缺省路径
        temp = PILOT / "_test_config.json"
        temp.write_text(json.dumps(config), encoding="utf-8")
        try:
            pilot = SkeletalPilot(temp)
        finally:
            temp.unlink(missing_ok=True)

        import rigby2d

        self.assertTrue(str(Path(rigby2d.__file__).resolve()).startswith(
            str(REPO / "third_party")))
        self.assertGreater(len(pilot.skeleton.bones), 0)
        self.assertEqual(len(pilot.skins), 2)


if __name__ == "__main__":
    unittest.main()