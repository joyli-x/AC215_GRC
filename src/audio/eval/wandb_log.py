"""Send one saved experiment run to Weights & Biases.

experiments.py already saves everything about a run in eval/experiments/{run_id}/.
This module reads that folder and logs it to W&B, so the same function works for
a run that just finished (`run --wandb`) and for older runs (`sync`).

Setup (once): `uv add --dev wandb`, then put WANDB_API_KEY in src/audio/.env
or run `wandb login`. Never commit the key.
"""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path

DEFAULT_PROJECT = os.environ.get("WANDB_PROJECT", "grc-audio")


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _numbers(d: dict) -> dict:
    """Keep only numeric values (W&B charts numbers; None means 'not measured')."""
    return {k: v for k, v in d.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}


def build_payload(run_dir: Path) -> dict:
    """Everything W&B needs, read from a saved run folder. Pure function, easy to test."""
    summary = _read_json(run_dir / "summary.json")
    config = _read_json(run_dir / "config.json")
    asr = _read_json(run_dir / "asr_run_info.json")
    data = _read_json(run_dir / "data.json")
    env = _read_json(run_dir / "environment.json")

    per_clip: list[dict] = []
    if (run_dir / "per_clip.csv").exists():
        with open(run_dir / "per_clip.csv", encoding="utf-8") as f:
            per_clip = list(csv.DictReader(f))

    asr_settings = asr.get("asr", {})
    clip_info = asr.get("clips", {})
    runtimes = [c["runtime_s"] for c in clip_info.values() if isinstance(c.get("runtime_s"), (int, float))]

    return {
        "run_id": summary.get("run_id", run_dir.name),
        "name": summary.get("name", run_dir.name),
        "notes": summary.get("description", ""),
        "config": {
            "asr_model": asr_settings.get("model"),
            "align_model": asr_settings.get("align_model"),
            "initial_prompt": asr_settings.get("initial_prompt"),
            "prompt_on": bool(asr_settings.get("initial_prompt")),
            "compute_type": asr_settings.get("compute_type"),
            "batch_size": asr_settings.get("batch_size"),
            "overrides": config.get("overrides", {}),
            "audio_config": config.get("resolved", {}),
            "dataset_versions": [f"{d.get('path')}@{(d.get('md5') or '')[:8]}"
                                 for d in data.get("datasets", [])],
            "git_commit": env.get("git_commit"),
            "git_dirty": env.get("git_dirty"),
            "versions": {**asr.get("versions", {}), **env.get("packages", {})},
        },
        "metrics": {
            **_numbers(summary),
            **({"mean_runtime_s_per_clip": round(sum(runtimes) / len(runtimes), 2)} if runtimes else {}),
            **({"peak_memory_mb": asr["peak_memory_mb"]} if isinstance(asr.get("peak_memory_mb"), (int, float)) else {}),
        },
        "per_clip": per_clip,
    }


def log_run(run_dir: Path, project: str = DEFAULT_PROJECT, entity: str | None = None,
            tags: list[str] | None = None) -> str | None:
    """Log one run folder to W&B. Returns the run URL (None in offline mode)."""
    try:
        import wandb
    except ImportError as e:
        raise SystemExit("wandb is not installed. In src/audio run: uv add --dev wandb") from e

    p = build_payload(run_dir)
    run = wandb.init(
        project=project,
        entity=entity or os.environ.get("WANDB_ENTITY"),
        name=p["run_id"],
        group=p["name"],
        job_type="audio-eval",
        notes=p["notes"],
        tags=tags or ["audio"],
        config=p["config"],
        reinit=True,
    )
    run.summary.update(p["metrics"])
    if p["per_clip"]:
        columns = list(p["per_clip"][0].keys())
        run.log({"per_clip": wandb.Table(columns=columns,
                                         data=[[r.get(c) for c in columns] for r in p["per_clip"]])})
    url = getattr(run, "url", None)
    run.finish()
    return url
