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


def validate_monster(root):
    """P8.4 精简包怪物完整性：索引/元数据/实际加载集合三方核对。

    release.json 无 monster_index（旧格式包）时直接放行；有则 fail-closed：
    - monster.json 索引键集合必须与发布元数据一致；
    - 声明裁掉的 PNG 不得存在于包内（残留 = 裁图口径失效）；
    - 声明保留的 PNG 逐个哈希必须一致（撤回恢复与共享帧保护）。
    """
    payload = root / "skeletal"
    meta = payload / "release.json"
    release = json.loads(meta.read_bytes()) if meta.exists() else {}
    manifest = root / "assets/manifest.json"
    entries = json.loads(manifest.read_bytes())["clips"] if manifest.exists() else {}
    monsters = {k: v for k, v in entries.items() if k.startswith("monster/")}
    marked = {k for k, v in monsters.items() if v.get("renderer") == "skeletal"}
    record = release.get("monster_trim")
    if record is None:
        if ("monster_index" in release or "monster_trim" in release or marked
                or any(not c.get("frames") for c in monsters.values())):
            raise ValueError("Missing monster trim metadata")
        return None
    index = json.loads((payload / "monster.json").read_bytes())
    names = [entry["clip"] for entry in index["rigs"]]
    actual = set(names)
    if sorted(actual) != sorted(release["monster_index"]) or len(names) != len(actual):
        raise ValueError("Monster index mismatch")
    for rel in record["trim"]:
        if (root / "assets" / rel).exists():
            raise ValueError(f"Trimmed monster PNG still packaged: {rel}")
    for rel, expected in record["retained"].items():
        path = root / "assets" / rel
        if not path.is_file():
            raise ValueError(f"Retained monster PNG missing: {rel}")
        if sha(path) != expected:
            raise ValueError(f"Retained monster PNG changed: {rel}")
    if not (payload / "runtime").is_dir():
        raise ValueError("Bundled monster runtime missing")
    logical = record.get("logical", {})
    if marked != actual or set(logical) != actual:
        raise ValueError("Monster clip, logical and registry sets differ")
    png_frames = {}
    for action, clip in monsters.items():
        if action in actual:
            count = logical[action]
            if (type(count) is not int or count <= 0
                    or type(clip.get("logical_frames")) is not int
                    or clip["logical_frames"] != count or clip.get("frames") != []):
                raise ValueError(f"Broken trimmed monster clip: {action}")
        else:
            frames = clip.get("frames")
            if not isinstance(frames, list) or not frames or any(
                    f not in record["retained"] for f in frames):
                raise ValueError(f"PNG clip missing frames: {action}")
            png_frames[action] = frames
    if record.get("png_frames") != png_frames:
        raise ValueError("Monster PNG action or frame order mismatch")
    # 终验：完整构造注册表（P8.4 精简包无 PNG 回退，任何 rig 失败都是
    # 空帧）——配置语义、骨骼/图集/页图/DLL/运行库损坏在此全部暴露。
    from .skeletal_monster import SkeletalMonsterRegistry
    registry = SkeletalMonsterRegistry(payload / "monster.json")
    if registry.errors:
        raise ValueError(f"Monster rig construction failed: "
                         f"{registry.errors[:2]}")
    if set(registry.rigs) != actual:
        raise ValueError("Monster registry key set drifted from index")
    return payload / "monster.json"
