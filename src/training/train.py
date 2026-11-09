"""Train a small tabular classifier, compare it with a rule-based baseline, log to W&B.

One script for every training run in this project, driven by a YAML config
(configs/gaze.yaml is the gaze classifier). It runs the same way on a laptop and
as a Vertex AI custom job:

    uv run python train.py --config configs/demo.yaml            # synthetic data, no cloud
    uv run python train.py --config configs/gaze.yaml \\
        --data gs://BUCKET/training/gaze/gaze_frames.csv \\
        --output-dir gs://BUCKET/training/gaze/runs/manual-1

What a run produces (in --output-dir, local or gs://):
    model.joblib     the fitted scikit-learn pipeline
    metrics.json     model and baseline metrics on the held-out test set
    run_info.json    resolved config, data hash, row counts, git commit, versions

W&B: logged when WANDB_API_KEY is set, or WANDB_SECRET names a Secret Manager
secret holding it (used on Vertex AI, so the key never sits in the job config).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import yaml
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score, roc_auc_score
from sklearn.model_selection import GroupShuffleSplit, train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

MODELS = {"logistic_regression": LogisticRegression, "random_forest": RandomForestClassifier}


# ---------------------------------------------------------------- cloud storage

def _split_gs(uri: str) -> tuple[str, str]:
    bucket, _, blob = uri[len("gs://"):].partition("/")
    return bucket, blob


def fetch(uri: str, workdir: Path) -> Path:
    """Local path as-is; gs:// is downloaded into workdir first."""
    if not uri.startswith("gs://"):
        return Path(uri)
    from google.cloud import storage

    bucket, blob = _split_gs(uri)
    dest = workdir / Path(blob).name
    storage.Client().bucket(bucket).blob(blob).download_to_filename(str(dest))
    return dest


def publish(local_dir: Path, uri: str) -> None:
    """Copy every file in local_dir to uri (a folder: local path or gs://)."""
    if not uri.startswith("gs://"):
        dest = Path(uri)
        dest.mkdir(parents=True, exist_ok=True)
        for f in local_dir.iterdir():
            shutil.copy2(f, dest / f.name)
        return
    from google.cloud import storage

    bucket_name, prefix = _split_gs(uri)
    bucket = storage.Client().bucket(bucket_name)
    for f in local_dir.iterdir():
        bucket.blob(f"{prefix.rstrip('/')}/{f.name}").upload_from_filename(str(f))


# ---------------------------------------------------------------- data

def load_table(path: Path) -> pd.DataFrame:
    return pd.read_parquet(path) if path.suffix == ".parquet" else pd.read_csv(path)


def sha256_short(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:12]


def demo_data(n_people: int = 6, frames_per_person: int = 400, seed: int = 0) -> pd.DataFrame:
    """Synthetic gaze-like frames, to prove the training path before real data exists."""
    rng = np.random.default_rng(seed)
    rows = []
    for p in range(n_people):
        bias_yaw, bias_pitch = rng.normal(0, 4, 2)          # each person's camera offset
        for _ in range(frames_per_person):
            looking = rng.random() < 0.5
            yaw_err = rng.normal(bias_yaw, 5) if looking else rng.choice([-1, 1]) * rng.uniform(15, 40)
            pitch_err = rng.normal(bias_pitch, 6) if looking else rng.normal(-20, 10)
            rows.append(dict(person=f"p{p}", gaze_yaw_err=yaw_err, gaze_pitch_err=pitch_err,
                             yaw=yaw_err * 0.6 + rng.normal(0, 3), pitch=pitch_err * 0.5 + rng.normal(0, 3),
                             eye_yaw=yaw_err * 0.4, eye_pitch=pitch_err * 0.5,
                             face_cx=rng.uniform(0.35, 0.65), face_cy=rng.uniform(0.3, 0.6),
                             usable=True, on_camera_label=int(looking)))
    return pd.DataFrame(rows)


