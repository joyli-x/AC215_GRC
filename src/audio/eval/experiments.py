"""Experiment runner + log (the MS2 "experiment logs" deliverable for audio).

An experiment = "take saved WhisperX output, run our audio
stages with some settings, grade the result against the hand labels, and
write down everything needed to reproduce it." Every run gets its own
folder and one line in eval/experiments/index.csv, which is the log you
show in the slides.

Usage (from src/audio/):
  # 1. run an experiment on cached WhisperX output (made by eval/asr_dump.py)
  uv run python eval/experiments.py run --name prompt \\
      --aligned-dir eval/aligned/small_en_prompt --labels-dir <labels folder> \\
      --description "small.en with disfluency prompt, default thresholds"

  # same ASR output, different threshold: takes seconds, no GPU
  uv run python eval/experiments.py run --name pause025 \\
      --aligned-dir eval/aligned/small_en_prompt --set pause_min_s=0.25

  # 2. see every experiment so far as a table
  uv run python eval/experiments.py list

  # 3. W&B (needs `uv add --dev wandb` and WANDB_API_KEY or `wandb login`)
  uv run python eval/experiments.py run ... --wandb          # log a new run
  uv run python eval/experiments.py sync --all               # upload existing runs
  uv run python eval/experiments.py sync 2026-10-20_171837_prompt

Each run writes eval/experiments/{timestamp}_{name}/:
  summary.json      headline numbers (corpus WER, pause/filler precision+recall)
  per_clip.csv      the same numbers for each clip
  config.json       every AudioConfig value used (after --set overrides)
  asr_run_info.json model, prompt, versions from asr_dump.py
  environment.json  library versions + git commit
  data.json         which DVC-tracked data version was in the repo (md5 from each .dvc file)
  predictions/      the audio JSON produced for each clip
"""
from __future__ import annotations

import argparse
import csv
import dataclasses
import json
import platform
import re
import subprocess
import sys
from datetime import datetime
from importlib import metadata
from pathlib import Path

SERVICE_ROOT = Path(__file__).resolve().parents[1]

def _find_repo_root(start: Path) -> Path:
    """The folder containing .git, searching upward. Works wherever the team moves this
    service (src/audio, src/audio, ...). Falls back to two levels up."""
    for parent in start.parents:
        if (parent / ".git").exists():
            return parent
    return start.parents[1] if len(start.parents) > 1 else start.parent


