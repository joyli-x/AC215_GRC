"""Tests for train.py and make_gaze_table.py. No cloud, no W&B account needed."""
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import make_gaze_table  # noqa: E402
import train  # noqa: E402


def demo_cfg():
    return yaml.safe_load((ROOT / "configs" / "demo.yaml").read_text())


# ---------------------------------------------------------------- train.py

def test_demo_run_writes_model_metrics_and_info(tmp_path):
    out = tmp_path / "out"
    result = train.run(demo_cfg(), "demo", str(out), use_wandb="off", workdir=tmp_path / "w")
    assert {p.name for p in out.iterdir()} == {"model.joblib", "metrics.json", "run_info.json", "errors.csv"}
    m = json.loads((out / "metrics.json").read_text())
    assert {"model", "baseline"} <= set(m)  # plus confusion, per_person, per_target, cv
    assert {"accuracy", "precision", "recall", "f1", "roc_auc"} <= set(m["model"])
    assert m["model"]["accuracy"] > 0.8                      # synthetic data is learnable
    assert result["info"]["data_sha256"] and result["info"]["n_test"] > 0


def test_split_holds_out_whole_people():
    df = train.prepare(train.demo_data(), demo_cfg())
    tr, te, desc = train.split(df, demo_cfg())
    assert set(tr["person"]).isdisjoint(set(te["person"]))
    assert desc.startswith("held-out person")


def test_explicit_test_groups():
    cfg = {**demo_cfg(), "test_groups": ["p0"]}
    tr, te, _ = train.split(train.prepare(train.demo_data(), cfg), cfg)
    assert set(te["person"]) == {"p0"} and "p0" not in set(tr["person"])


def test_baseline_threshold_rule():
    df = pd.DataFrame({"gaze_yaw_err": [0, 11.9, 12.1, -5], "gaze_pitch_err": [0, 0, 0, -16]})
    pred = train.baseline_predict(df, demo_cfg())
    assert pred.tolist() == [1, 1, 0, 0]


def test_filter_and_missing_columns(tmp_path):
    df = train.demo_data()
    df.loc[:10, "usable"] = False
    cfg = {**demo_cfg(), "filter": {"usable": True}}
    assert len(train.prepare(df, cfg)) == len(df) - 11
    with pytest.raises(SystemExit, match="columns missing"):
        train.prepare(df.drop(columns=["eye_yaw"]), cfg)


def test_one_class_training_data_fails_clearly(tmp_path):
    df = train.demo_data()
    df["on_camera_label"] = 1
    path = tmp_path / "one_class.csv"
    df.to_csv(path, index=False)
    with pytest.raises(SystemExit, match="only one class"):
        train.run(demo_cfg(), str(path), str(tmp_path / "o"), use_wandb="off", workdir=tmp_path / "w")


def test_random_forest_option(tmp_path):
    cfg = {**demo_cfg(), "model": {"type": "random_forest", "params": {"n_estimators": 20}}}
    r = train.run(cfg, "demo", str(tmp_path / "o"), use_wandb="off", workdir=tmp_path / "w")
    assert r["metrics"]["model"]["accuracy"] > 0.8


def test_gaze_config_is_valid():
    cfg = yaml.safe_load((ROOT / "configs" / "gaze.yaml").read_text())
    assert cfg["label"] == "on_camera_label" and cfg["group"] == "person"
    assert cfg["baseline"]["rules"] == {"gaze_yaw_err": 12.0, "gaze_pitch_err": 15.0}


def test_wandb_offline_run_logs_metrics_and_model(tmp_path, monkeypatch):
    pytest.importorskip("wandb")
    monkeypatch.setenv("WANDB_MODE", "offline")
    monkeypatch.setenv("WANDB_DIR", str(tmp_path))
    monkeypatch.setenv("WANDB_SILENT", "true")
    train.run(demo_cfg(), "demo", str(tmp_path / "o"), use_wandb="auto", workdir=tmp_path / "w")
    assert list((tmp_path / "wandb").glob("offline-run-*"))


def test_wandb_auto_skips_without_key(tmp_path, monkeypatch):
    for var in ("WANDB_API_KEY", "WANDB_SECRET", "WANDB_MODE"):
        monkeypatch.delenv(var, raising=False)
    r = train.run(demo_cfg(), "demo", str(tmp_path / "o"), use_wandb="auto", workdir=tmp_path / "w")
    assert r["wandb_url"] is None


