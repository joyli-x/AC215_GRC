"""Sweep audio settings against hand labels, and check they hold for people they weren't tuned on.

Transcription (the slow part) is already cached by asr_dump.py, so every setting is scored in
seconds by re-running only the measuring stages (s2/s4/s3/s6) on the saved WhisperX output.

  uv run python eval/sweep.py --aligned-dir eval/aligned/base_prompt --labels-dir eval/labels
  uv run python eval/sweep.py ... --grid pause_min_s=0.2,0.25,0.3,0.35,0.4 --grid long_pause_s=1.0,1.5,2.0
  uv run python eval/sweep.py ... --wandb        # same sweep as a W&B Sweep (grid search, charts)

What it reports (saved in eval/sweeps/<time>/ and printed):
  results.csv     every setting with pooled precision / recall / F1
  per_speaker.csv the best setting's results for each speaker
  summary.json    the best setting, and leave-one-speaker-out: for each speaker, the setting
                  chosen WITHOUT their clips and how it scored on them. If those choices agree
                  and score close to each speaker's own best, the thresholds generalise.

Pause F1 needs labels with "pauses"; filler F1 needs "fillers". Speakers come from each label's
"speaker" field (clips without one are grouped as "unknown").
"""
from __future__ import annotations

import argparse
import csv
import dataclasses
import itertools
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audio_eval  # noqa: E402
import experiments  # noqa: E402

DEFAULT_GRID = {
    "pause_min_s": ["0.2", "0.25", "0.3", "0.35", "0.4"],
    "markers_require_context": ["true", "false"],
}
SWEEPS_DIR = Path(__file__).resolve().parent / "sweeps"


def f1(p: float | None, r: float | None) -> float | None:
    if p is None or r is None:
        return None
    return round(2 * p * r / (p + r), 4) if p + r else 0.0


def parse_grid(items: list[str]) -> dict[str, list[str]]:
    if not items:
        return dict(DEFAULT_GRID)
    grid = {}
    for item in items:
        key, sep, values = item.partition("=")
        if not sep or not values:
            raise SystemExit(f"--grid expects KEY=v1,v2,...; got {item!r}")
        experiments.parse_overrides([f"{key}={v}" for v in values.split(",")[:1]])  # validates the key
        grid[key] = [v.strip() for v in values.split(",") if v.strip()]
    return grid


def settings(grid: dict[str, list[str]]) -> list[dict]:
    """Every combination, typed (bools and floats as in AudioConfig)."""
    keys = list(grid)
    return [experiments.parse_overrides([f"{k}={v}" for k, v in zip(keys, combo)])
            for combo in itertools.product(*(grid[k] for k in keys))]


def load_clips(aligned_dir: Path, labels_dir: Path) -> list[dict]:
    clips = []
    for path in sorted(labels_dir.glob("*.labels.json")):
        label = json.loads(path.read_text(encoding="utf-8"))
        aligned = aligned_dir / f"{label['clip']}.json"
        if not aligned.exists():
            print(f"  skipping {label['clip']}: no WhisperX output in {aligned_dir}")
            continue
        clips.append({"label": label, "aligned": aligned, "speaker": label.get("speaker", "unknown")})
    if not clips:
        raise SystemExit("no labelled clips with cached WhisperX output")
    return clips


def score_rows(rows: list[dict]) -> dict:
    s = experiments.summarize(rows, [], [])
    out = {k: s[k] for k in ("pause_precision", "pause_recall", "filler_precision", "filler_recall")}
    out["pause_f1"] = f1(s["pause_precision"], s["pause_recall"])
    out["filler_f1"] = f1(s["filler_precision"], s["filler_recall"])
    measured = [v for v in (out["pause_f1"], out["filler_f1"]) if v is not None]
    out["mean_f1"] = round(sum(measured) / len(measured), 4) if measured else None
    return out


def evaluate_setting(overrides: dict, clips: list[dict], workdir: Path) -> list[dict]:
    cfg = dataclasses.replace(experiments.CONFIG, **overrides)
    rows = []
    for c in clips:
        pred = experiments.predict_clip(c["aligned"], cfg, workdir)
        rows.append({**audio_eval.evaluate_clip(pred, c["label"]), "speaker": c["speaker"]})
    return rows


def best(results: list[dict], objective: str, speakers: set[str] | None = None) -> dict | None:
    """Best setting by `objective`, pooled over the given speakers (all if None). Ties: first wins."""
    top, top_score = None, None
    for r in results:
        rows = [row for row in r["rows"] if speakers is None or row["speaker"] in speakers]
        score = score_rows(rows)[objective] if rows else None
        if score is not None and (top_score is None or score > top_score):
            top, top_score = r, score
    return top


def leave_one_speaker_out(results: list[dict], objective: str) -> list[dict]:
    speakers = sorted({row["speaker"] for row in results[0]["rows"]})
    if len(speakers) < 2:
        return []
    folds = []
    for held_out in speakers:
        chosen = best(results, objective, set(speakers) - {held_out})
        own_best = best(results, objective, {held_out})
        if chosen is None or own_best is None:
            continue
        on_held_out = score_rows([r for r in chosen["rows"] if r["speaker"] == held_out])[objective]
        ceiling = score_rows([r for r in own_best["rows"] if r["speaker"] == held_out])[objective]
        folds.append({"held_out": held_out, "chosen_setting": chosen["setting"],
                      objective: on_held_out, "own_best": ceiling,
                      "gap": round(ceiling - on_held_out, 4) if on_held_out is not None else None})
    return folds


