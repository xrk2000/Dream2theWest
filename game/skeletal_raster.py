"""Reference rasterizer for Rigby2D batches on an opaque scene."""

import math

import pygame


def _edge(a, b, x, y):
    return (b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0])


def _top_left(a, b):
    return b[1] < a[1] or (a[1] == b[1] and b[0] > a[0])


def draw_batches(target: pygame.Surface, batches, pages):
    """Draw in batch order. Pages map page index to (RGBA Surface, is_pma).

    The destination must be opaque within its clip. UVs are page-relative,
    positions are screen pixels, and texture sampling is nearest-neighbor.
    Additive batches on a transparent target are rejected: the blend
    semantics there are undefined (all three backends enforce this).
    """
    batches = tuple(batches)
    transparent = bool(target.get_flags() & pygame.SRCALPHA)
    for batch in batches:
        if batch.blend not in ("normal", "additive"):
            raise ValueError(f"Unsupported skeletal blend: {batch.blend}")
        if transparent and batch.blend == "additive":
            raise ValueError("Additive skeletal batches require an opaque target")
        pages[batch.page]

    clip = target.get_clip()
    for batch in batches:
        texture, pma = pages[batch.page]
        for start in range(0, len(batch.indices), 3):
            indices = batch.indices[start:start + 3]
            vertices = [tuple(batch.points[2*i:2*i+2]) for i in indices]
            area = _edge(vertices[0], vertices[1], *vertices[2])
            if area == 0:
                continue
            if area < 0:
                vertices[1], vertices[2] = vertices[2], vertices[1]
                indices = (indices[0], indices[2], indices[1])
            attributes = [batch.attributes[10*i:10*i+10] for i in indices]
            _draw_triangle(target, clip, texture, pma, batch.blend, vertices,
                           attributes, abs(area))


def _draw_triangle(target, clip, texture, pma, blend, vertices, attributes, area):
    a, b, c = vertices
    edges = ((b, c), (c, a), (a, b))
    include_edge = [_top_left(first, second) for first, second in edges]
    xs, ys = zip(*vertices)
    left = max(clip.left, math.floor(min(xs)))
    right = min(clip.right, math.ceil(max(xs)))
    top = max(clip.top, math.floor(min(ys)))
    bottom = min(clip.bottom, math.ceil(max(ys)))
    width, height = texture.get_size()
    channels = tuple(zip(*attributes))
    for y in range(top, bottom):
        for x in range(left, right):
            distances = [_edge(first, second, x + 0.5, y + 0.5)
                         for first, second in edges]
            if any(d < 0 or (d == 0 and not include)
                   for d, include in zip(distances, include_edge)):
                continue
            weights = [d / area for d in distances]
            u, v, lr, lg, lb, la, dr, dg, db, dark = (
                weights[0] * first + weights[1] * second + weights[2] * third
                for first, second, third in channels
            )
            texel = texture.get_at((min(width - 1, max(0, int(u * width))),
                                    min(height - 1, max(0, int(v * height)))))
            alpha = texel.a * la / 255
            if alpha <= 0:
                continue
            divisor = texel.a if pma else 255
            dest = target.get_at((x, y))
            retain = 1 if blend == "additive" else 1 - alpha
            rgb = []
            for t, light, shade, background in zip(texel, (lr, lg, lb),
                                                   (dr, dg, db), dest):
                base = min(1, t / divisor)
                lit = base * light + (1 - base) * shade * dark
                rgb.append(min(255, max(0, round(lit * alpha * 255 + background * retain))))
            target.set_at((x, y), (*rgb, 255))
