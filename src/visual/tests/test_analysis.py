"""The real face/gaze analysis on small videos (no clips from data/, no model download).

- v0 frames: times come from each frame's own timestamp, so a variable-frame-rate recording
  (a webcam dropping from 30 to 15 fps while the file still says 30) keeps its real length; a
  video longer than MAX_MEDIA_S, or with more than MAX_FPS frames per second of it, is refused
  (also through the API: 422 video_too_long).
- pipeline.main on a video made here: frames, video_quality, evaluate, recompile and aggregate are
  the production code. Only the MediaPipe call is replaced, because its model file is not in the
  repo: the stand-in returns synthetic landmarks for every frame iter_frames yields.
- With the model at models/face_landmarker.task (or $FACE_LANDMARKER_MODEL), the real
  landmarker also runs; otherwise that test is skipped.

fixtures/vfr_30_then_15fps.webm (13 KB) was made with:
  ffmpeg -f lavfi -i testsrc2=s=64x48:r=30:d=6 -vf "select='lt(t\\,3)+not(mod(n\\,2))'" \\
         -fps_mode vfr -c:v libvpx -b:v 20k vfr_30_then_15fps.webm
"""
import dataclasses
import os
import sys
from pathlib import Path

import cv2
import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pipeline  # noqa: E402
from scripts import frames, landmarks  # noqa: E402

VFR = Path(__file__).parent / "fixtures" / "vfr_30_then_15fps.webm"   # 3 s at 30 fps, 3 s at 15 fps
MODEL = Path(os.environ.get("FACE_LANDMARKER_MODEL", ROOT / "models" / "face_landmarker.task"))
W, H = 320, 180                                                     # 16:9, like a webcam


