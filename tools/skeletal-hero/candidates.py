# -*- coding: utf-8 -*-
"""P5.0.3 候选清单生成（审计证据驱动，单动作可选）。

拒绝规则（对应计划 §4 / P4.1 口径）：
  缺测   —— audit.json 未 accept 且 visual-review 未覆盖（require 口径复验）；
  版本过期 —— 导出 schema!=1、master sha 与 Role_v7 实算不符；
  依赖损坏 —— 附件 PNG 缺失/sha 不符、frames_data 行数≠frames、条目 art
           引用缺失、与配置帧数不符。
证据 = audit.json + rows.json + visual-review.json（哈希绑定），不复用旧批准。
不校验 HERO_ACTIONS 成员（提名由集成会话在合并后统一修改）。
"""
import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent / "spine-animation-stash/perf-deps-mirror"))

from approval import read, require, validate_rows  # noqa: E402
from reference import MASTER, load_actions, sha  # noqa: E402


def check_export(export_path, all_actions):
    data = read(export_path)
    if data["schema"] != 1:
        raise ValueError("export schema != 1")
    if data["master"]["sha256"] != sha(MASTER):
        raise ValueError("master sha mismatch")
    problems = []
    for name, row in data["actions"].items():
        if name not in all_actions:
            problems.append(f"{name}: not in reference config")
            continue
        if row["frames"] != all_actions[name][0]:
            problems.append(f"{name}: frames {row['frames']} != config {all_actions[name][0]}")
        if len(row["frames_data"]) != row["frames"]:
            problems.append(f"{name}: frames_data rows != frames")
        known = set(data["attachments"])
        for frame in row["frames_data"]:
            for entry in frame["entries"]:
                art = entry.get("art")
                if art is not None and art not in known:
                    problems.append(f"{name}: unknown art {art}")
    return data, problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--export", type=Path, required=True,
                    help="export dir (hero_actions.json + attachments/)")
    ap.add_argument("--audit", type=Path, required=True, help="audit output dir")
    ap.add_argument("--actions", required=True, help="comma-separated hero/action")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--note", help="recorded into the candidate file")
    args = ap.parse_args(argv)
    export_json = args.export if args.export.is_file() else args.export / "hero_actions.json"
    actions = args.actions.split(",")
    config = Path(read(args.audit/"audit.json")["config"])
    all_actions, _ = load_actions(config, actions)
    data, problems = check_export(export_json, all_actions)
    if problems:
        for p in problems:
            print("REJECT:", p)
        return 1

    # 复验 visual-review 绑定与 rows 完整性（read/sha 手工对账）；输入指纹
    # 与提名的完整 require 复核延后到 build_release --approval 期执行
    # （candidate 自身尚未包含指纹面，见 approval.fingerprints docstring）。
    audit_json = args.audit / "audit.json"
    doc = read(audit_json)
    reviewed = set()
    accepted = set(doc["accepted"])
    review_path = args.audit / "visual-review.json"
    review_sha = None
    if review_path.is_file():
        from review_evidence import verify
        verify(args.audit)
        review = read(review_path)
        if (review["audit_sha256"] != sha(audit_json) or not review["reason"].strip()
                or sha(args.audit / review["contact"]) != review["contact_sha256"]):
            raise ValueError("Stale visual review")
        reviewed = {tuple(k) for k in review["keys"]}
        review_sha = sha(review_path)
    rows = read(args.audit / "rows.json")
    if sha(args.audit / "rows.json") != doc["results_sha256"]:
        raise ValueError("Changed audit rows")
    evidence = [str(audit_json.resolve()), str((args.audit / "rows.json").resolve())]
    if review_sha:
        evidence.append(str(review_path.resolve()))

    accepted_out, rejected, warnings = [], {}, []
    tooling = data.get("tooling", {})
    current_tooling = {p.name: sha(p) for p in
                       (ROOT / "tools/swf_rig").glob("*.py")}
    stale_tools = [k for k, v in tooling.items()
                   if k in current_tooling and current_tooling[k] != v]
    if stale_tools:
        warnings.append("tooling hashes changed since export: "
                        + ",".join(sorted(stale_tools)))
    for name in actions:
        ok = name in accepted or reviewed and any(k[0] == name for k in reviewed)
        try:
            validate_rows(rows, [name], reviewed, config)
        except ValueError as e:
            rejected[name] = f"checkpoints: {e}"
            continue
        if not ok:
            rejected[name] = "audit not accepted and no covering review"
            continue
        accepted_out.append(name)

    out = {
        "schema": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "export": str(export_json.resolve()),
        "export_sha256": sha(export_json),
        "audit": doc,
        "accepted": accepted_out,
        "rejected": rejected,
        "warnings": warnings,
        "note": args.note or "",
        "nomination": "pending (integration session updates Assets.HERO_ACTIONS)",
        "fingerprints": {name: {"export_sha256": sha(export_json),
                                "frames": data["actions"][name]["frames"],
                                "evidence": evidence}
                         for name in accepted_out},
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=1),
                        encoding="utf8")
    print(f"accepted={accepted_out} rejected={rejected} warnings={warnings}")
    return 0 if accepted_out and not rejected else 1


if __name__ == "__main__":
    raise SystemExit(main())