REPO_ROOT = _find_repo_root(SERVICE_ROOT)
sys.path.insert(0, str(SERVICE_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import jiwer  # noqa: E402

import audio_eval  # noqa: E402
from app.config import CONFIG, AudioConfig  # noqa: E402
from app.stages import s2_timing, s3_prosody, s4_fillers, s6_assemble  # noqa: E402

EXPERIMENTS_DIR = SERVICE_ROOT / "eval" / "experiments"
INDEX_COLUMNS = [
    "run_id", "name", "description", "aligned_dir", "asr_model", "initial_prompt",
    "overrides", "dataset_version", "git_commit", "n_clips", "n_failed",
    "wer", "pause_precision", "pause_recall", "filler_precision", "filler_recall", "mean_wpm",
]


# ---------------------------------------------------------------- config

def parse_overrides(pairs: list[str], base: AudioConfig = CONFIG) -> dict:
    """Turn ["pause_min_s=0.25", "rate_mode=articulation"] into typed values."""
    fields = {f.name: f for f in dataclasses.fields(base)}
    out = {}
    for pair in pairs:
        key, sep, raw = pair.partition("=")
        if not sep or key not in fields or key == "schema_dir":
            raise SystemExit(f"bad --set {pair!r}; valid keys: {', '.join(k for k in fields if k != 'schema_dir')}")
        current = getattr(base, key)
        if isinstance(current, bool):
            out[key] = raw.lower() in ("1", "true", "yes")
        else:
            out[key] = type(current)(raw)
    return out


def config_to_dict(cfg: AudioConfig) -> dict:
    return {k: (str(v) if isinstance(v, Path) else v) for k, v in dataclasses.asdict(cfg).items()}


# ---------------------------------------------------------------- provenance

def _git(*args: str) -> str | None:
    try:
        return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def environment() -> dict:
    git = _git

    pkgs = {}
    for pkg in ("praat-parselmouth", "numpy", "pandas", "pydantic", "jsonschema", "jiwer"):
        try:
            pkgs[pkg] = metadata.version(pkg)
        except metadata.PackageNotFoundError:
            pkgs[pkg] = None
    status = git("status", "--porcelain")
    return {
        "python": platform.python_version(),
        "packages": pkgs,
        "git_commit": git("rev-parse", "HEAD"),
        "git_dirty": bool(status) if status is not None else None,
    }


def _rel(path: Path) -> str:
    """Repo-relative path, so logs look the same on everyone's machine."""
    try:
        return Path(path).resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(path)


def parse_dvc_file(text: str) -> list[dict]:
    """Read the "outs" entries of a .dvc file (md5, path, size, nfiles), no YAML library needed.

    A .dvc file is DVC's small text receipt for a tracked folder or file, e.g.
        outs:
        - md5: 3f2a...dir
          size: 4823112
          nfiles: 12
          hash: md5
          path: clips
    """
    outs: list[dict] = []
    current: dict | None = None
    in_outs = False
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith((" ", "-")):          # a top-level key
            in_outs = line.startswith("outs:")
            continue
        if not in_outs:
            continue
        item = line.strip()
        if item.startswith("- "):
            current = {}
            outs.append(current)
            item = item[2:]
        key, sep, value = item.partition(":")
        if current is not None and sep and key.strip() in ("md5", "path", "size", "nfiles"):
            current[key.strip()] = value.strip()
    return outs


def data_version(labels_dir: Path) -> dict:
    """Which version of the DVC-tracked data was in the repo for this run.

    Records, for every committed .dvc file: what it tracks, its md5 (DVC's fingerprint of
    the data), the git commit that last changed it, and whether it has uncommitted edits.
    The md5 + commit pin the exact data: `git checkout <commit> && dvc pull` gets it back.
    """
    listed = _git("ls-files", "*.dvc") or ""
    datasets = []
    for rel in filter(None, listed.splitlines()):
        path = REPO_ROOT / rel
        if not path.exists():
            continue
        for out in parse_dvc_file(path.read_text(encoding="utf-8")):
            datasets.append({
                "dvc_file": rel,
                "path": out.get("path"),
                "md5": out.get("md5"),
                "nfiles": out.get("nfiles"),
                "dvc_file_commit": _git("log", "-1", "--format=%h", "--", rel),
                "dvc_file_uncommitted": bool(_git("status", "--porcelain", "--", rel)),
            })
    result: dict = {"tool": "dvc", "datasets": datasets, "labels_dir": _rel(labels_dir)}
    if not datasets:
        result["note"] = "no committed .dvc files found; data version not recorded"
    return result


def dataset_version_label(data: dict) -> str:
    """Short form for index.csv, e.g. "clips@3f2a91c0"."""
    return ";".join(f"{d['path']}@{(d['md5'] or '')[:8]}" for d in data.get("datasets", []))


# ---------------------------------------------------------------- running

def predict_clip(aligned_path: Path, cfg: AudioConfig, out_dir: Path) -> dict:
    """Run s2 -> s4 -> s3 (if the wav exists) -> s6 on one cached WhisperX output."""
    aligned = json.loads(aligned_path.read_text(encoding="utf-8"))
    clip = aligned_path.stem
    timing = s2_timing.run(aligned["segments"], cfg)
    fillers = s4_fillers.detect(timing.words, cfg)

    prosody = None
    wav = aligned_path.with_suffix(".wav")
    if wav.exists():
        bounds = timing.speech_bounds
        prosody = s3_prosody.extract(wav, cfg, offset_s=aligned.get("audio_offset_s", 0.0),
                                     speech_bounds=bounds)

    # low_confidence_segments come from s5; not graded here.
    data = s6_assemble.build(clip, aligned["duration_s"], timing, fillers, prosody, [], config=cfg)
    s6_assemble.write(data, out_dir / clip)
    return data


def summarize(rows: list[dict], refs: list[str], hyps: list[str]) -> dict:
    """Corpus-level numbers: pool all clips, then compute (not an average of averages)."""
    ok = [r for r in rows if "error" not in r]

    def ratio(num_key, den_key):
        # Only clips where this part was hand-labelled count (matched is None otherwise).
        labelled = [r for r in ok if r.get(num_key) is not None]
        den = sum(r[den_key] for r in labelled)
        return round(sum(r[num_key] for r in labelled) / den, 4) if den else None

    wpms = [r["wpm"] for r in ok if r.get("wpm") is not None]
    pairs = [(r, h) for r, h in zip(refs, hyps) if r]
    return {
        "n_clips": len(rows),
        "n_failed": len(rows) - len(ok),
        "wer": round(jiwer.wer([r for r, _ in pairs], [h for _, h in pairs]), 4) if pairs else None,
        "pause_precision": ratio("pauses_matched", "pauses_pred"),
        "pause_recall": ratio("pauses_matched", "pauses_true"),
        "filler_precision": ratio("fillers_matched", "fillers_pred"),
        "filler_recall": ratio("fillers_matched", "fillers_true"),
        "term_recall": ratio("terms_matched", "terms_true"),
        "mean_wpm": round(sum(wpms) / len(wpms), 1) if wpms else None,
    }


def run_experiment(name: str, aligned_dir: Path, labels_dir: Path, overrides: dict,
                   description: str = "", experiments_dir: Path = EXPERIMENTS_DIR) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", name):
        raise SystemExit("--name may only contain letters, numbers, - and _")
    cfg = dataclasses.replace(CONFIG, **overrides)
    run_id = f"{datetime.now().strftime('%Y-%m-%d_%H%M%S')}_{name}"
    run_dir = experiments_dir / run_id
    pred_dir = run_dir / "predictions"
    pred_dir.mkdir(parents=True)

    rows, refs, hyps = [], [], []
    labels = sorted(labels_dir.glob("*.labels.json"))
    if not labels:
        raise SystemExit(f"No *.labels.json in {labels_dir}")
    for label_path in labels:
        label = json.loads(label_path.read_text(encoding="utf-8"))
        aligned_path = aligned_dir / f"{label['clip']}.json"
        try:
            if not aligned_path.exists():
                raise FileNotFoundError(f"no WhisperX output at {aligned_path}")
            pred = predict_clip(aligned_path, cfg, pred_dir)
            rows.append(audio_eval.evaluate_clip(pred, label))
            refs.append(audio_eval.normalize(label.get("transcript", "")))
            hyps.append(audio_eval.normalize(pred["transcript"]))
        except Exception as e:  # keep going: one bad clip shouldn't hide the rest
            rows.append({"clip": label["clip"], "error": f"{type(e).__name__}: {e}"})
            print(f"  {label['clip']}: FAILED {e}")

    summary = summarize(rows, refs, hyps)
    asr_info_path = aligned_dir / "run_info.json"
    asr_info = json.loads(asr_info_path.read_text()) if asr_info_path.exists() else {}
    env, data = environment(), data_version(labels_dir)

    def dump(fname, obj):
        (run_dir / fname).write_text(json.dumps(obj, indent=2, default=str) + "\n", encoding="utf-8")

    dump("summary.json", {"run_id": run_id, "name": name, "description": description, **summary})
    dump("config.json", {"overrides": overrides, "resolved": config_to_dict(cfg)})
    dump("asr_run_info.json", asr_info)
    dump("environment.json", env)
    dump("data.json", data)

    cols = sorted({k for r in rows for k in r}, key=lambda k: (k != "clip", k))
    with open(run_dir / "per_clip.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)

    index = experiments_dir / "index.csv"
    new_file = not index.exists()
    with open(index, "a", newline="", encoding="utf-8") as f:
        # The index keeps a fixed set of columns so older rows stay aligned; newer metrics
        # (e.g. term_recall) are in each run's summary.json and in W&B.
        w = csv.DictWriter(f, fieldnames=INDEX_COLUMNS, extrasaction="ignore")
        if new_file:
            w.writeheader()
        w.writerow({
            "run_id": run_id, "name": name, "description": description,
            "aligned_dir": _rel(aligned_dir),
            "asr_model": asr_info.get("asr", {}).get("model"),
            "initial_prompt": bool(asr_info.get("asr", {}).get("initial_prompt")) if asr_info else None,
            "overrides": ";".join(f"{k}={v}" for k, v in overrides.items()),
            "dataset_version": dataset_version_label(data),
            "git_commit": (env["git_commit"] or "")[:8] + ("+dirty" if env["git_dirty"] else ""),
            **summary,
        })

    print(f"\n{run_id}")
    for k, v in summary.items():
        print(f"  {k:17} {v}")
    if any(d["dvc_file_uncommitted"] for d in data.get("datasets", [])):
        print("  WARNING: a .dvc file has uncommitted changes; commit it so this run's data is reproducible.")
    return run_dir


def list_experiments(experiments_dir: Path = EXPERIMENTS_DIR) -> None:
    index = experiments_dir / "index.csv"
    if not index.exists():
        print("No experiments yet.")
        return
    cols = ["run_id", "asr_model", "initial_prompt", "overrides", "dataset_version", "wer",
            "pause_precision", "pause_recall", "filler_precision", "filler_recall", "mean_wpm"]
    with open(index, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    print("| " + " | ".join(cols) + " |")
    print("|" + "---|" * len(cols))
    for r in rows:
        print("| " + " | ".join(r.get(c) or "-" for c in cols) + " |")


def sync_runs(run_ids: list[str], all_runs: bool, project: str,
              experiments_dir: Path = EXPERIMENTS_DIR) -> list[str]:
    """Upload saved runs to W&B (e.g. the MS2 baseline) without re-running them."""
    import wandb_log

    if all_runs:
        dirs = sorted(d for d in experiments_dir.iterdir() if (d / "summary.json").exists())
    else:
        dirs = [experiments_dir / r for r in run_ids]
    missing = [d.name for d in dirs if not (d / "summary.json").exists()]
    if missing:
        raise SystemExit(f"no saved run named: {', '.join(missing)} (see `experiments.py list`)")
    if not dirs:
        raise SystemExit("nothing to sync: give run ids or --all")
    urls = []
    for d in dirs:
        url = wandb_log.log_run(d, project=project)
        print(f"  {d.name} -> {url or '(offline)'}")
        urls.append(url or "")
    return urls


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="run one experiment")
    run.add_argument("--name", required=True)
    run.add_argument("--aligned-dir", type=Path, required=True)
    run.add_argument("--labels-dir", type=Path, required=True,
                     help="folder of CLIP.labels.json files")
    run.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                     help="override an AudioConfig value, e.g. --set pause_min_s=0.25")
    run.add_argument("--description", default="")
    run.add_argument("--wandb", action="store_true", help="also log this run to Weights & Biases")
    run.add_argument("--wandb-project", default=None, help="W&B project (default: $WANDB_PROJECT or grc-audio)")
    sub.add_parser("list", help="show all experiments as a table")
    sync = sub.add_parser("sync", help="upload saved runs to Weights & Biases")
    sync.add_argument("run_ids", nargs="*", help="run folder names in eval/experiments/")
    sync.add_argument("--all", action="store_true", help="upload every saved run")
    sync.add_argument("--wandb-project", default=None)
    args = ap.parse_args()

    if args.cmd == "run":
        run_dir = run_experiment(args.name, args.aligned_dir, args.labels_dir,
                                 parse_overrides(args.set), args.description)
        if args.wandb:
            import wandb_log
            url = wandb_log.log_run(run_dir, project=args.wandb_project or wandb_log.DEFAULT_PROJECT)
            print(f"  wandb             {url or '(offline)'}")
    elif args.cmd == "sync":
        import wandb_log
        sync_runs(args.run_ids, args.all, args.wandb_project or wandb_log.DEFAULT_PROJECT)
    else:
        list_experiments()


if __name__ == "__main__":
    main()
