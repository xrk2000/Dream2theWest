"""Approved SWF effect packages. Renderers own their transformed surface caches."""
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
from typing import NamedTuple

import pygame


class EffectSpec(NamedTuple):
    switch: str
    manifest: str


EFFECTS = {
    "round_mc": EffectSpec(
        "ZMXY_ROUND_MC",
        "b40ea58a9e3ea676bdd727127d13bb1ed321ad75e2b81018823455522ee93849",
    ),
    "hit4_falldown": EffectSpec(
        "ZMXY_HIT4_COLUMN",
        "263e6bb1737a9a067f9be36beae8e95fb93ca57ee0b776dd0a586b7534da1884",
    ),
    "bullet_role2_1": EffectSpec(
        "ZMXY_BULLET_ROLE2_1",
        "afe0358ef0b9005c155cc37c2022d9b5f6d2e36c79cfc928a157e762512f15f6",
    ),
    "bullet_role2_2": EffectSpec(
        "ZMXY_BULLET_ROLE2_2",
        "c12b5d1581a2a1872d537a7e81f48144d6f59e16226fa1a75c48e4f439a7ff66",
    ),
    "bullet_role2_3": EffectSpec(
        "ZMXY_BULLET_ROLE2_3",
        "be91e8720bacafc5ecb76f121a88ada66134877069667efebc194f9c239fff1f",
    ),
    "shadow_walk": EffectSpec(
        "ZMXY_SHADOW_WALK",
        "722c44a8c2481313948b8ef83a1748818dd72c61ec07dc7c088746460186fdc3",
    ),
    "shadow_hit3": EffectSpec(
        "ZMXY_SHADOW_HIT3",
        "53ab90b633fca7f44eb5a994ef7fe59b5540da47d95dde2a1e23104bcb33c384",
    ),
    "shadow_hit5": EffectSpec(
        "ZMXY_SHADOW_HIT5",
        "c4ff54fba2fba0dcd360d653fc4be710fd5b1144a0f1fed25055852f68e666bc",
    ),
    "cure": EffectSpec(
        "ZMXY_FX_CURE",
        "951dd93f0a0d28a561a0305c06d79db6690c58ac5ec5a50b808d7913bb39f28f",
    ),
}


def read_frames(folder, manifest):
    """Check the entire clip before exposing any frame. None is a blank frame."""
    root = Path(folder)
    raw = (root / "meta.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != manifest:
        raise ValueError("Effect manifest mismatch")
    frames = {}
    for key, item in json.loads(raw).items():
        frame = int(key)
        if item["png"] is None:
            frames[frame] = None
            continue
        data = (root / "attachments" / item["png"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError(f"Effect attachment mismatch at frame {frame}")
        image = pygame.image.load(BytesIO(data), item["png"])
        if list(image.get_size()) != item["size"]:
            raise ValueError(f"Effect dimensions mismatch at frame {frame}")
        if pygame.display.get_surface() is not None:
            image = image.convert_alpha()
        frames[frame] = image, item["pivot"]
    return frames


def load_frames(folder, manifest):
    """An invalid optional clip falls back as a unit to the legacy renderer."""
    try:
        return read_frames(folder, manifest)
    except (OSError, ValueError, pygame.error):
        return {}


def preload_tang_effects():
    """Decode enabled packages on scene entry, using the renderers' own caches."""
    from . import aoe_effect, bullet_effect, column_effect, cure_effect, shadow_effect

    for clip, spec in EFFECTS.items():
        folder = os.environ.get(spec.switch)
        if not folder:
            continue
        if clip == "hit4_falldown":
            column_effect._load(folder)
        elif clip == "bullet_role2_3":
            aoe_effect._load(folder)
        elif clip in bullet_effect._SPECS:
            bullet_effect._load(folder, spec.manifest)
        elif clip in shadow_effect._SPECS:
            shadow_effect._load(folder, spec.manifest)
        elif clip == "cure":
            cure_effect._load(folder, spec.manifest)
        # round_mc is owned by each Player, not a shared cache.


def configure_packaged_effects(root):
    """Frozen builds use bundled clips by default. Set a switch to 0 to withdraw."""
    folder = Path(root) / "skeletal" / "effects"
    if folder.is_dir():
        for clip, spec in EFFECTS.items():
            if os.environ.get(spec.switch) == "0":
                os.environ.pop(spec.switch)
            else:
                os.environ.setdefault(spec.switch, str(folder / clip))
