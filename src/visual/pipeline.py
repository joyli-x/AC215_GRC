import argparse
import json
import time
from dataclasses import asdict
from pathlib import Path

import cv2
import numpy as np
import pandas as pd

from config import cfg
from scripts import video_quality, landmarks, evaluate, recompile, aggregate
from scripts.frames import VideoTooLong

STAGES = ["v1", "video_quality", "v2", "v3", "v4"]
FILES = {"v1": "landmarks.parquet", "video_quality": "video_quality.parquet",
         "v2": "evaluate.parquet", "v3": "recompile.parquet",
         "v4": "visual.json"}          # v4 is the final JSON


def video_aspect(video):
    """width / height of decoded frames (OpenCV applies rotation metadata)."""
    cap = cv2.VideoCapture(str(video))
    ok, frame = cap.read()
    cap.release()
    if not ok:
        raise IOError(f"cannot read {video}")
    h, w = frame.shape[:2]
    return w / h


# ---- v1 has nested arrays, so flatten for parquet and rebuild on load -------
def save_v1(df: pd.DataFrame, path: Path):
    out = pd.DataFrame({"t_ms": df["t_ms"], "detected": df["detected"]})
    out["landmarks"] = [p.ravel().tolist() if isinstance(p, np.ndarray) else None
                        for p in df["landmarks"]]            # 478*3 floats
    out["matrix"] = [np.asarray(m).ravel().tolist() if m is not None else None
                     for m in df["matrix"]]                   # 16 floats
    names = next((list(b) for b in df["blendshapes"] if b), [])
    for n in names:
        out[f"bs_{n}"] = [b[n] if b else np.nan for b in df["blendshapes"]]
    out.to_parquet(path, index=False)


def load_v1(path: Path) -> pd.DataFrame:
    raw = pd.read_parquet(path)
    bs_cols = [c for c in raw.columns if c.startswith("bs_")]
    rows = []
    for _, r in raw.iterrows():
        det = bool(r["detected"])
        rows.append(dict(
            t_ms=int(r["t_ms"]), detected=det,
            landmarks=np.asarray(r["landmarks"]).reshape(478, 3) if det else None,
            blendshapes={c[3:]: r[c] for c in bs_cols} if det else None,
            matrix=np.asarray(r["matrix"]).reshape(4, 4) if det else None,
        ))
    return pd.DataFrame(rows)


def save(stage, obj, path):
    if stage == "v1":
        save_v1(obj, path)
    elif stage == "v4":
        aggregate.write_json(obj, path)
    else:
        obj.to_parquet(path, index=False)


def load(stage, path):
    if stage == "v1":
        return load_v1(path)
    if stage == "v4":
        return json.loads(path.read_text())
    return pd.read_parquet(path)


def cached(stage, out, fn, force, log=None):
    """Run a stage, or reuse its saved output. log(stage, status, duration_ms, error) is called
    once per stage when given (the HTTP service uses it for one JSON log line per stage)."""
    path = out / FILES[stage]
    t0 = time.perf_counter()
    ms = lambda: round((time.perf_counter() - t0) * 1000)
    if path.exists() and not force:
        print(f"[{stage}] cached -> {path.name}")
        obj = load(stage, path)
        if log:
            log(stage, "cached", ms(), None)
        return obj
    print(f"[{stage}] running...")
    try:
        obj = fn()
        save(stage, obj, path)
    except Exception as e:
        if isinstance(e, VideoTooLong) and e.stage is None:
            e.stage = stage        # the HTTP reply names the stage that refused (api.py)
        if log:
            log(stage, "error", ms(), f"{type(e).__name__}: {e}")
        raise
    n = len(obj["windows"]) if isinstance(obj, dict) else len(obj)
    print(f"[{stage}] saved  -> {path.name} ({n} {'windows' if isinstance(obj, dict) else 'rows'})")
    if log:
        log(stage, "ok", ms(), None)
    return obj


def main(video, start=None, force_all=False, out_dir=None, session_id=None, log=None):
    """Run the pipeline on one video.

    The command line caches outputs in out/<video_stem>/. The HTTP service must pass its own
    out_dir (a fresh temporary folder per request) and the request's session_id: uploads are all
    called raw.webm, so caching by file name would hand one session another session's results.
    """
    out = Path(out_dir) if out_dir else cfg.out_root / Path(video).stem
    session_id = session_id or Path(video).stem
    out.mkdir(parents=True, exist_ok=True)

    # if config changed since the last run, cached outputs are stale -> rerun all
    cfg_json = json.dumps(asdict(cfg), default=str, indent=2, sort_keys=True)
    cfg_path = out / "config.json"
    if cfg_path.exists() and cfg_path.read_text() != cfg_json:
        print("config changed since last run: rerunning all stages")
        force_all = True
    cfg_path.write_text(cfg_json)

    # --from X forces X and every later stage; no --from means use the cache
    first = STAGES.index(start) if start else len(STAGES)
    force = {s: force_all or STAGES.index(s) >= first for s in STAGES}

    aspect = video_aspect(video)
    lm = cached("v1", out, lambda: landmarks.run(video, cfg.model_path, cfg.fps), force["v1"], log)
    light = cached("video_quality", out, lambda: video_quality.run(video, lm, cfg.fps),
                   force["video_quality"], log)
    feat = cached("v2", out, lambda: evaluate.run(lm, cfg, aspect=aspect), force["v2"], log)
    win = cached("v3", out, lambda: recompile.run(feat, light, cfg), force["v3"], log)
    final = cached("v4", out, lambda: aggregate.run(win, feat, cfg, session_id=session_id),
                   force["v4"], log)
    return final


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--from", dest="start", default=None, choices=STAGES)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    main(a.video, a.start, a.force)