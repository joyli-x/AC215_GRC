"""
aggregate: assemble the final JSON (visual.json).

    result = aggregate.run(win, feat, cfg, session_id="abc123")    # plain dict
    aggregate.write_json(result, "out/abc123/visual.json")

Schema:
{
  "session_id": str,
  "fps_analyzed": int,
  "windows": [{
      "start": s, "end": s,
      "face_visible": bool,
      "face_frac": 0-1,                        # fraction of frames with a usable face
      "gaze_on_camera_ratio": 0-1 | null,
      "head_pose": {"yaw","pitch","roll"} | null,      # degrees, median over the window
      "expression_variation": 0-1 | null,
      "quality_flags": ["ok"] | [labels]
  }],
  "quality_flags": ["ok"] | [labels]           # video-level
}
Measurements are null when the face wasn't visible enough: null means "not measurable".
"""
import json
from collections import Counter

import numpy as np

from .feature_config import get


def pose_sign_flags(feat):
    """Cross-check yaw/pitch signs against where the nose sits in the face box.
    Only runs when the head actually moves; a negative relationship means the matrix
    convention assumed in v2 is flipped for this MediaPipe build."""
    u = feat[feat["usable"].astype(bool)]
    flags = []
    if len(u) >= 20:
        if u["yaw"].std() > 3 and u["nose_off_x"].std() > 0.01 and u["yaw"].corr(u["nose_off_x"]) < -0.3:
            flags.append("yaw_sign_suspect")
        if u["pitch"].std() > 3 and u["nose_off_y"].std() > 0.01 and u["pitch"].corr(u["nose_off_y"]) > 0.3:
            flags.append("pitch_sign_suspect")
    return flags


def _num(x, nd):
    if x is None:
        return None
    x = float(x)
    return None if np.isnan(x) else round(x, nd)


def _labels(s):
    return [x for x in str(s or "").split(",") if x]


def run(win, feat, cfg, session_id="session"):
    windows = []
    for r in win.to_dict("records"):
        flags = _labels(r["quality_flags"])
        pose = None
        if r["face_visible"] and not np.isnan(r["yaw"]):
            pose = {"yaw": _num(r["yaw"], 1), "pitch": _num(r["pitch"], 1), "roll": _num(r["roll"], 1)}
        windows.append({
            "start": round(float(r["start"]), 3),
            "end": round(float(r["end"]), 3),
            "face_visible": bool(r["face_visible"]),
            "face_frac": _num(r["face_frac"], 2),
            "gaze_on_camera_ratio": _num(r["gaze_on_camera_ratio"], 2),
            "head_pose": pose,
            "expression_variation": _num(r["expression_variation"], 2),
            "quality_flags": flags or ["ok"],
        })

    n = max(len(win), 1)
    counts = Counter(label for s in win["quality_flags"] for label in _labels(s)
                     if label != "partial_window")
    video_flags = sorted(l for l, c in counts.items() if c / n >= get(cfg, "video_flag_frac"))
    video_flags += pose_sign_flags(feat)
    if len(win) < 2:
        video_flags.append("short_video")

    return {
        "session_id": session_id,
        "fps_analyzed": get(cfg, "fps"),
        "windows": windows,
        "quality_flags": video_flags or ["ok"],
    }


def write_json(result, path):
    with open(path, "w") as f:
        json.dump(result, f, indent=2)