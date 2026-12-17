"""Only carry reviewed checkpoints whose complete evidence is unchanged."""
import json
import shutil
import sys
from pathlib import Path
from reference import sha


def read(path):
    return json.loads(path.read_bytes())


def verified_rows(folder):
    path = folder / "rows.json"
    if read(folder/"audit.json")["results_sha256"] != sha(path):
        raise ValueError("Unbound rows")
    rows = read(path)
    by_key = {tuple(r["key"]):r for r in rows}
    if len(by_key) != len(rows):
        raise ValueError("Duplicate checkpoint")
    return by_key


def verify(folder, seen=()):
    folder = folder.resolve()
    if folder in seen:
        raise ValueError("Review cycle")
    doc = read(folder/"visual-review.json")
    rows = verified_rows(folder)
    keys = {tuple(k) for k in doc["keys"]}
    if (doc["audit_sha256"] != sha(folder/"audit.json")
            or not doc["reason"].strip()
            or len(keys) != len(doc["keys"])
            or keys != {k for k,r in rows.items() if r["errors"] == ["review_over32"]}
            or sha(folder/doc["contact"]) != doc["contact_sha256"]):
        raise ValueError("Invalid review evidence")
    if doc.get("mode") == "inherit":
        old = Path(doc["parent"])
        if sha(old/"visual-review.json") != doc["parent_sha256"]:
            raise ValueError("Parent approval changed")
        previous, prior = verify(old, seen+(folder,))
        if previous["contact_sha256"] != doc["contact_sha256"]:
            raise ValueError("Inherited contact changed")
        check_inheritance(prior,rows)
    elif doc.get("mode") != "manual":
        # Only the independently checked P5.8 archive is a legacy trust root.
        if sha(folder/"visual-review.json") != "8da0a803069628eb6e4df2f38737d450d45632de7e4e3c1adbbf02b35547fbdb":
            raise ValueError("Explicit manual or inherited review required")
    return doc,rows


def check_inheritance(prior, current):
    for key,row in current.items():
        if row["errors"] == ["review_over32"] and (
                not row.get("source_sha256") or not row.get("draw_sha256")
                or prior.get(key) != row):
            raise ValueError(f"New or changed checkpoint needs manual review: {key}")


def inherit(old, new):
    doc, prior = verify(old)
    rows = verified_rows(new)
    check_inheritance(prior, rows)
    keys = [k for k,r in rows.items() if r["errors"] == ["review_over32"]]
    if not keys or (new/"visual-review.json").exists():
        raise ValueError("Nothing to inherit or review already exists")
    contact = new/"inherited.png"
    with contact.open("xb") as dst, (old/doc["contact"]).open("rb") as src:
        shutil.copyfileobj(src,dst)
    record = dict(mode="inherit",parent=str(old.resolve()),
                  parent_sha256=sha(old/"visual-review.json"),keys=keys,
                  audit_sha256=sha(new/"audit.json"),contact=contact.name,
                  contact_sha256=sha(contact),reason="Identical reviewed rows, including both image hashes")
    with (new/"visual-review.json").open("x",encoding="utf8") as fp:
        json.dump(record,fp)
    verify(new)
    print(len(keys),"unchanged reviewed keys")


if __name__ == "__main__":
    inherit(Path(sys.argv[1]),Path(sys.argv[2]))
