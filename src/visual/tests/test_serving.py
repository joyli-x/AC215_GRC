"""Approved model inference must affect the response; bad releases must never silently deploy."""
import hashlib
import json
from pathlib import Path
import sys

import joblib
import numpy as np
import pandas as pd
import pytest
import sklearn
from fastapi.testclient import TestClient
from sklearn.tree import DecisionTreeClassifier

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import api  # noqa: E402
import serving  # noqa: E402


@pytest.fixture
def approved(tmp_path, monkeypatch):
    folder = tmp_path / "model"
    folder.mkdir()
    # For this controlled example, the model calls low eye openness off-camera;
    # the old head-angle-only rule calls every frame on-camera.
    model = DecisionTreeClassifier(random_state=0).fit(pd.DataFrame({"eye_open": [.1, .12, .3, .35]}), [0, 0, 1, 1])
    joblib.dump(model, folder / "model.joblib")
    (folder / "run_info.json").write_text(json.dumps({"run_name": "candidate", "config": {"features": ["eye_open"]},
                                                     "versions": {"scikit-learn": sklearn.__version__}}))
    (folder / "metrics.json").write_text("{}")
    release = {"status": "approved", "run_id": "tested-release", "model_dir": str(folder),
               "threshold": .5, "min_s": 2, "checks": [{"check": "gate", "passed": True}],
               "sha256": {name: hashlib.sha256((folder / name).read_bytes()).hexdigest()
                          for name in ("model.joblib", "metrics.json", "run_info.json")}}
    manifest = tmp_path / "release.json"
    manifest.write_text(json.dumps(release))
    monkeypatch.setenv("GAZE_SERVING_MODE", "model")
    monkeypatch.setenv("GAZE_MODEL_MANIFEST", str(manifest))
    monkeypatch.setattr(api, "_serving", None)
    monkeypatch.setenv("MOCK", "0")
    return manifest, release, folder


def inputs(folder):
    t = np.arange(40) * 100
    features = pd.DataFrame({"t_ms": t, "usable": True, "on_camera": 1., "yaw": 0., "pitch": 0., "roll": 0.,
                             "eye_open": .1})
    features.to_parquet(folder / "evaluate.parquet")
    pd.DataFrame({"t_ms": t, "face_present": False,
                  **{name: False for name in ("too_bright", "too_dim", "low_contrast", "uneven_light", "backlit", "hazy")}}
                 ).to_parquet(folder / "video_quality.parquet")


def test_approved_model_changes_the_returned_window_values(approved, tmp_path):
    inputs(tmp_path)
    server = serving.ModelServer()
    assert server.status()["ready"] and server.status()["version"] == "tested-release"
    result = server.apply({"session_id": "s1", "windows": [{"gaze_on_camera_ratio": 1.}]}, tmp_path)
    assert result["gaze_model"]["mode"] == "model"
    assert all(w["gaze_on_camera_ratio"] == 0 for w in result["windows"])
    assert (pd.read_parquet(tmp_path / "evaluate.parquet")["on_camera"] == 1).all()


@pytest.mark.parametrize("change", ["rejected", "bad-checksum", "missing-file", "missing-checks", "bad-threshold", "wrong-library"])
def test_invalid_release_blocks_readiness(approved, change):
    manifest, release, folder = approved
    if change == "rejected":
        release["status"] = "rejected"
    elif change == "bad-checksum":
        release["sha256"]["model.joblib"] = "0" * 64
    elif change == "missing-file":
        (folder / "model.joblib").unlink()
    elif change == "missing-checks":
        release["checks"] = []
    elif change == "bad-threshold":
        release["threshold"] = 4
    else:
        info = json.loads((folder / "run_info.json").read_text())
        info["versions"]["scikit-learn"] = "0.0"
        (folder / "run_info.json").write_text(json.dumps(info))
        release["sha256"]["run_info.json"] = hashlib.sha256((folder / "run_info.json").read_bytes()).hexdigest()
    manifest.write_text(json.dumps(release))
    assert not serving.ModelServer().status()["ready"]
    with TestClient(api.app) as client:
        assert client.get("/ready").status_code == 503
        assert client.get("/health").status_code == 200


def test_per_video_failure_returns_explicit_rule_fallback(approved, tmp_path):
    server = serving.ModelServer()
    baseline = {"session_id": "s", "windows": [{"gaze_on_camera_ratio": .8}]}
    result = server.apply(baseline, tmp_path)
    assert result["windows"] == baseline["windows"]
    assert result["gaze_model"]["mode"] == "rule" and "fell back" in result["gaze_model"]["error"]


def test_default_rule_and_invalid_mode(monkeypatch):
    monkeypatch.delenv("GAZE_SERVING_MODE", raising=False)
    assert serving.ModelServer().status()["ready"]
    monkeypatch.setenv("GAZE_SERVING_MODE", "typo")
    assert not serving.ModelServer().status()["ready"]


def test_http_response_uses_the_approved_model(approved, tmp_path, monkeypatch):
    video = tmp_path / "raw.webm"
    video.write_bytes(b"inference is controlled by the fixture")

    def processed(_video, **kwargs):
        folder = kwargs["out_dir"]
        folder.mkdir()
        inputs(folder)
        return {"session_id": kwargs["session_id"], "windows": [{"gaze_on_camera_ratio": 1.}]}

    monkeypatch.setattr(api.pipeline, "main", processed)
    with TestClient(api.app) as client:
        response = client.post("/analyze", json={"session_id": "active", "media_uri": str(video)})
        assert response.status_code == 200
        assert response.json()["gaze_model"]["version"] == "tested-release"
        assert response.json()["windows"][0]["gaze_on_camera_ratio"] == 0
