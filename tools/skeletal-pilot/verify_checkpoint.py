"""Compare real 1-3 final checkpoint spawns and AI, bypassing earlier waves."""
import gc
import json
import os
from pathlib import Path
import random
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
import pygame

repo = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(repo))
from game import save
from game.app import GameApp
from game.enemies import Monster

out = repo.parent / "spine-animation-stash/monster-pilot/layers"


def run(pilot):
    random.seed(24)
    app = GameApp(headless=True, audio=False, level_id="1-3",
                  skeletal_monster_path=out / "monster-pilot.json" if pilot else None)
    app.start_battle(saved_player=save.default_player(30))
    w = getattr(app.battle, "world", app.battle)
    w.stop_index = next(i for i, stop in enumerate(w.stops) if stop.idx == 4)
    w.camera.x = w.stops[w.stop_index].x - 940
    p = w.player
    p.x, p.y = w.camera.x + 680, 300
    keys = dict.fromkeys(range(512), False)
    events, trace, seen = [], [], set()
    execute = Monster._do_op

    def record(actor, op):
        if actor.type == 6 and actor.action == "hit2":
            events.append((tick, actor.frame, op["op"]))
        return execute(actor, op)

    with patch.object(Monster, "_do_op", record):
        for tick in range(1800):
            app.update(1 / 60, keys, [])
            app.draw()
            m = w.boss
            if m is not None and m.type == 6:
                trace.append((tick, m.action, m.frame, m.facing, m.x, m.y,
                              tuple(m.hit_rect), str(m.stick_rect()), p.x, p.y,
                              tuple(p.hit_rect), p.hp, len(w.projectiles)))
                if m.action == "hit2":
                    if m.frame in (42, 67) and m.frame not in seen:
                        pygame.image.save(app.screen, str(out / f"stage-{int(pilot)}-{m.frame}.png"))
                    seen.add(m.frame)
                elif seen:
                    break
            if p.dead:
                break
    print(pilot, tick, p.x, p.y, len(trace), len(seen), events)
    return trace, events, seen


with TemporaryDirectory() as tmp, patch.object(save, "SAVE_DIR", Path(tmp)), patch.object(
        save, "SETTINGS_PATH", Path(tmp) / "settings.json"):
    baseline = run(False)
    assert baseline[2] == set(range(1, 83))
    gc.collect()
    candidate = run(True)
    assert candidate == baseline
    trace, events, _ = candidate
    assert [f for _, f, op in events if op == "new_attack"] == [47, 51, 56, 62, 68]
    (out / "stage-replay.json").write_text(json.dumps(dict(events=events, trace=trace)), encoding="utf8")
    pygame.quit()
