"""Pixel tests for the skeletal raster backends.

The reference (pure Python), native C DLL and numpy backends must agree on
every shared case. The native DLL is auto-detected (environment override
first) and numpy is optional; both report explicit skip reasons instead of
skipping silently.

Native DLL resolution order:

1. ``SKELETAL_NATIVE_TEST_DLL`` environment override.
2. Prebuilt DLLs in ``spine-animation-stash`` (sibling of the repo).
3. ``.skeletal-test-cache/`` inside the repo (gitignored).
4. Auto-build with zig (stash ``native-tools/ziglang/zig.exe`` or ``zig`` on
   PATH) compiled from ``game/skeletal_pixels.c`` into the cache directory.

Only when none of these succeed does the cross-backend comparison skip.
"""

import os
from pathlib import Path
import shutil
import subprocess
import unittest
from types import SimpleNamespace

import pygame

from game.skeletal_raster import draw_batches

REPO = Path(__file__).resolve().parents[1]
STASH = REPO.parent / "spine-animation-stash"
CACHE = REPO / ".skeletal-test-cache"


def _zig():
    for candidate in (STASH / "native-tools" / "ziglang" / "zig.exe", "zig"):
        text = str(candidate)
        if Path(text).is_file() or shutil.which(text):
            return text
    return None


