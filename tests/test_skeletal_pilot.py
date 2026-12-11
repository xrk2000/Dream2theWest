"""Smoke test: vendored runtime default resolves and the pilot config loads.

Skips when the stash pilot assets are absent so the suite stays portable.
"""

import json
import os
import sys
import tempfile
from pathlib import Path
import unittest

REPO = Path(__file__).resolve().parents[1]
STASH = REPO.parent / "spine-animation-stash"
PILOT = STASH / "original-pilot"


class SkeletalPilotVendoredRuntimeTest(unittest.TestCase):
    def tearDown(self):
        # SkeletalPilot puts third_party/rigby2d on sys.path; drop the
        # imported modules so later tests never see this vendored copy.
        for name in [name for name in sys.modules
                     if name == "rigby2d" or name.startswith("rigby2d.")]:
            del sys.modules[name]

    def test_vendored_runtime_loads_courier(self):
        if not (PILOT / "after.json").is_file():
            self.skipTest("stash pilot assets missing")
        sys.modules.pop("rigby2d", None)
        from game.skeletal_pilot import SkeletalPilot

        config = json.loads((PILOT / "game-pilot.json").read_text(encoding="utf-8"))
        config.pop("runtime", None)  # 走 vendored 缺省路径
        # 配置必须与素材同目录（路径相对配置解析），但用唯一临时文件名，
        # 避免与并行运行或其他工具冲突。
        fd, temp_name = tempfile.mkstemp(dir=PILOT, suffix=".json")
        temp = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(config, handle)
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