"""Decode real generated video and exercise feature/lighting/window processing.

Only the face detector is controlled; no face model download, person's video or cloud is needed.
These tests verify numeric processing and caching, not MediaPipe detection quality.
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pipeline  # noqa: E402
from config import cfg  # noqa: E402
from scripts import evaluate, frames, landmarks, video_quality  # noqa: E402


def face():
    points = np.zeros((478, 3))
    angles = np.linspace(0, 2 * np.pi, 468, endpoint=False)
    points[:468, 0] = .5 + .22 * np.cos(angles)
    points[:468, 1] = .5 + .32 * np.sin(angles)
    for i, eye in enumerate(evaluate.EYES):
        x, y, half = .4 + .2 * i, .4, .045
        points[eye["left"], :2] = [x - half, y]
        points[eye["right"], :2] = [x + half, y]
        points[eye["top"], :2] = [x, y - .025]
        points[eye["bottom"], :2] = [x, y + .025]
        points[eye["iris"], :2] = [x, y]
    points[1, :2] = [.5, .5]
    return points


@pytest.fixture
def clip(tmp_path):
    path = tmp_path / "clip.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 20, (160, 90))
    assert writer.isOpened()
    for _ in range(80):
        writer.write(np.full((90, 160, 3), 130, dtype=np.uint8))
    writer.release()
    return path


def detections(video, *_):
    return pd.DataFrame([{"t_ms": t, "detected": True, "landmarks": face(),
                          "blendshapes": {"mouthSmileLeft": .2}, "matrix": np.eye(4)}
                         for t, _frame in frames.iter_frames(str(video), 10)])


def test_real_video_sampling_and_numeric_pipeline(clip, tmp_path, monkeypatch):
    sampled = list(frames.iter_frames(str(clip), 10))
    assert len(sampled) == 40 and sampled[1][0] == 100
    assert pipeline.video_aspect(clip) == pytest.approx(16 / 9)
    monkeypatch.setattr(landmarks, "run", detections)
    calls = []
    out = tmp_path / "output"
    result = pipeline.main(clip, out_dir=out, session_id="numeric", log=lambda *args: calls.append(args))
    assert len(result["windows"]) == 2
    assert all(window["face_visible"] and window["gaze_on_camera_ratio"] == 1 for window in result["windows"])
    assert [stage for stage, *_ in calls] == pipeline.STAGES
    assert all(call[1] == "ok" for call in calls)
    restored = pipeline.load_v1(out / "landmarks.parquet")
    assert restored.iloc[0].landmarks.shape == (478, 3)
    # A cached repeat must not invoke face inference.
    monkeypatch.setattr(landmarks, "run", lambda *args: pytest.fail("cached detector was called"))
    repeated = pipeline.main(clip, out_dir=out, session_id="numeric", log=lambda *args: calls.append(args))
    assert repeated == result and calls[-1][1] == "cached"
    # Force only the last stages; window and final JSON are still produced from saved features.
    assert pipeline.main(clip, start="v3", out_dir=out)["windows"] == result["windows"]


def test_missing_face_closed_eyes_and_head_rotation():
    p = face()
    missing = {"t_ms": 0, "detected": False, "landmarks": None, "blendshapes": None, "matrix": None}
    normal = {"t_ms": 100, "detected": True, "landmarks": p, "blendshapes": {}, "matrix": np.eye(4)}
    blink = p.copy()
    for eye in evaluate.EYES:
        blink[eye["top"]] = blink[eye["bottom"]]
    angle = np.radians(30)
    turned = np.eye(4)
    turned[:3, :3] = [[np.cos(angle), 0, np.sin(angle)], [0, 1, 0], [-np.sin(angle), 0, np.cos(angle)]]
    result = evaluate.run(pd.DataFrame([missing, normal, {**normal, "landmarks": blink}, {**normal, "matrix": turned}]), cfg)
    assert not result.iloc[0].usable and np.isnan(result.iloc[0].on_camera)
    assert result.iloc[1].on_camera == 1 and np.isnan(result.iloc[2].on_camera)
    assert result.iloc[3].on_camera == 0
    assert evaluate.head_pose(turned * np.array([1, 1, 1, 1]))[0] == pytest.approx(30)


def test_lighting_flags_and_too_small_face():
    points = face()
    dark = video_quality.frame_metrics(np.full((180, 320, 3), 25, dtype=np.uint8), points)
    bright = video_quality.frame_metrics(np.full((180, 320, 3), 250, dtype=np.uint8), points)
    assert dark["too_dim"] and not dark["too_bright"]
    assert bright["too_bright"] and not bright["too_dim"]
    assert video_quality.frame_metrics(np.zeros((90, 160, 3), dtype=np.uint8), np.zeros((478, 3))) is None
    # Full-resolution frames are resized before lighting measurement.
    assert video_quality.frame_metrics(np.full((360, 640, 3), 250, dtype=np.uint8), points)["too_bright"]


def test_missing_face_lighting_and_misalignment(clip):
    data = detections(clip)
    data.loc[0, "detected"] = False
    light = video_quality.run(str(clip), data, 10)
    assert not light.iloc[0].face_present and light.iloc[1].face_present
    data.loc[0, "t_ms"] = 12
    with pytest.raises(ValueError, match="misalignment"):
        video_quality.run(str(clip), data, 10)


def test_landmarker_adapter_preserves_no_face_and_face(clip, monkeypatch):
    class Detector:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def detect_for_video(self, image, timestamp):
            if timestamp == 0:
                return SimpleNamespace(face_landmarks=[])
            return SimpleNamespace(face_landmarks=[[SimpleNamespace(x=x, y=y, z=z) for x, y, z in face()]],
                face_blendshapes=[[SimpleNamespace(category_name="smile", score=.4)]],
                facial_transformation_matrixes=[np.eye(4)])

    monkeypatch.setattr(landmarks.vision.FaceLandmarker, "create_from_options", lambda *_: Detector())
    result = landmarks.run(str(clip), "unused-by-fake-detector", 10)
    assert not result.iloc[0].detected and result.iloc[1].detected
    assert result.iloc[1].blendshapes == {"smile": .4}


def test_cache_stage_failures_are_logged(tmp_path):
    def broken():
        raise RuntimeError("inference failed")

    calls = []
    with pytest.raises(RuntimeError):
        pipeline.cached("v2", tmp_path, broken, True, lambda *args: calls.append(args))
    assert calls[0][1] == "error" and "inference failed" in calls[0][-1]
    with pytest.raises(IOError):
        pipeline.video_aspect(tmp_path / "missing.avi")
