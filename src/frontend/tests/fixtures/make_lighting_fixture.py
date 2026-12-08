"""Make lighting_frames.json: synthetic frames scored by the visual service's own lighting rule.

tests/lighting.test.js feeds the same frames to lighting.js and checks it reaches the same lighting
flags (and close metrics), so the live lighting hint and the analysis agree. Everything is synthetic:
flat-shaded images with a face-shaped region, eye whites and a background, and matching landmarks.
No real face or video is used.

Run from src/visual (its environment has numpy and opencv):
    cd src/visual && uv run python ../frontend/tests/fixtures/make_lighting_fixture.py
"""
import base64
import json
import sys
import zlib
from pathlib import Path

import cv2
import numpy as np

VISUAL = Path(__file__).resolve().parents[3] / "visual"
sys.path.insert(0, str(VISUAL))
from scripts import video_quality as vq     # noqa: E402

W, H = 320, 180


def face(cx, cy, fw, open_=0.35):
    """478 normalized points: an outline, and the full eye contours video_quality.py uses."""
    pts = np.zeros((478, 3))
    a = np.linspace(0, 2 * np.pi, 468, endpoint=False)
    pts[:468, 0] = cx + (fw / 2) * np.cos(a)
    pts[:468, 1] = cy + (fw * 0.65 * W / H) * np.sin(a)
    for k, ids in enumerate((vq.RIGHT_EYE, vq.LEFT_EYE)):
        ex, ey = cx + (-1 if k == 0 else 1) * fw * 0.2, cy - fw * 0.25 * W / H
        half, gap = fw * 0.11, fw * 0.11 * open_ * 2 * W / H
        for i, idx in enumerate(ids):          # corner, along the bottom, corner, along the top
            phi = np.pi - i * np.pi / 8
            pts[idx, :2] = [ex + half * np.cos(phi), ey + (gap / 2) * np.sin(phi)]
    return pts


def frame(pts, bg, face_l, face_r, sclera, window=None):
    """An RGB image: background, optional blown-out window, two-tone face, eye whites."""
    img = np.zeros((H, W, 3), np.uint8)
    img[:] = bg
    if window:
        x0, y0, x1, y1 = window
        img[y0:y1, x0:x1] = 255
    xy = (pts[:468, :2] * [W, H]).astype(np.int32)
    m = np.zeros((H, W), np.uint8)
    cv2.fillConvexPoly(m, cv2.convexHull(xy), 255)
    cx = int(xy[:, 0].mean())
    left = m.copy(); left[:, cx:] = 0
    right = m.copy(); right[:, :cx] = 0
    img[left > 0] = face_l
    img[right > 0] = face_r
    for ids in (vq.RIGHT_EYE, vq.LEFT_EYE):
        cv2.fillPoly(img, [xy[ids].astype(np.int32)], sclera)
    return img


SKIN = lambda v: (min(255, v + 25), v, max(0, v - 20))     # noqa: E731  (warm, R > B)
CASES = [
    # name, face, bg, face left, face right, sclera, window
    ("good light", face(0.5, 0.5, 0.25), (110, 110, 115), SKIN(150), SKIN(145), (205, 205, 205), None),
    ("dim room", face(0.5, 0.5, 0.25), (35, 35, 40), SKIN(55), SKIN(52), (70, 70, 72), None),
    ("too bright", face(0.5, 0.5, 0.25), (200, 200, 200), SKIN(228), (255, 255, 250), (252, 252, 252), None),
    ("window behind", face(0.5, 0.55, 0.22), (170, 170, 175), SKIN(70), SKIN(68), (100, 100, 100), (100, 0, 220, 60)),
    ("lamp on one side", face(0.5, 0.5, 0.25), (100, 100, 100), SKIN(180), SKIN(75), (200, 200, 200), None),
    # the false alarms calibration removed (docs/lighting_calibration.md): neither should be flagged
    ("lit face, shadowed eyes", face(0.5, 0.5, 0.25), (110, 110, 115), SKIN(140), SKIN(138), (70, 70, 70), None),
    ("white wall behind a lit face", face(0.5, 0.5, 0.25), (200, 200, 200), SKIN(125), SKIN(122), (100, 100, 100), None),
    ("blink in a dim room", face(0.5, 0.5, 0.25, open_=0.03), (35, 35, 40), SKIN(55), SKIN(52), (70, 70, 72), None),
    ("too small to judge", face(0.5, 0.5, 0.02), (110, 110, 115), SKIN(150), SKIN(145), (205, 205, 205), None),
]
KEEP = ["face_mean", "clip_frac", "eye_p90", "lr_asymmetry", "bg_mean", "near_clip_frac", "near_p97"]
FLAGS = ["too_bright", "too_dim", "uneven_light", "backlit"]


def main():
    out = []
    for name, pts, bg, fl, fr, sc, win in CASES:
        img = frame(pts, bg, fl, fr, sc, win)
        m = vq.frame_metrics(img, pts)
        out.append({
            "name": name, "width": W, "height": H,
            "rgb_zlib_b64": base64.b64encode(zlib.compress(img.tobytes(), 9)).decode(),
            "landmarks": np.round(pts[:, :2], 6).tolist(),
            "python": None if m is None else {
                **{k: (None if np.isnan(m[k]) else round(float(m[k]), 4)) for k in KEEP},
                "flags": {f: bool(m[f]) for f in FLAGS}},
        })
    path = Path(__file__).with_name("lighting_frames.json")
    path.write_text(json.dumps(out, separators=(",", ":")))
    for c in out:
        print(f"{c['name']:22s}", c["python"] and {k: v for k, v in c["python"]["flags"].items() if v})
    print(path, path.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
