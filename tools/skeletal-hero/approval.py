"""Evidence required before discarding any legacy frame.

P5.0.2/0.3: expected checkpoints and frame counts come from
reference_config.json; the candidate manifest is a parameter (the fixed P4
paths remain as defaults so archived P4 commands keep working).
"""
import hashlib
import json
from pathlib import Path
from reference import ROOT, MASTER, load_actions, sha, source_hashes, config_hashes

JOBS = ROOT.parent/"spine-animation-stash/jobs"
CANDIDATE = JOBS/"hero-runtime-p4-20261213-04/candidate/hero_candidates.json"
EXPORT = JOBS/"hero-runtime-p1-20261213-01/p1a/export/hero_actions.json"
CONFIG = Path(__file__).parent/"reference_config.json"


def read(p):
    return json.loads(p.read_bytes())


def expected(actions, config=CONFIG):
    """Full checkpoint key set: 48 appearances x frames x 2 sides battle,
    plus preview keys for actions whose config declares preview_frames."""
    all_actions, cfg = load_actions(config, actions)
    cloth = range(cfg["appearances"]["cloth"][0], cfg["appearances"]["cloth"][1]+1)
    weapon = range(cfg["appearances"]["weapon"][0], cfg["appearances"]["weapon"][1]+1)
    for name in actions:
        hero, act = name.split("/")
        count = all_actions[name][0]
        preview = cfg["heroes"][hero]["actions"].get(act, {}).get("preview_frames")
        for c in cloth:
            for w in weapon:
                for f in range(1, count+1):
                    for side in (-1, 1):
                        yield (name, c, w, f, side, "battle")
                    if preview and f <= preview:
                        yield (name, c, w, f, -1, "preview")


def body_instances(nodes, prefix=""):
    from reference import PARTS
    for node in nodes:
        symbol = node.item.symbol
        if symbol in PARTS or symbol == 177:
            continue
        path = prefix + str(node.item.depth)
        if node.frame is None:
            yield path, symbol
        else:
            yield from body_instances(node.children, path + "/")


def verify_body_paths(actions, data, cfg):
    """Compare ordered depth chains before rasterization, including empty leaves."""
    from reference import Movie, pose
    movie = Movie(MASTER.read_bytes())
    for name in actions:
        hero, label = name.split("/")
        outer = movie.timeline(movie.classes[cfg["heroes"][hero]["outer_class"]])
        body, = [o for o in outer.frames[outer.labels[label]-1] if o.name == "body"]
        frames = data["actions"][name]["frames_data"]
        # P5.7 hit7 stores baked canvases, without individual SWF leaves.
        if name == "wukong/hit7":
            digest = hashlib.sha256(json.dumps(frames, sort_keys=True).encode()).hexdigest()
            if digest != "6a8687f07dc7e35ecfc6c463886a7e4a371b9cfb3f29ad82017a83af03ebb99a":
                raise ValueError(f"{name} changed baked frames require review")
            continue
        if len(frames) != len(movie.timeline(body.symbol).frames):
            raise ValueError(f"{name} frame count mismatch")
        for f, frame in enumerate(frames, 1):
            expected = list(body_instances(pose(movie, body.symbol, f, f-1, 1, 1, [])))
            actual = [(e["path"], e["symbol"]) for e in frame["entries"] if e["role"] == "body"]
            if actual != expected or frame["frame"] != f:
                raise ValueError(f"{name} frame {f} body paths expected {expected} got {actual}")


