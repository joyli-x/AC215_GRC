"""Container entry points for the gaze pipeline (gaze_pipeline.py), one subcommand per step.

Every step reads and writes under one run folder, so the pipeline only passes that folder:

  <run_root>/table/gaze_frames_raw.csv    build-table
  <run_root>/runs/<config name>/          train (one per config)
  <run_root>/gate/decision.json           gate
  <registry>/CANDIDATE.json               gate, only if a model passes

Inputs (uploaded with the runbook's "upload pipeline inputs" step):

  <inputs>/labels/<person>_gaze_labels.json
  <inputs>/frames/<clip>/evaluate.parquet

On Vertex AI the paths are /gcs/<bucket>/..., Cloud Storage mounted as files. Locally, any folder:

  uv run python gaze_tasks.py build-table --inputs /tmp/gaze_inputs --run-root /tmp/gaze_run
  uv run python gaze_tasks.py train --run-root /tmp/gaze_run --config configs/gaze.yaml
  uv run python gaze_tasks.py gate --run-root /tmp/gaze_run --configs configs/gaze.yaml --registry /tmp/gaze_registry
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path

import yaml

import gate
import make_gaze_table
import train
import release


def log(stage: str, **fields) -> None:
    print(json.dumps({"severity": fields.pop("severity", "INFO"), "service": "gaze-pipeline",
                      "stage": stage, **fields}, default=str), flush=True)


def table_path(run_root: Path, calibrated: bool) -> Path:
    return run_root / "table" / ("gaze_frames.csv" if calibrated else "gaze_frames_raw.csv")


def build_table(inputs: Path, run_root: Path, calibrate: bool, trim: float) -> Path:
    label_files = sorted((inputs / "labels").glob("*_gaze_labels.json"))
    frame_files = {p.parent.name: p for p in sorted((inputs / "frames").glob("*/evaluate.parquet"))}
    if not label_files or not frame_files:
        raise SystemExit(f"no inputs under {inputs}: expected labels/*_gaze_labels.json and frames/*/evaluate.parquet")
    table = make_gaze_table.build(frame_files, make_gaze_table.load_labels(label_files), trim, calibrate)
    out = table_path(run_root, calibrate)
    out.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(out, index=False)
    digest = hashlib.sha256(out.read_bytes()).hexdigest()[:12]
    info = {"rows": len(table), "people": sorted(table["person"].unique()), "clips": len(frame_files),
            "label_files": [p.name for p in label_files], "calibrated": calibrate, "trim_s": trim,
            "sha256": digest, "on_camera_share": round(float(table["on_camera_label"].mean()), 3)}
    (out.parent / f"{out.stem}.info.json").write_text(json.dumps(info, indent=2) + "\n")
    log("build_table", status="ok", **info)
    return out


def wandb_mode() -> str:
    """'auto' if the W&B key is reachable, else 'off' with a warning: a missing secret permission
    shouldn't fail the whole pipeline (the results are still saved to the run folder)."""
    try:
        return "auto" if train.wandb_key_available() else "off"
    except Exception as e:                                   # e.g. no secretAccessor on wandb-api-key
        log("train", severity="WARNING", status="wandb_off", error=f"{type(e).__name__}: {e}")
        return "off"


def train_one(run_root: Path, config: Path) -> Path:
    cfg = yaml.safe_load(config.read_text())
    calibrated = any(c.startswith("rel_") for c in cfg["features"])
    data = table_path(run_root, calibrated)
    if not data.exists():
        raise SystemExit(f"{config.name} needs {data}; build the {'calibrated' if calibrated else 'raw'} table first")
    out = run_root / "runs" / config.stem
    # Scratch on local disk, not under run_root (the bucket on Vertex): it holds a copy of errors.csv,
    # whose rows are single frames, and only runs/<config>/ is covered by the withdrawal steps.
    with tempfile.TemporaryDirectory() as workdir:
        result = train.run(cfg, str(data), str(out), use_wandb=wandb_mode(), workdir=Path(workdir))
    cv = result["metrics"].get("cv") or {}
    log("train", status="ok", config=config.name, output=str(out), wandb=result.get("wandb_url"),
        balanced_accuracy_mean=(cv.get("model") or {}).get("balanced_accuracy_mean"),
        held_out=((cv.get("operating_point") or {}).get("held_out_choice") or {}).get("recall"))
    return out


def run_gate(run_root: Path, configs: list[Path], rules: Path, registry: Path | None) -> dict:
    decision = gate.decide([run_root / "runs" / c.stem for c in configs], yaml.safe_load(rules.read_text()))
    out = run_root / "gate"
    out.mkdir(parents=True, exist_ok=True)
    (out / "decision.json").write_text(json.dumps(decision, indent=2, default=str) + "\n")
    gate.print_decision(decision)
    dest = gate.register(decision, registry) if registry else None
    manifest = release.make_release(decision, dest, run_root, os.environ.get("GIT_COMMIT", ""))
    (run_root / "release.json").write_text(json.dumps(manifest, indent=2) + "\n")
    log("promotion_gate", status="ok", promoted=decision["promoted"], registered=str(dest) if dest else None,
        passed=[c.get("run_name") for c in decision["candidates"] if c["passed"]])
    return decision


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="task", required=True)
    b = sub.add_parser("build-table")
    b.add_argument("--inputs", type=Path, required=True)
    b.add_argument("--run-root", type=Path, required=True)
    b.add_argument("--calibrate", default="false", help="true/false")
    b.add_argument("--trim", type=float, default=0.75)
    t = sub.add_parser("train")
    t.add_argument("--run-root", type=Path, required=True)
    t.add_argument("--config", type=Path, required=True)
    g = sub.add_parser("gate")
    g.add_argument("--run-root", type=Path, required=True)
    g.add_argument("--configs", type=Path, nargs="+", required=True)
    g.add_argument("--rules", type=Path, default=Path("configs/promotion.yaml"))
    g.add_argument("--registry", type=Path)
    args = ap.parse_args(argv)
    os.chdir(Path(__file__).resolve().parent)               # configs/ paths resolve inside the image too

    if args.task == "build-table":
        build_table(args.inputs, args.run_root, str(args.calibrate).lower() == "true", args.trim)
    elif args.task == "train":
        train_one(args.run_root, args.config)
    else:
        run_gate(args.run_root, args.configs, args.rules, args.registry)


if __name__ == "__main__":
    main()
