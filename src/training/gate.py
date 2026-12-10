"""Promotion gate: may any of these trained models replace the rule?

Reads each candidate run's metrics.json, checks it against configs/promotion.yaml, and writes
decision.json with every check for every candidate (value, limit, pass/fail). If at least one
passes, the best one (highest held-out recall) is copied into the registry folder and recorded in
CANDIDATE.json, which is what the visual service's shadow mode loads. If none passes, nothing is
registered: refusing to promote is a normal, logged outcome.

  uv run python gate.py --runs outputs/raw outputs/raw_bs_bal outputs/raw_bs_balt \
      --rules configs/promotion.yaml --out outputs/gate --registry outputs/registry

Works on local folders and on /gcs/... paths (how Vertex AI Pipelines mounts Cloud Storage).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path

import yaml

# What serving loads and release.py hashes. Not errors.csv: its rows are single frames (person, clip,
# time, features), and candidate folders are kept for good.
MODEL_FILES = ("model.joblib", "metrics.json", "run_info.json")


def check(name: str, value, limit, ok: bool | None, note: str = "") -> dict:
    return {"check": name, "value": value, "limit": limit, "passed": bool(ok) if ok is not None else False,
            **({"note": note} if note else {})}


def evaluate_run(metrics: dict, rules: dict) -> dict:
    cv = metrics.get("cv") or {}
    folds = cv.get("folds") or []
    checks = []
    def finite(value):
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

    def accuracy(value):
        return finite(value) and 0 <= value <= 1

    checks.append(check("people", len(folds), rules["min_people"], len(folds) >= rules["min_people"]))

    beat = [f for f in folds if "baseline" in f
            and accuracy(f["model"].get("balanced_accuracy")) and accuracy(f["baseline"].get("balanced_accuracy"))
            and f["model"]["balanced_accuracy"] >= f["baseline"]["balanced_accuracy"]]
    scored = [f for f in folds if "baseline" in f and accuracy(f["model"].get("balanced_accuracy"))
              and accuracy(f["baseline"].get("balanced_accuracy"))]
    checks.append(check("valid_fold_metrics", len(scored), len(folds), len(scored) == len(folds) and bool(folds)))
    share = round(len(beat) / len(scored), 3) if scored else None
    checks.append(check("share_of_people_beating_rule", share, rules["min_share_people_beating_rule"],
                        share is not None and share >= rules["min_share_people_beating_rule"]))

    op = cv.get("operating_point") or {}
    ho = op.get("held_out_choice") or {}
    ff, recall = ho.get("false_flags_per_min"), ho.get("recall")
    checks.append(check("held_out_false_flags_per_min", ff, rules["max_false_flags_per_min"],
                        finite(ff) and 0 <= ff <= rules["max_false_flags_per_min"],
                        "" if ho else "no operating point: rerun with the current train.py on a table with looks"))

    covered, total = ho.get("people_with_setting"), ho.get("people_total")
    checks.append(check("people_with_a_held_out_setting", f"{covered}/{total}" if total else None,
                        "all", total == len(folds) and covered == total and bool(total),
                        "" if covered == total else "no setting met the false-flag limit on the other people "
                                                    "for some held-out people; recall and false flags above "
                                                    "exclude them"))

    limit = rules["max_false_flags_per_min"]
    rule_rows = [r for r in (op.get("rule") or [])
                 if finite(r.get("false_flags_per_min")) and 0 <= r["false_flags_per_min"] <= limit
                 and finite(r.get("recall")) and 0 <= r["recall"] <= 1]
    rule_recall = max((r["recall"] for r in rule_rows), default=None)
    gain = round(recall - rule_recall, 3) if finite(recall) and 0 <= recall <= 1 and rule_recall is not None else None
    checks.append(check("held_out_recall_gain_over_rule", gain, rules["min_recall_gain_over_rule"],
                        gain is not None and gain >= rules["min_recall_gain_over_rule"],
                        f"model {recall} vs rule {rule_recall}" if gain is not None else "missing recall"))

    return {"passed": all(c["passed"] for c in checks), "checks": checks,
            "held_out_recall": recall, "held_out_false_flags_per_min": ff,
            "chosen": op.get("chosen"),
            "balanced_accuracy_mean": (cv.get("model") or {}).get("balanced_accuracy_mean")}


def decide(run_dirs: list[Path], rules: dict) -> dict:
    candidates = []
    for d in run_dirs:
        mpath = Path(d) / "metrics.json"
        if not all((Path(d) / name).is_file() for name in ("metrics.json", "model.joblib", "run_info.json")):
            candidates.append({"run": str(d), "passed": False,
                               "checks": [check("required artifacts present", False, True, False)]})
            continue
        info = json.loads((Path(d) / "run_info.json").read_text()) if (Path(d) / "run_info.json").exists() else {}
        candidates.append({"run": str(d), "run_name": info.get("run_name"), "git_commit": info.get("git_commit"),
                           "data_sha256": info.get("data_sha256"),
                           **evaluate_run(json.loads(mpath.read_text()), rules)})
    passing = [c for c in candidates if c["passed"]]
    best = max(passing, key=lambda c: (c["held_out_recall"] or 0, c["balanced_accuracy_mean"] or 0)) if passing else None
    return {"decided_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "rules": rules,
            "promoted": best["run"] if best else None, "candidates": candidates}


def register(decision: dict, registry: Path) -> Path | None:
    """Copy the promoted run into the registry and point CANDIDATE.json at it."""
    if not decision["promoted"]:
        return None
    src = Path(decision["promoted"])
    winner = next(c for c in decision["candidates"] if c["run"] == decision["promoted"])
    name = winner.get("run_name") or src.name
    digest = hashlib.sha256()
    for filename in ("model.joblib", "metrics.json", "run_info.json"):
        digest.update(filename.encode() + (src / filename).read_bytes())
    dest = registry / "candidates" / (Path(name).name + "-" + digest.hexdigest())
    dest.mkdir(parents=True, exist_ok=True)
    for f in MODEL_FILES:
        if (src / f).exists():
            if (dest / f).exists():
                if (dest / f).read_bytes() != (src / f).read_bytes():
                    raise ValueError("Refusing to overwrite an immutable registered artifact")
            else:
                shutil.copy2(src / f, dest / f)
    chosen = winner.get("chosen") or {}
    pointer = {"model_dir": str(dest), "run_name": name, "source_run": str(src),
               "git_commit": winner.get("git_commit"), "data_sha256": winner.get("data_sha256"),
               "threshold": chosen.get("threshold"), "min_s": chosen.get("min_s"),
               "promoted_utc": decision["decided_utc"],
               "held_out_recall": winner["held_out_recall"],
               "held_out_false_flags_per_min": winner["held_out_false_flags_per_min"]}
    (registry / "CANDIDATE.json").write_text(json.dumps(pointer, indent=2) + "\n")
    return dest


def print_decision(decision: dict) -> None:
    for c in decision["candidates"]:
        status = "PASS" if c["passed"] else "FAIL"
        print(f"{status}  {c.get('run_name') or c['run']}")
        for ch in c["checks"]:
            mark = "ok " if ch["passed"] else "NO "
            note = f"   ({ch['note']})" if ch.get("note") else ""
            print(f"      {mark} {ch['check']}: {ch['value']} (limit {ch['limit']}){note}")
    print(f"\npromoted: {decision['promoted'] or 'nothing (the rule stays)'}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", nargs="+", type=Path, required=True, help="run output folders")
    ap.add_argument("--rules", type=Path, default=Path(__file__).parent / "configs" / "promotion.yaml")
    ap.add_argument("--out", type=Path, required=True, help="folder for decision.json")
    ap.add_argument("--registry", type=Path, help="registry folder; the promoted model is copied here")
    args = ap.parse_args(argv)

    rules = yaml.safe_load(args.rules.read_text())
    decision = decide(args.runs, rules)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "decision.json").write_text(json.dumps(decision, indent=2, default=str) + "\n")
    print_decision(decision)
    print(json.dumps({"severity": "INFO", "service": "gaze-training", "stage": "promotion_gate",
                      "promoted": decision["promoted"],
                      "passed": [c.get("run_name") for c in decision["candidates"] if c["passed"]]}))
    if args.registry:
        dest = register(decision, args.registry)
        if dest:
            print(f"registered {dest} -> {args.registry / 'CANDIDATE.json'}")


if __name__ == "__main__":
    main()