def _build_native_dll():
    """Compile game/skeletal_pixels.c with zig into the repo-local cache."""
    zig = _zig()
    if zig is None:
        return None
    CACHE.mkdir(exist_ok=True)
    dll = CACHE / "skeletal_pixels_v2.dll"
    command = [zig, "cc", "-O3", "-ffp-contract=off", "-shared",
               str(REPO / "game" / "skeletal_pixels.c"), "-o", str(dll)]
    # Keep zig's global cache inside the workspace: the user profile may be
    # read-only (same reason tools/skeletal-pilot/build_native.ps1 does this).
    env = {**os.environ,
           "ZIG_GLOBAL_CACHE_DIR": str(CACHE / "zig-cache"),
           "TEMP": str(CACHE), "TMP": str(CACHE)}
    try:
        result = subprocess.run(command, capture_output=True, timeout=120, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return dll if result.returncode == 0 and dll.is_file() else None


def native_dll():
    env = os.environ.get("SKELETAL_NATIVE_TEST_DLL")
    if env:
        path = Path(env)
        return path if path.is_file() else None
    for candidate in (STASH / "skeletal_pixels_v2.dll",
                      STASH / "native-build" / "out" / "skeletal_pixels_v2.dll",
                      CACHE / "skeletal_pixels_v2.dll"):
        if candidate.is_file():
            return candidate
    return _build_native_dll()


def opaque(size, rgb):
    surface = pygame.Surface(size)
    surface.fill(rgb)
    return surface


def texture_1x1(pma):
    surface = pygame.Surface((1, 1), pygame.SRCALPHA)
    surface.fill((128 if pma else 255, 0, 0, 128))
    return surface


def texture_2x2():
    """Distinct texels so UV interpolation actually changes the sample."""
    surface = pygame.Surface((2, 2), pygame.SRCALPHA)
    for index, color in enumerate(((255, 0, 0, 255), (0, 255, 0, 255),
                                   (0, 0, 255, 255), (255, 255, 0, 255))):
        surface.set_at((index % 2, index // 2), color)
    return surface


def interpolated_attributes():
    """Per-vertex varying UV/light/shade/alpha to exercise interpolation."""
    rows = ((0.1, 0.1, 1.0, 0.5, 0.25, 1.0, 0.5, 0.25, 1.0, 1.0),
            (0.9, 0.1, 0.25, 0.75, 1.0, 0.8, 1.0, 0.5, 0.25, 0.6),
            (0.9, 0.9, 0.5, 0.5, 0.5, 1.0, 0.2, 0.8, 0.4, 0.9),
            (0.1, 0.9, 1.0, 1.0, 0.5, 0.6, 0.5, 0.2, 0.9, 1.0))
    return [value for row in rows for value in row]


def quad(points=(0, 0, 2, 0, 2, 2, 0, 2), attributes=None, blend="normal"):
    return SimpleNamespace(page=0, blend=blend, points=list(points),
                           indices=[0, 1, 2, 0, 2, 3],
                           attributes=list(attributes) if attributes is not None
                           else [0.5, 0.5, 1, 1, 1, 1, 0, 0, 0, 0] * 4)


def cases():
    for pma in (False, True):
        for background in (0, 64):
            for mode, expected in (
                ("normal", (128 + round(background * 127 / 255),
                            round(background * 127 / 255))),
                ("additive", (128 + background, background)),
            ):
                for points in ([0, 0, 2, 0, 2, 2, 0, 2], [2, 0, 0, 0, 0, 2, 2, 2]):
                    yield pma, background, mode, points, expected


class SkeletalRasterTest(unittest.TestCase):
    def test_deferred_additive_snapshot(self):
        from game.skeletal_snapshot import BlendSnapshot
        from game.skeletal_raster_native import NativeRaster
        dll = native_dll()
        if not dll:
            self.skipTest("Missing native raster")
        for pma in (True, False):
            raster = NativeRaster(dll, {0: (texture_1x1(pma), pma)})
            for modes in (("additive",), ("normal", "additive"), ("additive", "normal")):
                batches = [quad(blend=m) for m in modes]
                snap = BlendSnapshot(raster, batches, (3, 3))
                batches[0].points[:] = [0] * 8
                self.assertGreater(snap.coverage().get_at((0, 0)).a, 0)
                for bg in ((0, 0, 0), (64, 90, 120), (245, 245, 245)):
                    expected = pygame.Surface((3, 3))
                    expected.fill(bg)
                    raster.draw(expected, [quad(blend=m) for m in modes])
                    scene = pygame.Surface((5, 5))
                    scene.fill(bg)
                    scene.set_clip((2, 1, 3, 3))
                    snap.draw(scene, (1, 1))
                    self.assertEqual(scene.get_at((2, 1)), expected.get_at((1, 0)))
                    self.assertEqual(scene.get_at((1, 1))[:3], bg)
                    scene.fill(bg)
                    snap.draw(scene, (1, 1), 128)
                    for c in range(3):
                        self.assertAlmostEqual(scene.get_at((2, 1))[c],
                                               (bg[c] + expected.get_at((1, 0))[c])/2, delta=1)
                with self.assertRaises(ValueError):
                    snap.draw(pygame.Surface((3, 3), pygame.SRCALPHA), (0, 0))

    def test_reference_rasterizer_properties(self):
        for pma, background, mode, points, expected in cases():
            with self.subTest(pma=pma, background=background, mode=mode, points=points):
                target = opaque((3, 3), (background,) * 3)
                draw_batches(target, [quad(points, blend=mode)],
                             {0: (texture_1x1(pma), pma)})
                red, other = expected
                for x in range(2):
                    for y in range(2):
                        self.assertEqual(target.get_at((x, y)), (red, other, other, 255))
                self.assertEqual(target.get_at((2, 2)), (background, background, background, 255))

    def test_reference_skips_degenerate_triangles(self):
        target = opaque((3, 3), (7, 7, 7))
        draw_batches(target, [quad(points=[1, 1, 1, 1, 1, 1, 1, 1])],
                     {0: (texture_1x1(False), False)})
        for x in range(3):
            for y in range(3):
                self.assertEqual(target.get_at((x, y)), (7, 7, 7, 255))

    def test_native_matches_reference(self):
        dll = native_dll()
        if dll is None:
            self.skipTest("skeletal_pixels_v2.dll not found; set SKELETAL_NATIVE_TEST_DLL")
        from game.skeletal_raster_native import NativeRaster
        for pma, background, mode, points, _expected in cases():
            with self.subTest(pma=pma, background=background, mode=mode, points=points):
                pages = {0: (texture_1x1(pma), pma)}
                batch = quad(points, blend=mode)
                reference = opaque((3, 3), (background,) * 3)
                draw_batches(reference, [batch], pages)
                native = opaque((3, 3), (background,) * 3)
                NativeRaster(dll, pages).draw(native, [batch])
                self.assertEqual(pygame.image.tobytes(reference, "RGB"),
                                 pygame.image.tobytes(native, "RGB"))
        with self.subTest(case="clip-offset"):
            pages = {0: (texture_1x1(False), False)}
            batch = quad()
            reference = opaque((3, 3), (64,) * 3)
            reference.set_clip((1, 0, 2, 2))
            draw_batches(reference, [batch], pages)
            native = opaque((3, 3), (64,) * 3)
            native.set_clip((1, 0, 2, 2))
            NativeRaster(dll, pages).draw(native, [batch])
            self.assertEqual(pygame.image.tobytes(reference, "RGB"),
                             pygame.image.tobytes(native, "RGB"))

    def test_numpy_matches_reference(self):
        try:
            from game import skeletal_raster_numpy
        except ModuleNotFoundError as error:
            if error.name != "numpy":
                raise
            self.skipTest("numpy not installed; backend is benchmark-only")
        for pma, background, mode, points, _expected in cases():
            with self.subTest(pma=pma, background=background, mode=mode, points=points):
                pages = {0: (texture_1x1(pma), pma)}
                batch = quad(points, blend=mode)
                reference = opaque((3, 3), (background,) * 3)
                draw_batches(reference, [batch], pages)
                fast = opaque((3, 3), (background,) * 3)
                skeletal_raster_numpy.draw_batches(
                    fast, [batch], skeletal_raster_numpy.prepare_pages(pages))
                self.assertEqual(pygame.image.tobytes(reference, "RGB"),
                                 pygame.image.tobytes(fast, "RGB"))
        with self.subTest(case="clip-offset"):
            pages = {0: (texture_1x1(False), False)}
            batch = quad()
            reference = opaque((3, 3), (64,) * 3)
            reference.set_clip((1, 0, 2, 2))
            draw_batches(reference, [batch], pages)
            fast = opaque((3, 3), (64,) * 3)
            fast.set_clip((1, 0, 2, 2))
            skeletal_raster_numpy.draw_batches(
                fast, [batch], skeletal_raster_numpy.prepare_pages(pages))
            self.assertEqual(pygame.image.tobytes(reference, "RGB"),
                             pygame.image.tobytes(fast, "RGB"))

    def test_interpolation_and_subpixel_match_reference(self):
        """Attribute/UV interpolation and sub-pixel edges must agree."""
        try:
            from game import skeletal_raster_numpy
        except ModuleNotFoundError as error:
            if error.name != "numpy":
                raise
            self.skipTest("numpy not installed; backend is benchmark-only")
        dll = native_dll()
        if dll is not None:
            from game.skeletal_raster_native import NativeRaster
        pages = {0: (texture_2x2(), False)}
        batch = SimpleNamespace(
            page=0, blend="normal",
            points=[0.3, 0.3, 2.7, 0.3, 2.7, 2.7, 0.3, 2.7],
            indices=[0, 1, 2, 0, 2, 3],
            attributes=interpolated_attributes())
        reference = opaque((4, 4), (64, 64, 64))
        draw_batches(reference, [batch], pages)
        fast = opaque((4, 4), (64, 64, 64))
        skeletal_raster_numpy.draw_batches(
            fast, [batch], skeletal_raster_numpy.prepare_pages(pages))
        self.assertEqual(pygame.image.tobytes(reference, "RGB"),
                         pygame.image.tobytes(fast, "RGB"))
        if dll is not None:
            with self.subTest(case="native"):
                native = opaque((4, 4), (64, 64, 64))
                NativeRaster(dll, pages).draw(native, [batch])
                self.assertEqual(pygame.image.tobytes(reference, "RGB"),
                                 pygame.image.tobytes(native, "RGB"))

    def test_overlapping_batches_match_reference(self):
        """Two overlapping batches drawn in order must match byte for byte."""
        try:
            from game import skeletal_raster_numpy
        except ModuleNotFoundError as error:
            if error.name != "numpy":
                raise
            self.skipTest("numpy not installed; backend is benchmark-only")
        dll = native_dll()
        if dll is not None:
            from game.skeletal_raster_native import NativeRaster
        pages = {0: (texture_1x1(False), False)}
        batches = [
            quad(points=[0, 0, 2, 0, 2, 2, 0, 2]),
            quad(points=[1, 1, 3, 1, 3, 3, 1, 3],
                 attributes=[0.5, 0.5, 0.2, 0.6, 1.0, 1.0,
                             0.4, 0.1, 0.9, 1.0] * 4),
        ]
        reference = opaque((4, 4), (10, 20, 30))
        draw_batches(reference, batches, pages)
        fast = opaque((4, 4), (10, 20, 30))
        skeletal_raster_numpy.draw_batches(
            fast, batches, skeletal_raster_numpy.prepare_pages(pages))
        self.assertEqual(pygame.image.tobytes(reference, "RGB"),
                         pygame.image.tobytes(fast, "RGB"))
        if dll is not None:
            with self.subTest(case="native"):
                native = opaque((4, 4), (10, 20, 30))
                NativeRaster(dll, pages).draw(native, batches)
                self.assertEqual(pygame.image.tobytes(reference, "RGB"),
                                 pygame.image.tobytes(native, "RGB"))

    def test_native_straight_alpha_on_transparent_target(self):
        dll = native_dll()
        if dll is None:
            self.skipTest("skeletal_pixels_v2.dll not found; set SKELETAL_NATIVE_TEST_DLL")
        from game.skeletal_raster_native import NativeRaster
        texture = pygame.Surface((1, 1), pygame.SRCALPHA)
        texture.fill((0, 255, 0, 128))  # straight alpha, half covered
        target = pygame.Surface((3, 3), pygame.SRCALPHA)  # starts fully transparent
        NativeRaster(dll, {0: (texture, False)}).draw(target, [quad()])
        for x in range(2):
            for y in range(2):
                self.assertEqual(target.get_at((x, y)), (0, 255, 0, 128))
        self.assertEqual(target.get_at((2, 2)), (0, 0, 0, 0))

    def test_semitransparent_destination_source_over(self):
        dll = native_dll()
        if dll is None:
            self.skipTest("skeletal_pixels_v2.dll not found; set SKELETAL_NATIVE_TEST_DLL")
        from game.skeletal_raster_native import NativeRaster
        raster = NativeRaster(dll, {})
        dst = bytearray(bytes((200, 0, 0, 128)))  # one translucent pixel
        texture = bytes((0, 255, 0, 128))
        attributes = [0.5, 0.5, 0, 1, 0, 1, 0, 0, 0, 0] * 3  # light=(0,1,0)
        raster.draw_triangle_into(dst, 4, 4, (0, 0, 1, 1), texture, 1, 1,
                                  False, False, [0, 0, 2, 0, 0, 2], attributes)
        alpha = 128 / 255
        background_alpha = 128 / 255
        retain = (1 - alpha) * background_alpha
        output_alpha = alpha + (1 - alpha) * background_alpha
        light = (0.0, 1.0, 0.0)
        background = (200, 0, 0)
        expected = tuple(round((light[i] * alpha * 255 + background[i] * retain)
                               / output_alpha) for i in range(3))
        expected += (round(output_alpha * 255),)
        self.assertEqual(tuple(dst), expected)

    def test_two_color_tint_matches_reference(self):
        dll = native_dll()
        if dll is None:
            self.skipTest("skeletal_pixels_v2.dll not found; set SKELETAL_NATIVE_TEST_DLL")
        from game.skeletal_raster_native import NativeRaster
        texture = pygame.Surface((1, 1), pygame.SRCALPHA)
        texture.fill((200, 100, 50, 255))
        attributes = [0.5, 0.5, 1, 0.5, 0.25, 1, 0.5, 0.25, 1, 1] * 4
        pages = {0: (texture, False)}
        reference = opaque((3, 3), (0, 0, 0))
        draw_batches(reference, [quad(attributes=attributes)], pages)
        native = opaque((3, 3), (0, 0, 0))
        NativeRaster(dll, pages).draw(native, [quad(attributes=attributes)])
        base = (200 / 255, 100 / 255, 50 / 255)
        light = (1.0, 0.5, 0.25)
        dark = (0.5, 0.25, 1.0)
        expected = tuple(round((min(1, base[i]) * light[i]
                                + (1 - min(1, base[i])) * dark[i]) * 255)
                         for i in range(3))
        self.assertEqual(pygame.image.tobytes(reference, "RGB"),
                         pygame.image.tobytes(native, "RGB"))
        for x in range(2):
            for y in range(2):
                self.assertEqual(tuple(reference.get_at((x, y))[:3]), expected)
        self.assertEqual(tuple(reference.get_at((2, 2))[:3]), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
