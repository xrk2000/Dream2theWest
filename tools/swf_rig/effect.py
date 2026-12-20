"""Export a local effect from a SWF timeline or one placed child."""
import argparse
import hashlib
import json
from pathlib import Path

import pygame

from .hero_export import render_art
from .movie import Movie
from .scene import resolve


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("movie", type=Path)
    parser.add_argument("job", type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--symbol", type=int, required=True)
    parser.add_argument("--frames", type=int, nargs=2, required=True)
    parser.add_argument("--child", type=int)
    parser.add_argument("--depth", type=int)
    args = parser.parse_args()
    first, last = args.frames
    if (args.child is None) != (args.depth is None):
        parser.error("--child and --depth must be supplied together")
    raw = args.movie.read_bytes()
    if hashlib.sha256(raw).hexdigest() != args.sha256.lower():
        parser.error("SWF digest mismatch")
    movie = Movie(raw)
    if not 1 <= first <= last <= len(movie.timeline(args.symbol).frames):
        parser.error("invalid frame range")
    args.job = args.job.resolve()
    args.job.mkdir()
    inputs = args.job / "input"
    inputs.mkdir()
    (inputs / "source.json").write_text(json.dumps(vars(args), default=str, indent=2))
    pygame.init()
    pygame.display.set_mode((1, 1))
    art = {}
    for frame in range(first, last + 1):
        tree = resolve(movie, args.symbol, frame, {})
        if args.child is not None:
            tree = tuple(n for n in tree if n.item.symbol == args.child
                         and n.item.depth == args.depth)
            if len(tree) != 1:
                raise ValueError(f"Expected one placed child at frame {frame}")
        art[str(frame)] = ("effect", str(frame), tree, args.child or args.symbol)
    out = args.job / "build"
    out.mkdir()
    meta = render_art(movie, out, art)
    (out / "meta.json").write_text(json.dumps(meta))
    print(args.job, len(meta), "frames")


if __name__ == "__main__":
    main()
