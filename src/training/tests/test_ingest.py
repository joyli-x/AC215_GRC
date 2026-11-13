"""ingest_sessions.py: only consented, complete, good-quality sessions become training data, in a
layout the pipeline's build-table step reads directly."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import gaze_tasks  # noqa: E402
import ingest_sessions as ing  # noqa: E402

STEPS = [("camera", 1.0, 11.0), ("screen_script", 12.0, 27.0), ("top_left", 28.0, 33.0),
         ("top_right", 34.0, 39.0), ("camera", 40.0, 50.0)]
WHERE = {"camera": (0, 0), "screen_script": (3, -2), "top_left": (20, 8), "top_right": (-20, 8)}


def features(mirrored=False, usable=True, seconds=52, fps=10):
    t = np.arange(0, seconds, 1 / fps)
    yaw, pitch = np.full(len(t), 40.0), np.zeros(len(t))
    for target, a, b in STEPS:
        m = (t >= a) & (t < b)
        yaw[m], pitch[m] = WHERE[target]
    if mirrored:
        yaw = -yaw
    rng = np.random.default_rng(0)
    df = pd.DataFrame({"t_ms": (t * 1000).astype(int), "usable": usable,
                       "gaze_yaw_err": yaw + rng.normal(0, 1, len(t)), "gaze_pitch_err": pitch + rng.normal(0, 1, len(t)),
                       "yaw": yaw * .6, "pitch": pitch * .5, "eye_yaw": yaw * .4, "eye_pitch": pitch * .5,
                       "eye_open": 0.3, "face_cx": .5, "face_cy": .45})
    df["on_camera"] = ((df.gaze_yaw_err.abs() <= 12) & (df.gaze_pitch_err.abs() <= 15)).astype(float)
    return df


def session(root, sid, user="u1", consent=True, withdrawn=None, task=True, completed=True, feats=True, **fkw):
    d = root / sid
    d.mkdir(parents=True)
    (d / "consent.json").write_text(json.dumps({
        "schema_version": 1, "session_id": sid, "user_hash": (user * 20)[:64], "training_consent": consent,
        "consent_version": "2026-11-v1", "consented_at": "2026-11-13T10:00:00Z", "withdrawn_at": withdrawn}))
    if task:
        (d / "gaze_task.json").write_text(json.dumps({
            "schema_version": 1, "session_id": sid, "completed": completed,
            "steps": [{"target": t, "start_s": a, "end_s": b} for t, a, b in STEPS]}))
    if feats:
        features(**fkw).to_parquet(d / "calibration_evaluate.parquet")


@pytest.fixture
def sessions(tmp_path):
    root = tmp_path / "sessions"
    session(root, "good1", user="u1")
    session(root, "good2", user="u1")
    session(root, "good3", user="u2")
    session(root, "noconsent", consent=False)
    session(root, "withdrawn", withdrawn="2026-11-13T12:00:00Z")
    session(root, "notask", task=False)
    session(root, "unfinished", completed=False)
    session(root, "nofeatures", feats=False)
    session(root, "mirrored", user="u3", mirrored=True)
    session(root, "noface", user="u4", usable=False)
    return root


def test_only_good_consented_sessions_are_accepted(sessions, tmp_path):
    s = ing.ingest(str(sessions), tmp_path / "out")
    status = {r["session_id"]: r.get("reason", "accepted") for r in s["sessions"]}
    assert {k for k, v in status.items() if v == "accepted"} == {"good1", "good2", "good3"}
    assert status["noconsent"] == "no training consent" and status["withdrawn"] == "consent withdrawn"
    assert "not done" in status["notask"] and "not completed" in status["unfinished"]
    assert "keep_features" in status["nofeatures"]
    assert "wrong way" in status["mirrored"] and "usable" in status["noface"]
    assert s["new_people"] == 2 and s["new_camera_minutes"] > 0


def test_one_labels_file_per_user_with_all_their_sessions(sessions, tmp_path):
    out = tmp_path / "out"
    ing.ingest(str(sessions), out)
    files = sorted(p.name for p in (out / "labels").glob("*.json"))
    assert len(files) == 2
    u1 = json.loads((out / "labels" / files[0]).read_text())
    assert len(u1["clips"]) == 2 and all(Path(c["file"]).stem in {p.name for p in (out / "frames").iterdir()}
                                          for c in u1["clips"])
    assert not list(out.rglob("*.webm")) and not list(out.rglob("*.mp4"))          # never video


def test_output_feeds_the_pipeline_table_build_and_base_is_kept(sessions, tmp_path):
    base = tmp_path / "team"
    (base / "labels").mkdir(parents=True)
    (base / "frames" / "elaine_clip_1").mkdir(parents=True)
    features().to_parquet(base / "frames" / "elaine_clip_1" / "evaluate.parquet")
    (base / "labels" / "elaine_gaze_labels.json").write_text(json.dumps({"person": "elaine", "clips": [
        {"file": "elaine_clip_1.mp4", "segments": [{"start": a, "end": b, "target": t, "on_camera": t == "camera"}
                                                    for t, a, b in STEPS]}]}))
    out = tmp_path / "out"
    ing.ingest(str(sessions), out, base)
    table = pd.read_csv(gaze_tasks.build_table(out, tmp_path / "run", calibrate=False, trim=0.75))
    assert set(table["person"]) == {"elaine", "app_" + ("u1" * 20)[:12], "app_" + ("u2" * 20)[:12]}


def test_rerunning_does_not_duplicate(sessions, tmp_path):
    out = tmp_path / "out"
    ing.ingest(str(sessions), out)
    again = ing.ingest(str(sessions), tmp_path / "out2", base=out)
    assert again["accepted"] == 0
    assert all(r.get("reason") in (None, "already in the base inputs") or r["status"] == "skipped"
               for r in again["sessions"])
