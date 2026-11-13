"""ASR and audio-feature evaluation (the MS2 "ASR and audio-feature evaluation" deliverable).

For each test clip, compare what our pipeline produced with
what a human wrote down by hand, and report how often we got it right.

  WER            word error rate of the transcript (lower is better; 0.10 = 10% of words wrong)
  filler P / R   precision: of the fillers we reported, how many were real
                 recall:    of the real fillers, how many we found  <- the known weak spot
  pause P / R    same idea for pauses; a detected pause counts as correct if
                 it overlaps a hand-marked pause
  term recall    of the technical terms actually said (label "terms"), how many appear
                 correctly in the transcript, e.g. "k nearest neighbor" not "Kenya's neighbor"

Usage (from src/audio/):
  python eval/audio_eval.py --pred-dir <dir with CLIP.01_audio_features.json> \
                            --labels-dir <labels folder> \
                            --out eval/results.csv

Label file format (CLIP.labels.json, kept with the team's DVC-tracked data). Only "clip" is required;
leave out any part you didn't label and it is reported as "-" (not measured):
  {"clip": "CLIP",
   "transcript": "exactly what was said including um and uh",   <- just type it
   "fillers": [{"text": "um", "t": 1.2}, ...],                  <- rough time from any video player
   "pauses":  [[start, end], ...],                              <- needs Audacity-level precision
   "terms":   ["k nearest neighbor", "random forest"],           <- technical terms actually said
   "speaker": "elizabeth"}                                      <- for per-speaker results
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path

import jiwer

FILLER_TOLERANCE_S = 0.5   # a predicted filler matches a label within this many seconds


def normalize(text: str) -> str:
    """Lowercase and drop punctuation so "Um," and "um" count as the same word.
    Labels write numbers as digits ("2023"), as Whisper usually does.
    """
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]", " ", text.lower())).strip()


def _prf(tp: int, n_pred: int, n_true: int) -> tuple[float | None, float | None]:
    precision = tp / n_pred if n_pred else None
    recall = tp / n_true if n_true else None
    return precision, recall


def match_intervals(pred: list[tuple[float, float]], true: list[tuple[float, float]]) -> int:
    """One-to-one greedy matching: an interval matches if it overlaps an unused label."""
    used, tp = set(), 0
    for ps, pe in pred:
        for j, (ts, te) in enumerate(true):
            if j not in used and ps < te and ts < pe:
                used.add(j)
                tp += 1
                break
    return tp


def match_points(pred: list[tuple[float, float]], true_t: list[float], tol: float) -> int:
    """A predicted [start, end] matches a labelled time t if t is within tol of the interval."""
    used, tp = set(), 0
    for ps, pe in pred:
        for j, t in enumerate(true_t):
            if j not in used and ps - tol <= t <= pe + tol:
                used.add(j)
                tp += 1
                break
    return tp


def term_hits(terms: list[str], hypothesis: str) -> int:
    """How many labelled terms appear in the transcript (after the same normalisation as WER)."""
    hyp = f" {normalize(hypothesis)} "
    return sum(1 for t in terms if normalize(t) and f" {normalize(t)} " in hyp)


def evaluate_clip(pred: dict, label: dict) -> dict:
    """Grade one clip. A label file may leave out "transcript", "pauses" or "fillers";
    anything left out is reported as not measured (None), never as zero."""
    m = pred["metrics"]

    wer = None
    if label.get("transcript"):
        wer = jiwer.wer(normalize(label["transcript"]), normalize(pred["transcript"]))

    pred_pauses = [(p["start"], p["end"]) for p in m["pauses"]]
    pause_tp = pause_p = pause_r = n_true_pauses = None
    if "pauses" in label:
        true_pauses = [tuple(p) for p in label["pauses"]]
        n_true_pauses = len(true_pauses)
        pause_tp = match_intervals(pred_pauses, true_pauses)
        pause_p, pause_r = _prf(pause_tp, len(pred_pauses), n_true_pauses)

    pred_fill = [(f["start"], f["end"]) for f in m["filler_words"]]
    filler_tp = fill_p = fill_r = n_true_fill = None
    if "fillers" in label:
        true_fill = [f["t"] for f in label["fillers"]]
        n_true_fill = len(true_fill)
        filler_tp = match_points(pred_fill, true_fill, FILLER_TOLERANCE_S)
        fill_p, fill_r = _prf(filler_tp, len(pred_fill), n_true_fill)

    terms_true = terms_matched = term_recall = None
    if label.get("terms"):
        terms_true = len(label["terms"])
        terms_matched = term_hits(label["terms"], pred["transcript"])
        term_recall = terms_matched / terms_true

    return {
        "clip": label["clip"],
        "wer": wer,
        "pauses_pred": len(pred_pauses),
        "pauses_true": n_true_pauses,
        "pauses_matched": pause_tp,
        "pause_precision": pause_p,
        "pause_recall": pause_r,
        "fillers_pred": len(pred_fill),
        "fillers_true": n_true_fill,
        "fillers_matched": filler_tp,
        "filler_precision": fill_p,
        "filler_recall": fill_r,
        "terms_true": terms_true,
        "terms_matched": terms_matched,
        "term_recall": term_recall,
        "wpm": m["speaking_rate_wpm"],
        "warnings": ";".join(w["code"] for w in pred["warnings"]),
    }


def _fmt(v) -> str:
    return "-" if v is None else f"{v:.2f}" if isinstance(v, float) else str(v)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pred-dir", type=Path, required=True)
    ap.add_argument("--labels-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=Path("eval/results.csv"))
    args = ap.parse_args()

    rows = []
    for label_path in sorted(args.labels_dir.glob("*.labels.json")):
        label = json.loads(label_path.read_text(encoding="utf-8"))
        pred_path = args.pred_dir / f"{label['clip']}.01_audio_features.json"
        if not pred_path.exists():
            print(f"skip {label['clip']}: no prediction at {pred_path}")
            continue
        rows.append(evaluate_clip(json.loads(pred_path.read_text(encoding="utf-8")), label))

    if not rows:
        raise SystemExit("No clips evaluated.")

    cols = list(rows[0].keys())
    print("| " + " | ".join(cols) + " |")
    print("|" + "---|" * len(cols))
    for r in rows:
        print("| " + " | ".join(_fmt(r[c]) for c in cols) + " |")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=cols)
        writer.writeheader()
        writer.writerows(rows)
    print(f"\nwrote {args.out}")


if __name__ == "__main__":
    main()
