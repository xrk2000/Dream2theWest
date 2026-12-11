"""Experimental vectorized backend for the skeletal raster benchmark."""

import math

import numpy as np
import pygame

from .skeletal_raster import _edge, _top_left


def prepare_pages(pages):
    """Convert raw (RGBA Surface, is_pma) pages into numpy form.

    ``draw_batches`` only accepts this prepared form; passing raw surfaces
    raises a descriptive error instead of failing deep inside the draw loop.
    """
    return {
        index: (np.frombuffer(pygame.image.tobytes(surface, "RGBA"), dtype=np.uint8)
                .reshape(surface.get_height(), surface.get_width(), 4), pma)
        for index, (surface, pma) in pages.items()
    }


def _check_pages(pages):
    for index, page in pages.items():
        if not (isinstance(page, tuple) and len(page) == 2
                and isinstance(page[0], np.ndarray)):
            raise TypeError(
                f"page {index} must be prepared via prepare_pages(); got "
                f"{type(page).__name__} — raw Surface pages are not accepted")


def draw_batches(target, batches, pages):
    """Draw prepared pages. See ``skeletal_raster.draw_batches`` for semantics.

    ``pages`` must be the output of :func:`prepare_pages`, not raw Surfaces.
    Like the other backends, additive batches on a transparent target are
    rejected because the blend semantics are undefined there.
    """
    batches = tuple(batches)
    _check_pages(pages)
    transparent = bool(target.get_flags() & pygame.SRCALPHA)
    for batch in batches:
        if batch.blend not in ("normal", "additive"):
            raise ValueError(f"Unsupported skeletal blend: {batch.blend}")
        if transparent and batch.blend == "additive":
            raise ValueError("Additive skeletal batches require an opaque target")
        pages[batch.page]
    clip = target.get_clip()
    destination = pygame.surfarray.pixels3d(target).swapaxes(0, 1)
    try:
        for batch in batches:
            texture, pma = pages[batch.page]
            points = np.asarray(batch.points).reshape(-1, 2)
            attributes = np.asarray(batch.attributes).reshape(-1, 10)
            for i, j, k in np.asarray(batch.indices, dtype=np.intp).reshape(-1, 3):
                a, b, c = points[[i, j, k]]
                area = _edge(a, b, *c)
                if area == 0:
                    continue
                if area < 0:
                    b, c = c, b
                    j, k = k, j
                _draw_triangle(destination, clip, texture, pma, batch.blend,
                               (a, b, c), attributes[[i, j, k]], abs(area))
    finally:
        del destination


def _draw_triangle(destination, clip, texture, pma, blend, vertices, attributes, area):
    a, b, c = vertices
    xs, ys = zip(*vertices)
    left, right = max(clip.left, math.floor(min(xs))), min(clip.right, math.ceil(max(xs)))
    top, bottom = max(clip.top, math.floor(min(ys))), min(clip.bottom, math.ceil(max(ys)))
    if left >= right or top >= bottom:
        return
    x = np.arange(left, right)[None, :] + 0.5
    y = np.arange(top, bottom)[:, None] + 0.5
    edges = ((b, c), (c, a), (a, b))
    distances = [_edge(first, second, x, y) for first, second in edges]
    inside = np.logical_and.reduce([
        d >= 0 if _top_left(*edge) else d > 0 for d, edge in zip(distances, edges)
    ])
    if not inside.any():
        return
    weights = np.column_stack([d[inside] / area for d in distances])
    # Match the reference operation order at nearest-neighbor texel boundaries.
    values = (weights[:, :1] * attributes[0] + weights[:, 1:2] * attributes[1]
              + weights[:, 2:3] * attributes[2])
    height, width, _ = texture.shape
    u = (values[:, 0] * width).astype(np.intp).clip(0, width - 1)
    v = (values[:, 1] * height).astype(np.intp).clip(0, height - 1)
    texels = texture[v, u].astype(np.float64)
    alpha = texels[:, 3:4] * values[:, 5:6] / 255
    # Reference/C skip pixels whose blended alpha is <= 0; keep the three
    # backends identical instead of letting negative light attributes
    # (retain = 1 - alpha > 1) brighten the background.
    visible = alpha[:, 0] > 0
    if not visible.any():
        return
    pixel_ys, pixel_xs = np.nonzero(inside)  # row-major, aligned with inside rows
    divisor = np.maximum(texels[:, 3:4], 1) if pma else 255
    base = np.minimum(1, texels[:, :3] / divisor)
    lit = base * values[:, 2:5] + (1 - base) * values[:, 6:9] * values[:, 9:10]
    alpha = alpha[visible]
    lit = lit[visible]
    retain = 1 if blend == "additive" else 1 - alpha
    rectangle = destination[top:bottom, left:right]
    ys, xs = pixel_ys[visible], pixel_xs[visible]
    current = rectangle[ys, xs]
    rectangle[ys, xs] = np.rint(lit * alpha * 255 + current * retain).clip(0, 255)
