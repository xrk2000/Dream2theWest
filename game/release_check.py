"""Check battle inventory changes using a throwaway save in a fresh process."""
import hashlib
import json
import tempfile
from pathlib import Path

import pygame

from . import save
from .items import roll_item

REPO_SAVES = Path(__file__).resolve().parents[1] / "saves"


def check_equipment(app, report: Path):
    """Run the backpack regression with all save I/O redirected to a temp dir.

    ``game.save`` binds SAVE_DIR/SAVE_PATH/SETTINGS_PATH via from-import, so
    patching ``constants.SAVE_DIR`` would not isolate anything; the redirect
    has to happen on the save module itself.
    """
    if save.SAVE_DIR != REPO_SAVES:
        raise RuntimeError("check_equipment expects the default save directory")
    with tempfile.TemporaryDirectory() as tmp:
        throwaway = Path(tmp)
        original = (save.SAVE_DIR, save.SAVE_PATH, save.SETTINGS_PATH)
        save.SAVE_DIR = throwaway
        save.SAVE_PATH = throwaway / "slot1.json"
        save.SETTINGS_PATH = throwaway / "settings.json"
        try:
            _check(app, report)
        finally:
            save.SAVE_DIR, save.SAVE_PATH, save.SETTINGS_PATH = original


def _check(app, report: Path):
    app.slot = 1
    app.save_data = app._new_save_for_hero("wukong", 1, 30)
    app.has_save = True
    items = ["ccxzf_warrior", "ccxzg_warrior", "yxxzf_warrior", "yxxzg_warrior"]
    app.save_data["inventory"] = [roll_item(name, uid=i) for i, name in enumerate(items, 1)]
    app.start_battle(level_id="1-3")
    player = app.battle.player
    rig = app.assets.skeletal_monster
    rows = []
    for name in items:
        app.to_inventory("battle")
        app.draw()
        bag = app.backpack
        idx = next(i for i, item in enumerate(bag._inv()) if item["id"] == name)
        slot = bag._inv()[idx]["slot"]
        bag._action_equip(idx)
        bag.close()
        app.draw()
        saved = json.loads(save.slot_path(1).read_text(encoding="utf8"))
        if saved["player"]["equipment"][slot]["id"] != name or player.equipment[slot]["id"] != name:
            raise RuntimeError(f"Failed to equip {name}")
        image = player._snapshot_body()
        digest = hashlib.sha256(pygame.image.tobytes(image, "RGBA")).hexdigest()
        rows.append([name, player.cloth_id, player.weapon_id, digest])
    if [row[1:3] for row in rows] != [[2, 1], [2, 2], [3, 2], [3, 3]]:
        raise RuntimeError(str(rows))
    if len({row[3] for row in rows}) != 4:
        raise RuntimeError("Equipment did not change rendered appearance")
    report.write_text(json.dumps({"rig": rig.clip_name if rig else None, "changes": rows},
                                 indent=2), encoding="utf8")