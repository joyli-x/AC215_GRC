"""Make gaze_frames.json: synthetic face frames scored by the visual service's own Python rule.

tests/gaze.test.js feeds the same frames to gaze.js and checks it gets the same yaw, pitch, gaze
errors and on-camera decision, so the live hint and the analysis agree. The faces are synthetic
(no one's real landmarks are stored): a ring of points for the face outline, eyes with an iris
placed off-centre, and a head rotation matrix.

Run from src/visual (its environment has numpy and pandas):
    cd src/visual && uv run python ../frontend/tests/fixtures/make_gaze_fixture.py
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

VISUAL = Path(__file__).resolve().parents[3] / "visual"
sys.path.insert(0, str(VISUAL))
from config import cfg                      # noqa: E402
from scripts import evaluate               # noqa: E402

EYES = evaluate.EYES


def rotation(yaw, pitch, roll):
    """A 4x4 transform whose head_pose() is (yaw, pitch, roll), plus a scale and a translation."""
    y, p, r = np.radians([yaw, pitch, roll])
    Ry = np.array([[np.cos(y), 0, np.sin(y)], [0, 1, 0], [-np.sin(y), 0, np.cos(y)]])
    Rx = np.array([[1, 0, 0], [0, np.cos(p), np.sin(p)], [0, -np.sin(p), np.cos(p)]])
    Rz = np.array([[np.cos(r), -np.sin(r), 0], [np.sin(r), np.cos(r), 0], [0, 0, 1]])
    M = np.eye(4)
    M[:3, :3] = 1.07 * (Ry @ Rx @ Rz)       # a little scale, which head_pose removes
    M[:3, 3] = [0.4, -1.2, -38.0]
    return M


def face(cx, cy, w, iris_h, iris_v, open_=0.3, rng=None):
    """478 normalized points: an outline of width w around (cx, cy), two eyes, two irises."""
    rng = rng or np.random.default_rng(0)
    pts = np.zeros((478, 3))
    a = np.linspace(0, 2 * np.pi, 468, endpoint=False)
    pts[:468, 0] = cx + (w / 2) * np.cos(a)
    pts[:468, 1] = cy + (w * 0.65) * np.sin(a)
    pts[:468, :2] += rng.normal(0, w * 0.01, (468, 2))
    aspect = 16 / 9
    for k, e in enumerate(EYES):
        ex = cx + (-1 if k == 0 else 1) * w * 0.2           # eye centre
        ey = cy - w * 0.1
        half = w * 0.09                                     # half eye width, in x units
        pts[e["left"], :2] = [ex - half, ey]
        pts[e["right"], :2] = [ex + half, ey]
        # openness is measured in aspect-scaled units, so scale the lid gap back
        gap = open_ * (2 * half * aspect)
        pts[e["top"], :2] = [ex, ey - gap / 2]
        pts[e["bottom"], :2] = [ex, ey + gap / 2]
        pts[e["iris"], :2] = [ex + iris_h * half, ey - iris_v * half * aspect]
    pts[1, :2] = [cx, cy]                                   # nose
    return pts


CASES = [
    # name, yaw, pitch, roll, cx, cy, w, iris_h, iris_v, openness
    ("straight at the camera", 0, 0, 0, 0.5, 0.5, 0.3, 0.0, 0.0, 0.3),
    ("head turned right", 25, 2, 3, 0.5, 0.5, 0.3, 0.0, 0.0, 0.3),
    ("eyes look left", 2, 0, 0, 0.5, 0.5, 0.3, -0.45, 0.0, 0.3),
    ("looking down at notes", 0, -22, 0, 0.5, 0.55, 0.3, 0.0, -0.2, 0.3),
    ("off-centre in frame, still on camera", 8, 4, -5, 0.35, 0.45, 0.25, 0.05, 0.02, 0.3),
    ("blink", 0, 0, 0, 0.5, 0.5, 0.3, 0.0, 0.0, 0.05),
    ("too small (far away)", 0, 0, 0, 0.5, 0.5, 0.04, 0.0, 0.0, 0.3),
    ("half out of frame", 0, 0, 0, 0.95, 0.5, 0.3, 0.0, 0.0, 0.3),
    ("tilted, eyes compensate", -15, 6, 10, 0.55, 0.5, 0.3, 0.35, -0.1, 0.3),
]


def main():
    rows, frames = [], []
    for i, (name, yaw, pitch, roll, cx, cy, w, h, v, op) in enumerate(CASES):
        pts = face(cx, cy, w, h, v, op, np.random.default_rng(i))
        M = rotation(yaw, pitch, roll)
        rows.append(dict(t_ms=i * 100, detected=True, landmarks=pts, blendshapes={}, matrix=M))
        frames.append((name, pts, M))
    feat = evaluate.run(pd.DataFrame(rows), cfg, aspect=16 / 9)

    def val(x):
        return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x), 6)

    out = {"aspect": 16 / 9, "frames": []}
    for (name, pts, M), (_, r) in zip(frames, feat.iterrows()):
        on = r["on_camera"]
        out["frames"].append({
            "name": name,
            "landmarks": [[round(float(x), 6), round(float(y), 6)] for x, y in pts[:, :2]],
            "matrix_rows": [[round(float(x), 9) for x in row] for row in M],
            "expected": {
                "usable": bool(r["usable"]),
                "yaw": val(r["yaw"]), "pitch": val(r["pitch"]),
                "yaw_err": val(r["gaze_yaw_err"]), "pitch_err": val(r["gaze_pitch_err"]),
                "on_camera": None if pd.isna(on) else bool(on >= 0.5),
            },
        })
    dest = Path(__file__).with_name("gaze_frames.json")
    dest.write_text(json.dumps(out, separators=(",", ":")) + "\n")
    for f in out["frames"]:
        print(f"{f['name']:40s} {f['expected']}")
    print("wrote", dest)


if __name__ == "__main__":
    main()