def fingerprints(actions, export, candidate, ref, config=CONFIG):
    """candidate=None 时为 bootstrap 口径：只校验导出/母带/附件/参考新鲜度，
    不做候选提名检查（audit 先于候选存在；提名检查在构建期 require 强制）。
    指纹面 = 可信输入（代码/母带/输入表/导出/附件/参考）；派生产物（候选、
    rows、复核）不入指纹——其完整性由 require 的 results_sha256 / 复核绑定 /
    export_sha256 各自强制，且 audit 与 require 两处口径必须一致。"""
    all_actions, cfg = load_actions(config, actions)
    data = read(export)
    if data["schema"] != 1 or data["master"]["sha256"] != sha(MASTER):
        raise ValueError("Invalid export")
    verify_body_paths(actions, data, cfg)
    paths = [export, MASTER, ref/"index.json", ROOT/"main.py",
             ROOT/"data/items.json", ROOT/"assets/manifest.json", ROOT/"data/paperdoll.json"]
    paths.extend((ROOT/"game").rglob("*.py"))
    paths.extend(Path(__file__).parent.glob("*.py"))
    if candidate is not None:
        nomination = read(candidate)
        if nomination["rejected"].get("_global"):
            raise ValueError("Global rejection in candidate")
    for name in actions:
        if candidate is not None:
            nomination = read(candidate)
            if name not in nomination["accepted"] or name in nomination["rejected"]:
                raise ValueError(f"Not accepted: {name}")
            evidence = nomination["fingerprints"][name]
            if (evidence["export_sha256"] != sha(export) or not evidence["evidence"]):
                raise ValueError(f"Stale evidence for {name}")
        row = data["actions"][name]
        if (len(row["frames_data"]) != row["frames"]
                or row["frames"] != all_actions[name][0]):
            raise ValueError(f"Stale evidence for {name}")
    for art in data["attachments"].values():
        if art.get("png"):
            p = export.parent/"attachments"/art["png"]
            if sha(p) != art["sha256"]:
                raise ValueError(f"Bad attachment {p}")
            paths.append(p)
    index = read(ref/"index.json")
    if index["source"] != source_hashes() or index["master"] != sha(MASTER):
        raise ValueError("Regenerate master references")
    hashes = config_hashes(cfg, actions)
    if any(index.get("config_hashes", {}).get(k) != v for k,v in hashes.items()):
        raise ValueError("Stale reference configuration")
    result = {str(p.resolve()):sha(p) for p in paths}
    result.update({"config/"+k:v for k,v in hashes.items()})
    return result


def validate_rows(rows, actions, reviewed=(), config=CONFIG):
    pending = set(expected(actions, config))
    for row in rows:
        k = tuple(row["key"])
        if k[0] not in actions:
            continue
        accepted_review = k in reviewed and row["errors"] == ["review_over32"]
        if k not in pending or (row["errors"] and not accepted_review) or row["over32"] < 0:
            raise ValueError(f"Duplicate, failed or unexpected checkpoint {k}")
        pending.remove(k)
    if pending:
        raise ValueError(f"Missing {len(pending)} checkpoints, e.g. {next(iter(pending))}")


def require(report, actions, export=EXPORT, candidate=CANDIDATE):
    if not report:
        raise ValueError("Slim build requires --approval <audit.json>")
    # 接受目录（audit 输出目录，报告 §6 复跑命令的文档写法）或 audit.json
    # 文件路径；目录缺 audit.json 时给出明确报错而非裸 PermissionError。
    if report.is_dir():
        report = report / "audit.json"
        if not report.is_file():
            raise ValueError(f"no audit.json in approval dir {report.parent}")
    doc = read(report)
    if doc["schema"] != 1:
        raise ValueError(f"Unsupported approval schema {doc['schema']!r} (expected 1)")
    reviewed = set()
    accepted = set(doc["accepted"])
    review_path = report.with_name("visual-review.json")
    if not set(actions) <= accepted and review_path.is_file():
        from review_evidence import verify
        verify(report.parent)
        review = read(review_path)
        if (review["audit_sha256"] != sha(report) or not review["reason"].strip()
                or sha(review_path.parent/review["contact"]) != review["contact_sha256"]):
            raise ValueError("Stale visual review")
        reviewed = {tuple(k) for k in review["keys"]}
        accepted.update(k[0] for k in reviewed)
    if not set(actions) <= accepted:
        raise ValueError("Requested actions not approved")
    config = Path(doc.get("config", CONFIG))
    current = fingerprints(actions, export, candidate, Path(doc["reference"]), config)
    if any(doc["inputs"].get(k) != v for k, v in current.items()):
        raise ValueError("Inputs changed since audit")
    results = report.with_name("rows.json")
    if sha(results) != doc["results_sha256"]:
        raise ValueError("Changed audit rows")
    rows = read(results)
    validate_rows(rows, actions, reviewed, config)
    if reviewed and reviewed != {tuple(r["key"]) for r in rows if r["errors"] == ["review_over32"]}:
        raise ValueError("Visual review keys do not match")
    return sha(review_path) if reviewed else sha(report)
