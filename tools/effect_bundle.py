"""Stage only validated Tang effect manifests and the referenced textures."""
import json
import shutil
from pathlib import Path

from game.effect_registry import EFFECTS, read_frames


def stage_effects(jobs: Path, destination: Path):
    sources = {
        "round_mc": "p91-round-01",
        "hit4_falldown": "p93-column-01",
        "bullet_role2_1": "p9-fx-a1-20261220-01",
        "bullet_role2_2": "p9-fx-a2-20261220-01",
        "bullet_role2_3": "p9-fx-a3-20261220-01",
        "shadow_walk": "p9-fx-c1-20261220-01",
        "shadow_hit3": "p9-fx-c2-20261220-01",
        "shadow_hit5": "p9-fx-c3-20261220-01",
        "cure": "p9-fx-cure-20261220-01",
    }
    if sources.keys() != EFFECTS.keys():
        raise ValueError("Release effect list differs from runtime registry")
    destination.mkdir()
    inventory = {}
    for clip, job in sources.items():
        source = jobs / job / "build"
        spec = EFFECTS[clip]
        read_frames(source, spec.manifest)
        target = destination / clip
        (target / "attachments").mkdir(parents=True)
        shutil.copyfile(source / "meta.json", target / "meta.json")
        for item in json.loads((target / "meta.json").read_bytes()).values():
            if item["png"]:
                page = Path("attachments") / item["png"]
                shutil.copyfile(source / page, target / page)
        frames = read_frames(target, spec.manifest)
        inventory[clip] = dict(source=job, frames=len(frames),
                               sha256=spec.manifest, switch=spec.switch)
    return inventory

