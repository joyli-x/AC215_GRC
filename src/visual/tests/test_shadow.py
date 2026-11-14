"""Shadow mode and the HTTP API. No video or MediaPipe needed: pipeline.main is replaced with a
fake that writes an evaluate.parquet, and the shadow model is a tiny model in the same format the
training pipeline saves (model.joblib + run_info.json + metrics.json)."""
import json
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import api  # noqa: E402
import pipeline  # noqa: E402
import shadow  # noqa: E402

FEATURES = ["gaze_yaw_err", "gaze_pitch_err", "eye_open", "abs_gaze_yaw_err"]


def fake_frames(seconds=30, fps=10):
    """Camera 0-10 s, reading notes 10-18 s (looks like eye contact to the rule), camera after."""
    t = np.arange(0, seconds, 1 / fps)
    notes = (t >= 10) & (t < 18)
    rng = np.random.default_rng(0)
    df = pd.DataFrame({"t_ms": (t * 1000).astype(int), "usable": True,
                       "gaze_yaw_err": rng.normal(0, 2, len(t)), "gaze_pitch_err": rng.normal(0, 2, len(t)) - 4 * notes,
                       "eye_open": np.where(notes, 0.10, 0.31) + rng.normal(0, 0.01, len(t)),
                       "yaw": 0.0, "pitch": 0.0})
    df["on_camera"] = ((df.gaze_yaw_err.abs() <= 12) & (df.gaze_pitch_err.abs() <= 15)).astype(float)
    return df


@pytest.fixture
def model_dir(tmp_path):
    rng = np.random.default_rng(1)
    eye = np.r_[rng.normal(0.31, 0.02, 200), rng.normal(0.10, 0.02, 200)]
    X = pd.DataFrame({"gaze_yaw_err": rng.normal(0, 2, 400), "gaze_pitch_err": rng.normal(0, 2, 400),
                      "eye_open": eye})
    X["abs_gaze_yaw_err"] = X["gaze_yaw_err"].abs()
    y = np.r_[np.ones(200), np.zeros(200)].astype(int)
    d = tmp_path / "model"
    d.mkdir()
    joblib.dump(make_pipeline(StandardScaler(), LogisticRegression()).fit(X[FEATURES], y), d / "model.joblib")
    (d / "run_info.json").write_text(json.dumps({"run_name": "gaze-test-1",
                                                 "config": {"features": FEATURES, "abs_features": ["gaze_yaw_err"]}}))
    (d / "metrics.json").write_text(json.dumps({"cv": {"operating_point": {"chosen": {"threshold": 0.4, "min_s": 2.0}}}}))
    return d


@pytest.fixture
def client(monkeypatch, tmp_path):
    seen = []

    def fake_main(video, start=None, force_all=False, out_dir=None, session_id=None, log=None):
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        fake_frames().to_parquet(out / pipeline.FILES["v2"])
        if log:
            log("v2", "ok", 5, None)
        seen.append(out)
        return {"session_id": session_id, "windows": [{"start": 0, "end": 30}], "quality_flags": ["ok"]}

    monkeypatch.setattr(pipeline, "main", fake_main)
    video = tmp_path / "raw.webm"
    video.write_bytes(b"not really a video")

    def make(env=None):
        for k in ("GAZE_SHADOW_MODEL", "GAZE_SHADOW_THRESHOLD", "GAZE_SHADOW_MIN_S"):
            monkeypatch.delenv(k, raising=False)
        for k, v in (env or {}).items():
            monkeypatch.setenv(k, v)
        api._shadow.update({"model": None, "error": None, "loaded": False, "tried_at": 0.0})
        return TestClient(api.app), video, seen
    return make


def logs(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]


# ---------------------------------------------------------------- events (same cases as train.py)

def frames_at(fps, pattern):
    t, off, now = [], [], 0.0
    for secs, is_off in pattern:
        n = int(round(secs * fps))
        t += [now + i / fps for i in range(n)]
        off += [is_off] * n
        now += n / fps
    return np.array(t), np.array(off)


def test_events_ignore_glances_and_single_frames_like_training():
    t, off = frames_at(10, [(3, False), (1.0, True), (3, False), (3.0, True), (2, False)])
    assert len(shadow.find_events(t, off, 2.0, 0.5, 1.0)) == 1
    t, off = frames_at(10, [(1.5, True), (0.1, False), (1.5, True)])
    assert len(shadow.find_events(t, off, 2.0, 0.5, 1.0)) == 1
    t = np.arange(0, 10, 0.1)
    assert shadow.find_events(t, np.arange(len(t)) % 5 == 0, 2.0, 0.5, 1.0) == []


# ---------------------------------------------------------------- API

