"""Verify the cleanup contract inside a disposable workspace, never the live checkout."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest
from zipfile import ZipFile


REPO = Path(__file__).resolve().parents[1]
PWSH = shutil.which("pwsh")


@unittest.skipUnless(os.name == "nt" and PWSH, "Windows with PowerShell 7 required")
class CleanupTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.game = self.root / "game-repo"
        self.script = self.game / "tools/maintenance/clean.ps1"
        self.script.parent.mkdir(parents=True)
        shutil.copyfile(REPO / "tools/maintenance/clean.ps1", self.script)
        (self.game / "game").mkdir()
        (self.game / "game/app.py").touch()

    def clean(self, *args):
        result = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File",
                                 str(self.script), *args], cwd=self.root,
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_preview_and_allowlist(self):
        cache = self.game / "game/__pycache__"
        cache.mkdir()
        (cache / "app.pyc").touch()
        protected = ("saves/user.bak", "assets/hero.png", "dist/game.zip", ".venv/__pycache__/lib.pyc")
        for path in protected:
            (self.game / path).parent.mkdir(parents=True)
            (self.game / path).write_bytes(b"keep")
        self.clean()
        self.assertTrue(cache.exists())
        self.clean("-Apply")
        self.assertFalse(cache.exists())
        for path in protected:
            self.assertEqual((self.game / path).read_bytes(), b"keep")

    def test_remove_only_verified_archive_copies(self):
        probes = self.root / "spine-animation-stash/probes"
        for i in range(5):
            stage = probes / f"windows-probe-monster-20261212-00000{i}" / "pilot"
            tree = stage / "probe"
            tree.mkdir(parents=True)
            (tree / "asset.bin").write_bytes(b"data")
            (stage / "window1.json").write_bytes(b"{}")
            if i == 1:
                continue  # No archive.
            with ZipFile(stage / "probe.zip", "w") as archive:
                archive.writestr("probe/asset.bin", b"edit" if i == 2 else b"data")
                if i == 3:
                    archive.writestr("probe/another.bin", b"more")
            if i == 4:
                (tree / "extra.txt").touch()
        self.clean("-Archives")
        self.assertEqual(len(list(probes.glob("*/pilot/probe"))), 5)
        self.clean("-Archives", "-Apply")
        self.assertFalse((probes / "windows-probe-monster-20261212-000000/pilot/probe").exists())
        self.assertEqual(len(list(probes.glob("*/pilot/probe/asset.bin"))), 4)
        self.assertEqual(len(list(probes.glob("*/pilot/window1.json"))), 5)
        self.assertEqual(len(list(probes.glob("*/pilot/probe.zip"))), 4)