def make_video(path, seconds, fps=30):
    """A grey room with a skin-toned oval where the synthetic face is."""
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (W, H))
    img = np.full((H, W, 3), 90, np.uint8)
    cv2.ellipse(img, (W // 2, H // 2), (int(0.15 * W), int(0.195 * W)), 0, 0, 360, (120, 150, 190), -1)
    for _ in range(int(seconds * fps)):
        out.write(img)
    out.release()
    return path


def face_points(cx=0.5, cy=0.5, w=0.3, openness=0.3):
    """478 normalized points (as in src/frontend/tests/fixtures/make_gaze_fixture.py): an outline,
    two open eyes with the iris centred."""
    pts = np.zeros((478, 3))
    a = np.linspace(0, 2 * np.pi, 468, endpoint=False)
    pts[:468, 0] = cx + (w / 2) * np.cos(a)
    pts[:468, 1] = cy + (w * 0.65) * np.sin(a)
    aspect = W / H
    for k, e in enumerate(pipeline.evaluate.EYES):
        ex, ey, half = cx + (-1 if k == 0 else 1) * w * 0.2, cy - w * 0.1, w * 0.09
        gap = openness * 2 * half * aspect                 # openness is measured in aspect-scaled units
        pts[e["left"], :2], pts[e["right"], :2] = [ex - half, ey], [ex + half, ey]
        pts[e["top"], :2], pts[e["bottom"], :2] = [ex, ey - gap / 2], [ex, ey + gap / 2]
        pts[e["iris"], :2] = [ex, ey]
    pts[1, :2] = [cx, cy]                                   # nose
    return pts


def head(yaw_deg):
    M = np.eye(4)
    y = np.radians(yaw_deg)
    M[:3, :3] = [[np.cos(y), 0, np.sin(y)], [0, 1, 0], [-np.sin(y), 0, np.cos(y)]]
    return M


def fake_landmarker(video, model_path, fps):
    """On camera for 4 s, head turned 35 degrees for 2 s, then no face."""
    rows = []
    for t_ms, _rgb in frames.iter_frames(video, fps):
        if t_ms >= 6000:
            rows.append(dict(t_ms=t_ms, detected=False, landmarks=None, blendshapes=None, matrix=None))
            continue
        smile = 0.3 + 0.2 * np.sin(t_ms / 300)
        rows.append(dict(t_ms=t_ms, detected=True, landmarks=face_points(),
                         blendshapes={"jawOpen": 0.1, "mouthSmileLeft": smile, "mouthSmileRight": smile},
                         matrix=head(35 if t_ms >= 4000 else 0)))
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- v0 frame times

def times(path, fps=10):
    return np.array([t for t, _ in frames.iter_frames(str(path), fps)])


def test_variable_frame_rate_video_keeps_its_real_length():
    assert cv2.VideoCapture(str(VFR)).get(cv2.CAP_PROP_FPS) == 30   # the file claims 30 fps throughout
    t = times(VFR)
    assert t[-1] == pytest.approx(5933, abs=70)       # last frame is at 5.93 s; index / fps said 4.4 s
    assert np.all(np.diff(t) > 0)                     # MediaPipe needs strictly increasing times
    assert (t < 3000).sum() == pytest.approx(30, abs=1)    # ~10 samples/s at 30 fps ...
    assert (t >= 3000).sum() == pytest.approx(30, abs=1)   # ... and at 15 fps
    assert np.array_equal(t, times(VFR))              # video_quality decodes again and must match


def test_constant_frame_rate_video_still_samples_every_third_frame(tmp_path):
    t = times(make_video(tmp_path / "cfr.avi", seconds=2))
    assert t.tolist() == list(range(0, 2000, 100))


class FakeCapture:
    """A backend that reports the given POS_MSEC values (0 = no timestamp)."""

    def __init__(self, pos_ms, fps=30.0):
        self.pos_ms, self.fps, self.i = list(pos_ms), fps, -1

    def get(self, prop):
        return self.fps if prop == cv2.CAP_PROP_FPS else self.pos_ms[self.i]

    def grab(self):
        self.i += 1
        return self.i < len(self.pos_ms)

    def retrieve(self):
        return True, np.zeros((4, 4, 3), np.uint8)

    def release(self):
        pass


def test_missing_timestamps_are_one_frame_after_the_previous(monkeypatch):
    monkeypatch.setattr(frames.cv2, "VideoCapture", lambda path: FakeCapture([0.0] * 30))
    assert times("x").tolist() == [0, 100, 200, 300, 400, 500, 600, 700, 800, 900]


def test_one_missing_timestamp_in_a_variable_frame_rate_video_shifts_nothing(monkeypatch):
    """15 fps in a file that says 30, frame 150 without a time. index / fps put it at 5 s, 5 s
    behind its neighbours, which looked like a clock restart and moved every later frame ~5 s."""
    clean = [i * 1000 / 15 for i in range(200)]                  # 0 .. 13.27 s
    broken = clean[:150] + [0.0] + clean[151:]
    monkeypatch.setattr(frames.cv2, "VideoCapture", lambda path: FakeCapture(clean))
    t_clean = times("x")
    monkeypatch.setattr(frames.cv2, "VideoCapture", lambda path: FakeCapture(broken))
    t = times("x")
    assert t[-1] == t_clean[-1] == 13200 and np.all(np.diff(t) > 0)   # was 18233
    assert len(set(t) ^ set(t_clean)) <= 2                       # at most the one slot it fell in


def test_a_huge_timestamp_jump_costs_nothing(monkeypatch):
    """A file whose clock jumps by ~30 years must not make the sampler step through every 100 ms slot."""
    import time
    monkeypatch.setattr(frames, "MAX_MEDIA_S", 10**10)          # the length limit would refuse it first
    pos = [i * 33.3 for i in range(10)] + [1e12 + i * 33.3 for i in range(10)]
    monkeypatch.setattr(frames.cv2, "VideoCapture", lambda path: FakeCapture(pos))
    started = time.perf_counter()
    t = times("x").tolist()
    assert time.perf_counter() - started < 1
    assert t[:4] == [0, 100, 200, 300] and t[4] == 1_000_000_000_000 and t == sorted(set(t))


def test_a_clock_that_starts_over_keeps_the_frames_after_it(monkeypatch):
    """Two joined 2 s recordings (timestamps 0-2 s twice): the second half is sampled too, later in time."""
    half = [i * 33.3 for i in range(60)]
    monkeypatch.setattr(frames.cv2, "VideoCapture", lambda path: FakeCapture(half + half))
    t = times("x").tolist()
    assert len(t) == 40 and t == sorted(set(t)) and 3800 <= t[-1] <= 4000


def test_times_never_repeat_even_if_the_file_has_near_duplicates(monkeypatch):
    monkeypatch.setattr(frames.cv2, "VideoCapture", lambda path: FakeCapture([0.0, 183.2, 183.35]))
    assert times("x").tolist() == [0, 183, 184]


# ---------------------------------------------------------------- length limit (MAX_MEDIA_S)

def test_reading_stops_at_the_first_frame_past_the_limit(monkeypatch):
    monkeypatch.setattr(frames, "MAX_MEDIA_S", 2)
    cap = FakeCapture([i * 1000 / 30 for i in range(300)])      # 10 s at 30 fps
    monkeypatch.setattr(frames.cv2, "VideoCapture", lambda path: cap)
    with pytest.raises(frames.VideoTooLong) as e:
        times("x")
    assert e.value.limit_s == 2 and cap.i == 90                  # the frame at 3.0 s; 210 never read


def test_the_limit_counts_whole_seconds_like_the_page(monkeypatch):
    monkeypatch.setattr(frames, "MAX_MEDIA_S", 2)
    monkeypatch.setattr(frames.cv2, "VideoCapture", lambda path: FakeCapture([i * 1000 / 30 for i in range(89)]))
    assert times("x")[-1] == 2900                                # 2.93 s long: accepted


def test_a_clock_jump_past_the_limit_is_refused_at_once(monkeypatch):
    pos = [i * 33.3 for i in range(10)] + [1e12 + i * 33.3 for i in range(10)]
    monkeypatch.setattr(frames.cv2, "VideoCapture", lambda path: FakeCapture(pos))
    with pytest.raises(frames.VideoTooLong):
        times("x")


def test_a_crafted_high_frame_rate_file_is_refused_by_frame_count(monkeypatch):
    """100,000 fps: 2,000 frames in 0.02 s never reach the time limit, but decoding all of them is the
    cost the limit is for. Reading stops after (MAX_MEDIA_S + 1) * MAX_FPS frames."""
    monkeypatch.setattr(frames, "MAX_MEDIA_S", 2)
    cap = FakeCapture([i * 0.01 for i in range(2000)], fps=100_000)
    monkeypatch.setattr(frames.cv2, "VideoCapture", lambda path: cap)
    with pytest.raises(frames.VideoTooLong) as e:
        times("x")
    assert e.value.limit_s == 2 and cap.i == 3 * frames.MAX_FPS   # the 721st grab; 1,279 never read
    assert "720 frames" in str(e.value)                            # the log says why


def test_a_max_fps_video_up_to_the_limit_is_still_accepted(monkeypatch):
    monkeypatch.setattr(frames, "MAX_MEDIA_S", 2)
    pos = [i * 1000 / frames.MAX_FPS for i in range(3 * frames.MAX_FPS)]   # 720 frames, 2.996 s
    monkeypatch.setattr(frames.cv2, "VideoCapture", lambda path: FakeCapture(pos, fps=frames.MAX_FPS))
    assert times("x")[-1] == 2900


def test_api_refuses_a_too_long_video_with_422(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import api

    monkeypatch.delenv("MOCK", raising=False)
    monkeypatch.setattr(landmarks, "run", fake_landmarker)
    monkeypatch.setattr(frames, "MAX_MEDIA_S", 1)
    video = make_video(tmp_path / "answer.avi", seconds=3)
    r = TestClient(api.app).post("/analyze", json={"session_id": "long-1", "media_uri": str(video)})
    assert r.status_code == 422
    assert r.json()["detail"] == {"error": "video_too_long", "limit_s": 1, "stage": "v1"}


def test_api_refuses_too_many_frames_with_the_same_422(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import api

    monkeypatch.delenv("MOCK", raising=False)
    monkeypatch.setattr(landmarks, "run", fake_landmarker)
    monkeypatch.setattr(frames, "MAX_MEDIA_S", 1)
    monkeypatch.setattr(frames, "MAX_FPS", 10)                  # 20 frames at most; the clip has 30 in 1 s
    video = make_video(tmp_path / "answer.avi", seconds=1)
    r = TestClient(api.app).post("/analyze", json={"session_id": "fps-1", "media_uri": str(video)})
    assert r.status_code == 422
    assert r.json()["detail"] == {"error": "video_too_long", "limit_s": 1, "stage": "v1"}


# ---------------------------------------------------------------- whole analysis

def test_pipeline_runs_the_gaze_analysis_on_a_video(tmp_path, monkeypatch):
    monkeypatch.setattr(landmarks, "run", fake_landmarker)
    video = make_video(tmp_path / "answer.avi", seconds=8)
    result = pipeline.main(str(video), force_all=True, out_dir=tmp_path / "out", session_id="s1")

    assert result["session_id"] == "s1" and result["fps_analyzed"] == 10
    w = result["windows"]
    assert [(x["start"], x["end"]) for x in w] == [(0, 2), (2, 4), (4, 6), (6, 8)]
    for x in w:   # what api-service delivery_signals reads, plus the rest of the schema
        assert {"face_visible", "gaze_on_camera_ratio", "face_frac", "head_pose",
                "expression_variation", "quality_flags"} <= set(x)
        assert "partial_window" not in x["quality_flags"]
    on, away, gone = w[:2], w[2], w[3]
    assert all(x["face_visible"] and x["gaze_on_camera_ratio"] == 1.0 for x in on)
    assert all(abs(x["head_pose"]["yaw"]) < 1 and x["expression_variation"] > 0 for x in on)
    assert away["face_visible"] and away["gaze_on_camera_ratio"] == 0.0
    assert away["head_pose"]["yaw"] == pytest.approx(35, abs=1)
    assert not gone["face_visible"] and gone["gaze_on_camera_ratio"] is None
    assert "face_not_visible" in gone["quality_flags"]

    light = pd.read_parquet(tmp_path / "out" / pipeline.FILES["video_quality"])
    assert light["face_present"].sum() == 60 and light["face_mean"].notna().sum() == 60


@pytest.mark.skipif(not MODEL.exists(), reason="MediaPipe model not downloaded (see Dockerfile)")
def test_real_landmarker_on_a_variable_frame_rate_video(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "cfg", dataclasses.replace(pipeline.cfg, model_path=str(MODEL)))
    # MediaPipe accepts the frame times (it raises on non-increasing ones) and the windows reach
    # the real end of the clip
    w = pipeline.main(str(VFR), force_all=True, out_dir=tmp_path / "out", session_id="s1")["windows"]
    assert len(w) == 3 and w[-1]["end"] == pytest.approx(6.0, abs=0.1)   # not 4.5 s