def run_sweep(aligned_dir: Path, labels_dir: Path, grid: dict[str, list[str]], objective: str,
              out_root: Path = SWEEPS_DIR) -> dict:
    clips = load_clips(aligned_dir, labels_dir)
    with tempfile.TemporaryDirectory() as tmp:
        results = [{"setting": s, "rows": evaluate_setting(s, clips, Path(tmp))} for s in settings(grid)]
    for r in results:
        r["scores"] = score_rows(r["rows"])

    top = best(results, objective)
    if top is None:
        raise SystemExit(f"no setting has a measurable {objective}: label pauses and/or fillers first")
    folds = leave_one_speaker_out(results, objective)
    per_speaker = [{"speaker": sp, **score_rows([r for r in top["rows"] if r["speaker"] == sp])}
                   for sp in sorted({r["speaker"] for r in top["rows"]})]
    agree = sum(f["chosen_setting"] == top["setting"] for f in folds)

    out_dir = out_root / datetime.now().strftime("%Y-%m-%d_%H%M%S")
    out_dir.mkdir(parents=True)
    keys = list(grid)
    with open(out_dir / "results.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys + list(results[0]["scores"]))
        w.writeheader()
        w.writerows({**r["setting"], **r["scores"]} for r in results)
    with open(out_dir / "per_speaker.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(per_speaker[0]))
        w.writeheader()
        w.writerows(per_speaker)
    summary = {
        "objective": objective, "grid": grid, "n_clips": len(clips),
        "speakers": sorted({c["speaker"] for c in clips}),
        "best_setting": top["setting"], "best_scores": top["scores"],
        "leave_one_speaker_out": folds,
        "loso_agreement": f"{agree} of {len(folds)} folds chose the overall best setting" if folds else None,
        "data": experiments.data_version(labels_dir), "environment": experiments.environment(),
        "aligned_dir": str(aligned_dir),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, default=str) + "\n", encoding="utf-8")

    print(f"\n{len(results)} settings x {len(clips)} clips ({', '.join(summary['speakers'])}) -> {out_dir}")
    print(f"best by {objective}: {top['setting']}  {top['scores']}")
    for fold in folds:
        print(f"  without {fold['held_out']:<10} chose {fold['chosen_setting']}  "
              f"-> {objective} {fold[objective]} on {fold['held_out']} (their own best {fold['own_best']})")
    if folds:
        print(f"  {summary['loso_agreement']}")
    return {"results": results, "summary": summary, "out_dir": out_dir}


def log_wandb_sweep(sweep: dict, grid: dict[str, list[str]], objective: str, project: str) -> str:
    """Re-play the computed grid as a W&B Sweep (method: grid), so W&B draws its sweep charts."""
    import wandb

    by_setting = {json.dumps(r["setting"], sort_keys=True): r for r in sweep["results"]}
    typed = {k: sorted({s[k] for s in (r["setting"] for r in sweep["results"])}, key=str) for k in grid}
    sweep_id = wandb.sweep({"method": "grid", "metric": {"name": objective, "goal": "maximize"},
                            "parameters": {k: {"values": v} for k, v in typed.items()}},
                           project=project, entity=os.environ.get("WANDB_ENTITY"))

    def one_run():
        run = wandb.init(job_type="audio-sweep", tags=["audio", "sweep"])
        setting = {k: run.config[k] for k in grid}
        r = by_setting[json.dumps(setting, sort_keys=True)]
        run.log({k: v for k, v in r["scores"].items() if v is not None})
        run.finish()

    wandb.agent(sweep_id, function=one_run, count=len(sweep["results"]), project=project,
                entity=os.environ.get("WANDB_ENTITY"))
    run = wandb.init(project=project, entity=os.environ.get("WANDB_ENTITY"), job_type="audio-sweep-summary",
                     name=f"sweep-summary-{sweep['out_dir'].name}", tags=["audio", "sweep"],
                     config={"objective": objective, "grid": grid, "sweep_id": sweep_id})
    s = sweep["summary"]
    run.summary.update({"best_setting": s["best_setting"], **{f"best/{k}": v for k, v in s["best_scores"].items()
                                                               if v is not None}})
    if s["leave_one_speaker_out"]:
        cols = ["held_out", "chosen_setting", objective, "own_best", "gap"]
        run.log({"leave_one_speaker_out": wandb.Table(
            columns=cols, data=[[str(f[c]) if c == "chosen_setting" else f[c] for c in cols]
                                for f in s["leave_one_speaker_out"]])})
    run.finish()
    return sweep_id


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--aligned-dir", type=Path, required=True)
    ap.add_argument("--labels-dir", type=Path, required=True)
    ap.add_argument("--grid", action="append", default=[], metavar="KEY=v1,v2",
                    help=f"setting values to try (default: {DEFAULT_GRID})")
    ap.add_argument("--objective", choices=["mean_f1", "pause_f1", "filler_f1"], default="mean_f1")
    ap.add_argument("--wandb", action="store_true", help="also run it as a W&B Sweep")
    ap.add_argument("--wandb-project", default=os.environ.get("WANDB_PROJECT", "grc-audio"))
    args = ap.parse_args(argv)

    grid = parse_grid(args.grid)
    sweep = run_sweep(args.aligned_dir, args.labels_dir, grid, args.objective)
    if args.wandb:
        sweep_id = log_wandb_sweep(sweep, grid, args.objective, args.wandb_project)
        print(f"W&B sweep: {sweep_id}")


if __name__ == "__main__":
    main()
