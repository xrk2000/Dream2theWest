"""Compare all 83 poses through Monster.draw on an identical background."""
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
from unittest.mock import patch

import numpy as np
import pygame

repo = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(repo))
from game import save

out = Path(os.environ.get("SKELETAL_STASH") or repo.parent / "spine-animation-stash") / "monster-pilot" / "experiments"
verify = Path(__file__).with_name("verify_monster.py")
if len(sys.argv) > 1:
    out = Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory() as tmp, patch.object(save, "SAVE_DIR", Path(tmp)), patch.object(
    save, "SETTINGS_PATH", Path(tmp) / "settings.json"
), patch.object(sys, "argv", [str(verify), str(out / "monster-pilot.json")]):
    env = runpy.run_path(str(verify))
    m, clip, rig = (env[k] for k in ("m", "clip", "rig"))
    m.x = clip.anchor_x
    m.y = clip.anchor_y + (clip.colipse_bottom or m.colipse_bottom)
    frames = [pygame.image.load(str(repo / "assets/sprites/monster/6/hit2" / f"frame_{i:03}.png"))
              for i in range(clip.frame_count)]
    assert len(frames) == 83
    samples = (32, 33, 42, 47, 56, 67, 76, 82)
    sheet = pygame.Surface((1020, 36 + 254 * len(samples)))
    sheet.fill((22, 28, 37))
    font = pygame.font.Font(None, 25)
    for x, title in ((12, "Frame"), (90, "PNG"), (558, "Rigby2D")):
        sheet.blit(font.render(title, True, "white"), (x, 9))
    results = []
    for m.frame in range(1, 84):
        pair = []
        for visual in (None, rig):
            m.assets.skeletal_monster = visual
            clip.frames = [] if visual else frames
            canvas = pygame.Surface((clip.width, clip.height))
            canvas.fill((56, 66, 80))
            m.draw(canvas, 0)
            pair.append(canvas)
        a, b = [pygame.surfarray.array3d(im).astype("int16") for im in pair]
        delta = np.abs(a - b).max(axis=2)
        results.append(dict(frame=m.frame, changed=int((delta > 0).sum()),
                            over32=int((delta > 32).sum())))
        if m.frame in samples:
            y = 36 + samples.index(m.frame) * 254
            sheet.blit(font.render(str(m.frame), True, "white"), (22, y + 110))
            for x, image in zip((80, 550), pair):
                sheet.blit(pygame.transform.smoothscale(image, (460, 239)), (x, y))
    pygame.image.save(sheet, str(out / "game-compare-6.png"))
    (out / "game-compare-6.json").write_text(json.dumps(results, indent=2), encoding="utf8")
    print("identical", sum(r["changed"] == 0 for r in results), "peak", max(results, key=lambda r: r["over32"]))
