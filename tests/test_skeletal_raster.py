"""Pixel tests for the skeletal raster backends.

The reference (pure Python), native C DLL and numpy backends must agree on
every shared case. The native DLL is auto-detected (environment override
first) and numpy is optional; both report explicit skip reasons instead of
skipping silently.
"""

import os
from pathlib import Path
import unittest
from types import SimpleNamespace

import pygame

from game.skeletal_raster import draw_batches

REPO = Path(__file__).resolve().parents[1]
STASH = REPO.parent / "spine-animation-stash"


def native_dll():
    env = os.environ.get("SKELETAL_NATIVE_TEST_DLL")
    if env:
        path = Path(env)
        return path if path.is_file() else None
    for candidate in (STASH / "skeletal_pixels_v2.dll",
                      STASH / "native-build" / "out" / "skeletal_pixels_v2.dll"):
        if candidate.is_file():
            return candidate
    return None


def opaque(size, rgb):
    surface = pygame.Surface(size)
    surface.fill(rgb)
    return surface


def texture_1x1(pma):
    surface = pygame.Surface((1, 1), pygame.SRCALPHA)
    surface.fill((128 if pma else 255, 0, 0, 128))
    return surface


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