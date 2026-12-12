"""Windowed courier integration check. No player saves or settings are used."""
import json
import math
from pathlib import Path
import sys
import tempfile
from time import perf_counter_ns
from unittest.mock import patch

import pygame

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from game import save
from game.app import GameApp

OUT = ROOT.parent / "spine-animation-stash/original-pilot"


def main():
    app = GameApp(headless=False, audio=False, show_loading=False,
                  skeletal_pilot_path=OUT / "game-pilot.json")
    assert pygame.display.get_driver() != "dummy"
    app.start_battle(saved_player=save.default_player())
    p = app.battle.player
    p.anim.play(p._clip("jump2"), loop=False, restart=True)
    screen = app.screen
    timings = []
    for i in range(260):
        pygame.event.pump()
        p.anim.time = (i % 10 + 0.5) / 24
        p.facing = 1 if i // 10 % 2 else -1
        p.weapon_id = i // 20 % 2
        start = perf_counter_ns()
        app.draw()
        submit = perf_counter_ns()
        pygame.display.flip()
        end = perf_counter_ns()
        if i >= 20:
            timings.append(((end-submit)/1e6, (end-start)/1e6))
    screen.fill((27, 33, 45))
    font = pygame.font.Font(None, 25)
    for col, label in enumerate(("Behind", "In front", "Flash", "Trail 0.5s")):
        screen.blit(font.render(label, True, "white"), (100+col*210, 28))
    for row in range(4):
        p.weapon_id, side = divmod(row, 2)
        p.facing = 1 if side else -1
        y = 165 + row * 129
        marker = (80,230,161) if p.weapon_id else (255,177,53)
        for col in range(4):
            x = 140 + 210 * col
            p.anim.time = ((3 if col == 0 else 9) + 0.5) / 24
            pygame.draw.line(screen, (99,109,125), (x-60,y), (x+60,y))
            pygame.draw.line(screen, (99,109,125), (x,y-4), (x,y+4))
            if col < 3:
                p._draw_actor(screen, x, y, 255, (0,0,55) if col == 2 else None)
                order = app.assets.skeletal_pilot.pose.draw_order
                assert list(order) == ([0,1] if not col else [1,0])
                pivot = (x + (7 if side else -8), y-53)
                color = tuple(screen.get_at(pivot)[:3])
                if col == 0:
                    assert color != marker
                elif col == 1:
                    assert color == marker, (row, color)
                else:
                    assert color == (*marker[:2], marker[2]+55)
            else:
                p.x, p.y = x, y-p.draw_offset
                p._spawn_gxp_afterimage(False)
                p._update_afterimages(0.5)
                assert p.gxp_afterimages[0].alpha == 63
                p._draw_gxp_afterimages(screen, 0)
                p._update_afterimages(0.5)
                assert not p.gxp_afterimages
    pygame.display.flip()
    pygame.image.save(screen, str(OUT / "window-check.png"))
    data = {"driver": pygame.display.get_driver(), "frames": len(timings)}
    for key, values in zip(("flip_p95_ms", "draw_flip_p95_ms"), zip(*timings)):
        data[key] = sorted(values)[math.ceil(len(values)*0.95)-1]
    print(data)
    (OUT / "window-check.json").write_text(json.dumps(data, indent=2), encoding="utf8")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, patch.object(save, "SAVE_DIR", Path(tmp)), patch.object(
            save, "SETTINGS_PATH", Path(tmp) / "settings.json"):
        try:
            main()
        finally:
            pygame.quit()
