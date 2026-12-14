"""Evidence required before discarding any legacy frame."""
import json
from pathlib import Path
from reference import ACTIONS, ROOT, MASTER, sha, source_hashes

JOBS = ROOT.parent/"spine-animation-stash/jobs"
CANDIDATE = JOBS/"hero-runtime-p4-20261213-04/candidate/hero_candidates.json"
EXPORT = JOBS/"hero-runtime-p1-20261213-01/p1a/export/hero_actions.json"


def read(p):
    return json.loads(p.read_bytes())


def expected(actions):
    for name in actions:
        for c in range(1, 7):
            for w in range(1, 9):
                for f in range(1, ACTIONS[name.split("/")[1]][0]+1):
                    for side in (-1, 1):
                        yield (name,c,w,f,side,"battle")
                    if name == "wukong/wait" and f <= 62:
                        yield (name,c,w,f,-1,"preview")


def fingerprints(actions, export, candidate, ref):
    data, nomination = read(export), read(candidate)
    if (data["schema"] != 1 or data["master"]["sha256"] != sha(MASTER)
            or nomination["rejected"].get("_global")):
        raise ValueError("Invalid export or global rejection")
    paths = [export,candidate,MASTER,ref/"index.json",ROOT/"main.py",
             ROOT/"data/items.json",ROOT/"assets/manifest.json",ROOT/"data/paperdoll.json"]
    paths.extend((ROOT/"game").rglob("*.py"))
    paths.extend(Path(__file__).parent.glob("*.py"))
    for name in actions:
        if name not in nomination["accepted"] or name in nomination["rejected"]:
            raise ValueError(f"Not accepted: {name}")
        evidence = nomination["fingerprints"][name]
        row = data["actions"][name]
        if (evidence["export_sha256"] != sha(export) or not evidence["evidence"]
                or evidence["frames"] != row["frames"] or len(row["frames_data"]) != row["frames"]
                or row["frames"] != ACTIONS[name.split("/")[1]][0]):
            raise ValueError(f"Stale evidence for {name}")
        paths.extend(map(Path,evidence["evidence"]))
    for art in data["attachments"].values():
        if art.get("png"):
            p = export.parent/"attachments"/art["png"]
            if sha(p) != art["sha256"]:
                raise ValueError(f"Bad attachment {p}")
            paths.append(p)
    index = read(ref/"index.json")
    if index["source"] != source_hashes() or index["master"] != sha(MASTER):
        raise ValueError("Regenerate master references")
    return {str(p.resolve()):sha(p) for p in paths}


def validate_rows(rows, actions, reviewed=()):
    pending = set(expected(actions))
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


def require(report, actions, export=EXPORT):
    if not report:
        raise ValueError("Slim build requires --approval <audit.json>")
    doc = read(report)
    if doc["schema"] != 1:
        raise ValueError("Requested actions not approved")
    reviewed = set()
    accepted = set(doc["accepted"])
    review_path = report.with_name("visual-review.json")
    if not set(actions) <= accepted and review_path.is_file():
        review = read(review_path)
        if (review["audit_sha256"] != sha(report) or not review["reason"].strip()
                or sha(review_path.parent/review["contact"]) != review["contact_sha256"]):
            raise ValueError("Stale visual review")
        reviewed = {tuple(k) for k in review["keys"]}
        accepted.update(k[0] for k in reviewed)
    if not set(actions) <= accepted:
        raise ValueError("Requested actions not approved")
    current = fingerprints(actions,export,CANDIDATE,Path(doc["reference"]))
    if any(doc["inputs"].get(k) != v for k,v in current.items()):
        raise ValueError("Inputs changed since audit")
    results = report.with_name("rows.json")
    if sha(results) != doc["results_sha256"]:
        raise ValueError("Changed audit rows")
    rows = read(results)
    validate_rows(rows,actions,reviewed)
    if reviewed and reviewed != {tuple(r["key"]) for r in rows if r["errors"] == ["review_over32"]}:
        raise ValueError("Visual review keys do not match")
    return sha(review_path) if reviewed else sha(report)
