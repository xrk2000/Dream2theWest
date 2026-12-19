"""Fail closed for packaged heroes without affecting legacy monster-only builds."""
import hashlib
import json


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate(root, nominated, extra=()):
    payload = root / "skeletal"
    path = payload / "hero/hero_actions.json"
    meta = payload / "release.json"
    clips = json.loads((root / "assets/manifest.json").read_bytes())["clips"]
    required = {k for k, v in clips.items() if k.startswith(("wukong/", "tangseng/"))
                and (v.get("renderer") == "skeletal" or not v.get("frames"))}
    index = path.with_name("heroes.json")
    if index.exists() or (meta.exists() and json.loads(meta.read_bytes()).get("dual")):
        release = json.loads(meta.read_bytes())
        expected = set(nominated) | set(extra)
        if (not release.get("dual") or path.exists() or required != expected
                or sorted(release["actions"]) != sorted(expected)
                or sha(index) != release["hero_export_sha256"]):
            raise ValueError("Invalid dual hero release")
        doc = json.loads(index.read_bytes())
        if doc["schema"] != 1 or set(doc["heroes"]) != {"wukong", "tangseng"}:
            raise ValueError("Invalid hero index")
        for hero, record in doc["heroes"].items():
            names = {n for n in expected if n.startswith(hero + "/")}
            if not names or sorted(record["actions"]) != sorted(names):
                raise ValueError(f"Incomplete hero: {hero}")
            validate_table(index.parent / hero / path.name, names, record["sha256"], clips)
        return index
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
    validate_table(path, required, release["hero_export_sha256"], clips)
    return path


def validate_table(path, required, checksum, clips):
    raw = path.read_bytes()
    data = json.loads(raw)
    if set(data["actions"]) != required:
        raise ValueError(f"Hero export mismatch: {sorted(required ^ set(data['actions']))}")
    if hashlib.sha256(raw).hexdigest() != checksum:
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