def prepare(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    for col, value in (cfg.get("filter") or {}).items():
        df = df[df[col] == value]
    needed = list(cfg["features"]) + [cfg["label"]]
    missing = [c for c in needed if c not in df.columns]
    if missing:
        raise SystemExit(f"columns missing from the data: {missing}")
    return df.dropna(subset=needed).reset_index(drop=True)


def split(df: pd.DataFrame, cfg: dict) -> tuple[pd.DataFrame, pd.DataFrame, str]:
    """Hold out whole people when a group column exists (frames of one person are near-duplicates)."""
    seed, test_size, group = cfg.get("seed", 42), cfg.get("test_size", 0.25), cfg.get("group")
    if group and group in df.columns and df[group].nunique() >= 2:
        if cfg.get("test_groups"):
            test_mask = df[group].isin(cfg["test_groups"])
            return df[~test_mask], df[test_mask], f"held-out {group}: {sorted(cfg['test_groups'])}"
        gss = GroupShuffleSplit(n_splits=1, test_size=test_size, random_state=seed)
        train_idx, test_idx = next(gss.split(df, groups=df[group]))
        held = sorted(df.iloc[test_idx][group].unique().tolist())
        return df.iloc[train_idx], df.iloc[test_idx], f"held-out {group}: {held}"
    train, test = train_test_split(df, test_size=test_size, random_state=seed,
                                   stratify=df[cfg["label"]])
    return train, test, "random frame split (no group column)"


# ---------------------------------------------------------------- model + metrics

def build_model(cfg: dict):
    spec = cfg.get("model", {"type": "logistic_regression"})
    cls = MODELS.get(spec["type"])
    if cls is None:
        raise SystemExit(f"unknown model type {spec['type']!r}; choose from {sorted(MODELS)}")
    params = {"random_state": cfg.get("seed", 42), **(spec.get("params") or {})}
    return make_pipeline(StandardScaler(), cls(**params))


def score(y_true, y_pred, y_prob=None) -> dict:
    m = {
        "accuracy": accuracy_score(y_true, y_pred),
        "precision": precision_score(y_true, y_pred, zero_division=0),
        "recall": recall_score(y_true, y_pred, zero_division=0),
        "f1": f1_score(y_true, y_pred, zero_division=0),
    }
    if y_prob is not None and len(set(y_true)) == 2:
        m["roc_auc"] = roc_auc_score(y_true, y_prob)
    return {k: round(float(v), 4) for k, v in m.items()}


def baseline_predict(df: pd.DataFrame, cfg: dict):
    """The rule the model is trying to beat, e.g. |gaze_yaw_err| <= 12 and |gaze_pitch_err| <= 15."""
    spec = cfg.get("baseline")
    if not spec:
        return None
    if spec.get("type") != "threshold":
        raise SystemExit("only baseline type 'threshold' is supported")
    ok = np.ones(len(df), dtype=bool)
    for col, limit in spec["rules"].items():
        ok &= np.abs(df[col].to_numpy(dtype=float)) <= float(limit)
    return ok.astype(int)


def versions() -> dict:
    out = {"python": platform.python_version()}
    for pkg in ("scikit-learn", "pandas", "numpy", "wandb"):
        try:
            out[pkg] = metadata.version(pkg)
        except metadata.PackageNotFoundError:
            out[pkg] = None
    return out


# ---------------------------------------------------------------- W&B

def wandb_key_available() -> bool:
    """WANDB_API_KEY directly, or fetched from Secret Manager when WANDB_SECRET is set."""
    if os.environ.get("WANDB_API_KEY") or os.environ.get("WANDB_MODE") == "offline":
        return True
    secret = os.environ.get("WANDB_SECRET")
    if not secret:
        return False
    from google.cloud import secretmanager

    payload = secretmanager.SecretManagerServiceClient().access_secret_version(name=secret).payload
    os.environ["WANDB_API_KEY"] = payload.data.decode("utf-8").strip()
    return True


def log_to_wandb(cfg: dict, info: dict, metrics: dict, model_dir: Path) -> str | None:
    import wandb

    wb = cfg.get("wandb") or {}
    run = wandb.init(project=wb.get("project", "grc-training"), entity=os.environ.get("WANDB_ENTITY"),
                     name=info["run_name"], job_type="train", tags=wb.get("tags", []),
                     config={**cfg, "data_sha256": info["data_sha256"], "n_train": info["n_train"],
                             "n_test": info["n_test"], "split": info["split"],
                             "git_commit": info["git_commit"], "versions": info["versions"]})
    run.summary.update({f"model/{k}": v for k, v in metrics["model"].items()})
    if metrics.get("baseline"):
        run.summary.update({f"baseline/{k}": v for k, v in metrics["baseline"].items()})
    artifact = wandb.Artifact(name=cfg.get("name", "model").replace(" ", "-"), type="model")
    artifact.add_file(str(model_dir / "model.joblib"))
    artifact.add_file(str(model_dir / "metrics.json"))
    run.log_artifact(artifact)
    url = getattr(run, "url", None)
    run.finish()
    return url


# ---------------------------------------------------------------- main

def run(cfg: dict, data_uri: str, output_uri: str, use_wandb: str = "auto", workdir: Path | None = None) -> dict:
    workdir = workdir or Path(tempfile.mkdtemp())
    workdir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    run_name = f"{cfg.get('name', 'model')}-{stamp}"

    if data_uri == "demo":
        data_path = workdir / "demo.csv"
        demo_data(seed=cfg.get("seed", 42)).to_csv(data_path, index=False)
    else:
        data_path = fetch(data_uri, workdir)
    df = prepare(load_table(data_path), cfg)
    train, test, split_desc = split(df, cfg)
    if train[cfg["label"]].nunique() < 2:
        raise SystemExit("the training split has only one class; record more varied data")

    features, label = list(cfg["features"]), cfg["label"]
    model = build_model(cfg).fit(train[features], train[label])
    y_prob = model.predict_proba(test[features])[:, 1]
    metrics = {"model": score(test[label], model.predict(test[features]), y_prob)}
    base = baseline_predict(test, cfg)
    if base is not None:
        metrics["baseline"] = score(test[label], base)

    info = {"run_name": run_name, "data": data_uri, "data_sha256": sha256_short(data_path),
            "n_rows": len(df), "n_train": len(train), "n_test": len(test), "split": split_desc,
            "class_balance": round(float(df[label].mean()), 3),
            "git_commit": os.environ.get("GIT_COMMIT"), "versions": versions(), "config": cfg,
            "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}

    out = workdir / "out"
    out.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, out / "model.joblib")
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2))
    (out / "run_info.json").write_text(json.dumps(info, indent=2, default=str))

    url = None
    if use_wandb == "on" or (use_wandb == "auto" and wandb_key_available()):
        url = log_to_wandb(cfg, info, metrics, out)
    publish(out, output_uri)

    print(json.dumps({"run": run_name, "split": split_desc, **metrics, "wandb": url,
                      "output": output_uri}, indent=2))
    return {"metrics": metrics, "info": info, "wandb_url": url}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, required=True)
    ap.add_argument("--data", help="override the config's data (local path, gs://, or 'demo')")
    ap.add_argument("--output-dir", help="where to save the model; default $AIP_MODEL_DIR or ./outputs/<name>")
    ap.add_argument("--wandb", choices=["auto", "on", "off"], default="auto",
                    help="auto = log when a W&B key is available")
    args = ap.parse_args(argv)

    cfg = yaml.safe_load(args.config.read_text())
    data_uri = args.data or cfg.get("data")
    if not data_uri:
        raise SystemExit("no data: set `data` in the config or pass --data")
    output_uri = (args.output_dir or os.environ.get("AIP_MODEL_DIR")
                  or str(Path("outputs") / cfg.get("name", "model")))
    run(cfg, data_uri, output_uri, args.wandb)


if __name__ == "__main__":
    main(sys.argv[1:])
