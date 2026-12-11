"""Load an explicitly selected native raster library for preview benchmarks."""

import ctypes as ct

import pygame


class NativeRaster:
    def __init__(self, library_path, pages):
        self._library = ct.CDLL(str(library_path.resolve()))
        self._triangle = self._library.skeletal_triangle_v2
        self._triangle.argtypes = [
            ct.POINTER(ct.c_uint8), ct.c_int, ct.c_int, ct.POINTER(ct.c_int),
            ct.c_char_p, ct.c_int, ct.c_int, ct.c_int, ct.c_int,
            ct.POINTER(ct.c_double), ct.POINTER(ct.c_double),
        ]
        self._triangle.restype = None
        self._pages = {
            index: (pygame.image.tobytes(surface, "RGBA"), *surface.get_size(), pma)
            for index, (surface, pma) in pages.items()
        }

    def draw_triangle_into(self, buffer, pitch, channels, clip, texture, tex_width,
                           tex_height, pma, additive, points, attributes):
        """One ``skeletal_triangle_v2`` call over caller-owned plain buffers.

        ``buffer`` is a writable bytearray and ``texture`` read-only bytes;
        ``points`` holds 6 floats and ``attributes`` 30 floats. Tests use it
        to exercise the C entry point without the batch/blit chain.
        """
        self._triangle((ct.c_uint8 * len(buffer)).from_buffer(buffer), pitch,
                       channels, (ct.c_int * 4)(*clip), texture,
                       tex_width, tex_height, pma, additive,
                       (ct.c_double * 6)(*points), (ct.c_double * 30)(*attributes))

    def draw(self, target, batches, _pages=None):
        batches = tuple(batches)
        transparent = bool(target.get_flags() & pygame.SRCALPHA)
        for batch in batches:
            if batch.blend not in ("normal", "additive"):
                raise ValueError(f"Unsupported skeletal blend: {batch.blend}")
            if transparent and batch.blend == "additive":
                raise ValueError("Additive skeletal batches require an opaque target")
            self._pages[batch.page]
        if not batches:
            return
        rect = target.get_clip()
        if not rect.width or not rect.height:
            return
        clip = (ct.c_int * 4)(rect.left, rect.top, rect.right, rect.bottom)
        region = target.subsurface(rect)
        # Work on the clipped region so scene-sized buffers need no full copy.
        pixel_format = "RGBA" if transparent else "RGB"
        channels = len(pixel_format)
        pixels = bytearray(pygame.image.tobytes(region, pixel_format))
        buffer = (ct.c_uint8 * len(pixels)).from_buffer(pixels)
        points = (ct.c_double * 6)()
        attributes = (ct.c_double * 30)()
        for batch in batches:
            texture, width, height, pma = self._pages[batch.page]
            for start in range(0, len(batch.indices), 3):
                for corner, index in enumerate(batch.indices[start:start + 3]):
                    points[2 * corner] = batch.points[2 * index]
                    points[2 * corner + 1] = batch.points[2 * index + 1]
                    attributes[10 * corner:10 * corner + 10] = (
                        batch.attributes[10 * index:10 * index + 10]
                    )
                self._triangle(buffer, region.get_width() * channels, channels, clip, texture,
                               width, height, pma, batch.blend == "additive",
                               points, attributes)
        result = pygame.image.frombuffer(pixels, region.get_size(), pixel_format)
        if transparent:
            # Copy pixels, including alpha, without blending them a second time.
            result.set_alpha(None)
        target.blit(result, rect)
