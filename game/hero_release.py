"""Fail closed for packaged heroes without affecting legacy monster-only builds."""
import hashlib
import json


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate(root, nominated):
    payload = root / "skeletal"
    path = payload / "hero/hero_actions.json"
    meta = payload / "release.json"
    clips = json.loads((root / "assets/manifest.json").read_bytes())["clips"]
    required = {k for k, v in clips.items() if k.startswith(("wukong/", "tangseng/"))
                and (v.get("renderer") == "skeletal" or not v.get("frames"))}
    if not meta.exists() and not required and not path.exists():
        return None
    release = json.loads(meta.read_bytes())
    if not required and not path.exists() and not release.get("hero_export_sha256"):
        if release.get("variant") in ("slim", "slim-nojump2"):
            raise ValueError("Missing slim hero assets")
        return None
    declared = release["actions"]
    if (not required or sorted(required) != sorted(declared)
            or not required.issubset(nominated)):
        raise ValueError(f"Hero manifest mismatch: {sorted(required)} vs {declared}")
    raw = path.read_bytes()
    data = json.loads(raw)
    if set(data["actions"]) != required:
        raise ValueError(f"Hero export mismatch: {sorted(required ^ set(data['actions']))}")
    if hashlib.sha256(raw).hexdigest() != release["hero_export_sha256"]:
        raise ValueError("hero_actions.json checksum mismatch")
    for name, action in data["actions"].items():
        clip = clips[name]
        if (clip.get("renderer") != "skeletal" or clip["frames"] != []
                or clip["logical_frames"] != action["frames"]
                or len(action["frames_data"]) != action["frames"]):
            raise ValueError(f"Broken trimmed clip: {name}")
    for key, art in data["attachments"].items():
        if art.get("png") and sha(path.parent / "attachments" / art["png"]) != art["sha256"]:
            raise ValueError(f"Bad hero attachment: {key}")
    return path