def test_response_is_the_rule_result_with_the_request_session_id(client):
    c, video, _ = client()
    r = c.post("/analyze", json={"session_id": "s1", "media_uri": str(video)})
    assert r.status_code == 200 and r.json()["session_id"] == "s1" and "shadow" not in r.json()


def test_old_media_path_field_still_works_and_missing_video_is_422(client):
    c, video, _ = client()
    assert c.post("/analyze", json={"session_id": "s1", "media_path": str(video)}).status_code == 200
    assert c.post("/analyze", json={"session_id": "s1", "media_uri": "/nope.webm"}).status_code == 422
    assert c.post("/analyze", json={"session_id": "s1"}).status_code == 422


def test_each_request_gets_its_own_folder_which_is_removed(client):
    c, video, seen = client()
    for sid in ("a", "b"):
        c.post("/analyze", json={"session_id": sid, "media_uri": str(video)})
    assert seen[0] != seen[1] and not seen[0].exists() and not seen[1].exists()


def test_shadow_off_without_the_setting(client, capsys):
    c, video, _ = client()
    assert c.get("/health").json()["shadow_model"] is None
    c.post("/analyze", json={"session_id": "s1", "media_uri": str(video)})
    assert not [l for l in logs(capsys) if l["stage"] == "shadow"]


def test_shadow_logs_model_vs_rule_without_changing_the_response(client, model_dir, capsys):
    c, video, _ = client({"GAZE_SHADOW_MODEL": str(model_dir)})
    assert c.get("/health").json()["shadow_model"] == "gaze-test-1"
    r = c.post("/analyze", json={"session_id": "s1", "media_uri": str(video)})
    assert r.status_code == 200 and "shadow" not in r.json()
    line = next(l for l in logs(capsys) if l["stage"] == "shadow")
    assert line["status"] == "ok" and line["session_id"] == "s1" and line["model_version"] == "gaze-test-1"
    assert line["threshold"] == 0.4                          # the gate's operating point
    assert line["rule_events"] == 0 and line["model_events"] == 1 and line["model_only_events"] == 1
    assert {"eye_open", "gaze_yaw_err"} <= set(line["features"])


def test_candidate_pointer_is_followed_and_env_overrides_the_threshold(client, model_dir, tmp_path, capsys):
    pointer = tmp_path / "CANDIDATE.json"
    pointer.write_text(json.dumps({"model_dir": str(model_dir), "threshold": 0.3, "min_s": 3.0}))
    c, video, _ = client({"GAZE_SHADOW_MODEL": str(pointer), "GAZE_SHADOW_THRESHOLD": "0.2"})
    c.post("/analyze", json={"session_id": "s1", "media_uri": str(video)})
    line = next(l for l in logs(capsys) if l["stage"] == "shadow")
    assert line["threshold"] == 0.2 and line["min_event_s"] == 3.0


def test_broken_shadow_model_never_breaks_the_service(client, tmp_path, capsys):
    c, video, _ = client({"GAZE_SHADOW_MODEL": str(tmp_path / "missing")})
    health = c.get("/health").json()
    assert health["ok"] and health["shadow_model"] is None and health["shadow_error"]
    assert c.post("/analyze", json={"session_id": "s1", "media_uri": str(video)}).status_code == 200


def test_every_stage_logs_a_json_line(client, capsys):
    c, video, _ = client()
    c.post("/analyze", json={"session_id": "s9", "media_uri": str(video)})
    lines = [l for l in logs(capsys) if l["session_id"] == "s9"]
    assert {"fetch", "v2", "request"} <= {l["stage"] for l in lines}
    assert all({"service", "stage", "duration_ms", "status", "error", "severity"} <= set(l) for l in lines)


# ---------------------------------------------------------------- keeping features (consent)

def test_features_are_kept_only_when_asked(client):
    c, video, _ = client()
    c.post("/analyze", json={"session_id": "s1", "media_uri": str(video)})
    assert not (video.parent / "raw_evaluate.parquet").exists()
    c.post("/analyze", json={"session_id": "s1", "media_uri": str(video), "keep_features": True})
    kept = video.parent / "raw_evaluate.parquet"
    assert kept.exists() and {"t_ms", "on_camera"} <= set(pd.read_parquet(kept).columns)


def test_failed_shadow_load_is_retried_later(client, model_dir, monkeypatch, tmp_path):
    c, video, _ = client({"GAZE_SHADOW_MODEL": str(tmp_path / "not_yet")})
    assert c.get("/health").json()["shadow_error"]                       # e.g. permission not propagated
    monkeypatch.setenv("GAZE_SHADOW_MODEL", str(model_dir))               # now it would work
    assert c.get("/health").json()["shadow_model"] is None                # not retried within the window
    monkeypatch.setattr(api, "SHADOW_RETRY_S", 0)
    assert c.get("/health").json()["shadow_model"] == "gaze-test-1"       # retried after it