# ---------------------------------------------------------------- make_gaze_table.py

def fake_frames(n=200, fps=10):
    t_ms = (np.arange(n) * 1000 / fps).astype(int)
    rng = np.random.default_rng(0)
    return pd.DataFrame({"t_ms": t_ms, "usable": True, "yaw": rng.normal(0, 5, n),
                         "pitch": rng.normal(0, 5, n), "eye_yaw": 0.0, "eye_pitch": 0.0,
                         "gaze_yaw_err": rng.normal(0, 5, n), "gaze_pitch_err": rng.normal(0, 5, n),
                         "face_cx": 0.5, "face_cy": 0.45})


def test_frames_inside_looks_get_labels_and_trim(tmp_path):
    looks = pd.DataFrame([["c1", "ann", 0.0, 5.0, "camera", 1], ["c1", "ann", 5.0, 10.0, "corner", 0]],
                         columns=make_gaze_table.LABEL_COLUMNS)
    out = make_gaze_table.label_frames(fake_frames(), looks, trim_s=0.5)
    assert out["t_s"].between(0.5, 4.5).sum() + out["t_s"].between(5.5, 9.5).sum() == len(out)
    assert set(out["on_camera_label"]) == {0, 1} and set(out["person"]) == {"ann"}
    assert (out["t_s"] >= 10).sum() == 0            # unlabelled time is dropped


def test_build_and_train_end_to_end(tmp_path):
    frames, labels = {}, []
    for i, person in enumerate(["ann", "bo", "cy", "di"]):
        clip = f"{person}_1"
        path = tmp_path / f"{clip}.parquet"
        df = fake_frames()
        df.loc[df["t_ms"] >= 5000, "gaze_yaw_err"] += 30     # looking away in the second half
        df.to_parquet(path)
        frames[clip] = path
        labels += [[clip, person, 0.0, 5.0, "camera", 1], [clip, person, 5.0, 10.0, "corner", 0]]
    table = make_gaze_table.build(frames, pd.DataFrame(labels, columns=make_gaze_table.LABEL_COLUMNS))
    data = tmp_path / "gaze_frames.csv"
    table.to_csv(data, index=False)
    cfg = yaml.safe_load((ROOT / "configs" / "gaze.yaml").read_text())
    r = train.run(cfg, str(data), str(tmp_path / "o"), use_wandb="off", workdir=tmp_path / "w")
    assert r["metrics"]["model"]["accuracy"] > 0.8 and "baseline" in r["metrics"]


def test_unknown_clip_in_labels_fails_clearly(tmp_path):
    labels = pd.DataFrame([["ghost", "x", 0, 1, "camera", 1]], columns=make_gaze_table.LABEL_COLUMNS)
    with pytest.raises(SystemExit, match="no --frames file"):
        make_gaze_table.build({}, labels)


def test_example_labels_file_has_the_right_columns():
    df = pd.read_csv(ROOT / "configs" / "gaze_labels.example.csv")
    assert list(df.columns) == make_gaze_table.LABEL_COLUMNS


# ---------------------------------------------------------------- submit.sh

def test_submit_dry_run_writes_job_config(tmp_path):
    env = {**os.environ, "PROJECT": "proj", "BUCKET": "bkt", "REPO": "grc",
           "SA": "training@proj.iam.gserviceaccount.com", "DRY_RUN": "1", "ALLOW_DIRTY": "1"}
    res = subprocess.run(["bash", "submit.sh", "configs/gaze.yaml", "gs://bkt/training/gaze/x.csv"],
                         cwd=ROOT, env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    job = yaml.safe_load((ROOT / "job.generated.yaml").read_text())
    (ROOT / "job.generated.yaml").unlink()
    spec = job["workerPoolSpecs"][0]
    assert spec["containerSpec"]["imageUri"].startswith("us-central1-docker.pkg.dev/proj/grc/grc-training:")
    assert spec["containerSpec"]["args"] == ["--config", "configs/gaze.yaml", "--data", "gs://bkt/training/gaze/x.csv"]
    assert job["serviceAccount"] == "training@proj.iam.gserviceaccount.com"
    assert job["baseOutputDirectory"]["outputUriPrefix"].startswith("gs://bkt/training/gaze/runs/")
    env_vars = {e["name"]: e["value"] for e in spec["containerSpec"]["env"]}
    assert env_vars["WANDB_SECRET"] == "projects/proj/secrets/wandb-api-key/versions/latest"
