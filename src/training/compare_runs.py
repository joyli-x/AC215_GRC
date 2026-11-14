"""Compare training runs: model vs rule per held-out person, and per scripted target.

Reads each run's metrics.json (a local output folder from train.py, or a gs:// run folder) and
prints two tables, both from the leave-one-person-out cross-validation:

  people   balanced accuracy, model / rule, for every held-out person, plus the mean
  targets  accuracy per target, averaged over the people who have that target (so one person's
           long reading stretch doesn't outweigh everyone else)
  events   sustained look-aways (2 s+ by default), as feedback would use them: how many real
           look-aways were flagged (recall), how many flags were real (precision), and false
           "you looked away" flags per minute of actual eye contact
  operating the decision setting (threshold, minimum event length) with the best recall whose
           false flags stay within the run's limit, and the honest held-out estimate of it

  uv run python compare_runs.py outputs/raw outputs/raw_bs_bal outputs/raw_bs_balt
  uv run python compare_runs.py outputs/*                      # every run folder
  uv run python compare_runs.py outputs/raw --csv outputs/compare   # also write CSVs
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd


def load_metrics(run: str) -> dict:
    if run.startswith("gs://"):
        from google.cloud import storage

        bucket, _, blob = run[len("gs://"):].partition("/")
        text = storage.Client().bucket(bucket).blob(f"{blob.rstrip('/')}/metrics.json").download_as_text()
        return json.loads(text)
    return json.loads((Path(run) / "metrics.json").read_text())


def name_of(run: str) -> str:
    return run.rstrip("/").split("/")[-1] if not run.rstrip("/").endswith("/model") \
        else run.rstrip("/").split("/")[-3]


def people_table(runs: dict[str, dict]) -> pd.DataFrame:
    rows = []
    for name, m in runs.items():
        cv = m.get("cv") or {}
        if not cv:
            print(f"  {name}: no cross-validation in metrics.json (set cv: leave_one_group_out)", file=sys.stderr)
            continue
        row = {"run": name,
               "model": cv["model"].get("balanced_accuracy_mean"), "model_sd": cv["model"].get("balanced_accuracy_std"),
               "rule": (cv.get("baseline") or {}).get("balanced_accuracy_mean")}
        for f in cv["folds"]:
            person = next(v for k, v in f.items() if k not in ("n", "model", "baseline"))
            model = f["model"].get("balanced_accuracy")
            rule = (f.get("baseline") or {}).get("balanced_accuracy")
            row[person] = f"{model:.2f}/{rule:.2f}" if rule is not None else f"{model:.2f}"
        rows.append(row)
    return pd.DataFrame(rows).set_index("run") if rows else pd.DataFrame()


def targets_table(runs: dict[str, dict]) -> pd.DataFrame:
    cols, rule, people = {}, None, None
    for name, m in runs.items():
        rows = (m.get("cv") or {}).get("per_person_target")
        if not rows:
            continue
        pt = pd.DataFrame(rows)
        avg = pt.groupby("target")[["model_accuracy", "baseline_accuracy"]].mean()
        cols[name] = avg["model_accuracy"]
        n = pt.groupby("target").size()
        rule = avg["baseline_accuracy"] if rule is None else rule.combine_first(avg["baseline_accuracy"])
        people = n if people is None else people.combine_first(n)
    if not cols:
        return pd.DataFrame()
    out = pd.DataFrame(cols)
    out["rule"] = rule
    out["people"] = people
    return out


def events_table(runs: dict[str, dict]) -> pd.DataFrame:
    rows = []
    for name, m in runs.items():
        for who, ev in ((m.get("cv") or {}).get("events") or {}).items():
            if ev:
                rows.append({"run": name, "who": "model" if who == "model" else "rule",
                             "recall": ev.get("recall"), "precision": ev.get("precision"),
                             "false_flags_per_min": ev.get("false_flags_per_min"),
                             "false_flags": ev.get("false_flags"), "off_looks": ev.get("off_looks")})
    if not rows:
        return pd.DataFrame()
    t = pd.DataFrame(rows)
    rule = t[t["who"] == "rule"].drop_duplicates("who").assign(run="(rule)")
    return pd.concat([t[t["who"] == "model"], rule]).drop(columns="who").set_index("run")


def operating_table(runs: dict[str, dict]) -> pd.DataFrame:
    rows = []
    for name, m in runs.items():
        op = (m.get("cv") or {}).get("operating_point")
        if not op:
            continue
        ch, ho = op.get("chosen") or {}, op.get("held_out_choice") or {}
        rows.append({"run": name, "limit_per_min": op.get("max_false_flags_per_min"),
                     "threshold": ch.get("threshold"), "min_s": ch.get("min_s"),
                     "recall": ch.get("recall"), "false_flags_per_min": ch.get("false_flags_per_min"),
                     "held_out_recall": ho.get("recall"), "held_out_false_flags_per_min": ho.get("false_flags_per_min"),
                     "held_out_people": f"{ho.get('people_with_setting')}/{ho.get('people_total')}"
                                        if ho.get("people_total") else None})
    return pd.DataFrame(rows).set_index("run") if rows else pd.DataFrame()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="+", help="run output folders (local or gs://.../model)")
    ap.add_argument("--csv", type=Path, help="also write people.csv and targets.csv to this folder")
    args = ap.parse_args(argv)

    runs = {}
    for r in args.runs:
        try:
            runs[name_of(r)] = load_metrics(r)
        except FileNotFoundError:
            print(f"  {r}: no metrics.json, skipped", file=sys.stderr)
    if not runs:
        raise SystemExit("no runs with metrics.json")

    people = people_table(runs)
    targets = targets_table(runs)
    pd.set_option("display.width", 200)
    print("Balanced accuracy, leave-one-person-out (per person: model/rule)\n")
    print(people.round(2).to_string() if not people.empty else "  (none)")
    print("\nAccuracy per target, averaged over people (rule = the 12/15 threshold rule)\n")
    print(targets.round(2).to_string() if not targets.empty else "  (none: rerun with the current train.py)")
    events = events_table(runs)
    print("\nLook-away events (sustained looking away, as feedback would use it)\n")
    print(events.to_string() if not events.empty
          else "  (none: needs a table with look/clip/t_s columns and the current train.py)")
    operating = operating_table(runs)
    print("\nOperating point (best recall within the false-flag limit; held_out = chosen without the person)\n")
    print(operating.to_string() if not operating.empty else "  (none: rerun with the current train.py)")
    if not operating.empty and operating["threshold"].isna().any():
        print("  (blank threshold: no setting met the limit for that run)")
    if not operating.empty and "held_out_people" in operating:
        print("  (held_out_people: how many people a setting could be chosen for; the held-out recall and\n"
              "   false flags only cover those people)")
    if args.csv:
        args.csv.mkdir(parents=True, exist_ok=True)
        people.to_csv(args.csv / "people.csv")
        targets.to_csv(args.csv / "targets.csv")
        events.to_csv(args.csv / "events.csv")
        operating.to_csv(args.csv / "operating.csv")
        print(f"\nwrote {args.csv / 'people.csv'} and {args.csv / 'targets.csv'}")


if __name__ == "__main__":
    main()
