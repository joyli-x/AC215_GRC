"""
assembles the final JSON (visual.json) according to template.

Output schema:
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

"""

import json
from collections import Counter
import numpy as np
from .feature_config import get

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