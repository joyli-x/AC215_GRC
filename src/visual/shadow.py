"""Shadow mode: run the trained gaze model next to the rule, without changing what users see.

The visual service keeps returning the rule's answer (the per-frame `on_camera` from
scripts/evaluate.py). When GAZE_SHADOW_MODEL is set, it also scores every frame with the candidate
model the training pipeline promoted, and logs how the two compare: frame agreement, sustained
look-away events each would have flagged, and summaries of the input features (to notice drift
away from the training data). Nothing here may fail a request: every error is caught and logged.

GAZE_SHADOW_MODEL is one of
  gs://<bucket>/training/gaze/registry/CANDIDATE.json   the gate's pointer (recommended)
  gs://<bucket>/.../model   or a local folder           a run folder with model.joblib + run_info.json

Optional: GAZE_SHADOW_THRESHOLD, GAZE_SHADOW_MIN_S override the operating point the gate chose.
The model must be loaded with the same scikit-learn version it was trained with (see pyproject).
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

EVENT_DEFAULTS = {"min_s": 2.0, "smooth_s": 0.5, "max_frame_gap_s": 1.0}
DRIFT_COLUMNS = ["gaze_yaw_err", "gaze_pitch_err", "eye_open", "yaw", "pitch"]


# ---------------------------------------------------------------- events
# Same definition as find_events in src/training/train.py; keep the two in sync
# (tests/test_shadow.py checks the shared cases).

def find_events(t, off, min_s, smooth_s, max_frame_gap_s) -> list[tuple[float, float]]:
    """Sustained looking away: majority-smoothed off-camera stretches lasting at least min_s."""
    t, off = np.asarray(t, dtype=float), np.asarray(off, dtype=float)
    if len(t) == 0:
        return []
    half = smooth_s / 2
    lo, hi = np.searchsorted(t, t - half, "left"), np.searchsorted(t, t + half, "right")
    csum = np.concatenate([[0.0], np.cumsum(off)])
    smoothed = (csum[hi] - csum[lo]) / (hi - lo) > 0.5
    frame_dt = float(np.median(np.diff(t))) if len(t) > 1 else 0.1
    runs: list[list] = []
    for ti, is_off in zip(t, smoothed):
        if not is_off:
            if runs and runs[-1][2]:
                runs[-1][2] = False
            continue
        if runs and runs[-1][2] and ti - runs[-1][1] <= max_frame_gap_s:
            runs[-1][1] = ti
        else:
            runs.append([ti, ti, True])
    return [(a, b) for a, b, _ in runs if (b - a + frame_dt) >= min_s]


# ---------------------------------------------------------------- loading the candidate

def _gcs_uri(path: str) -> str:
    """The pipeline writes /gcs/<bucket>/... paths (Vertex's mount); outside Vertex use gs://."""
    return "gs://" + path[len("/gcs/"):] if path.startswith("/gcs/") else path


def _read_text(uri: str) -> str:
    if uri.startswith("gs://"):
        from google.cloud import storage

        bucket, _, blob = uri[len("gs://"):].partition("/")
        return storage.Client().bucket(bucket).blob(blob).download_as_text()
    return Path(uri).read_text()


def _fetch_dir(uri: str, names: tuple[str, ...]) -> Path:
    """Local folder as-is; gs:// folder copied into a temporary folder (only the named files)."""
    if not uri.startswith("gs://"):
        return Path(uri)
    from google.cloud import storage

    bucket_name, _, prefix = uri[len("gs://"):].partition("/")
    bucket = storage.Client().bucket(bucket_name)
    dest = Path(tempfile.mkdtemp(prefix="shadow_model_"))
    for n in names:
        blob = bucket.blob(f"{prefix.rstrip('/')}/{n}")
        if blob.exists():
            blob.download_to_filename(str(dest / n))
    return dest


class ShadowModel:
    def __init__(self, model, cfg: dict, version: str, threshold: float, min_s: float, source: str):
        self.model, self.cfg, self.version = model, cfg, version
        self.threshold, self.min_s, self.source = threshold, min_s, source
        self.features = list(cfg["features"])

    @classmethod
    def from_env(cls, spec=None) -> "ShadowModel | None":
        spec = os.environ.get("GAZE_SHADOW_MODEL", "").strip() if spec is None else spec
        if not spec:
            return None
        import joblib

        pointer = {}
        if spec.endswith(".json"):
            pointer = json.loads(_read_text(spec))
            model_dir = _gcs_uri(pointer["model_dir"])
        else:
            model_dir = spec
        local = _fetch_dir(model_dir, ("model.joblib", "run_info.json", "metrics.json"))
        info = json.loads((local / "run_info.json").read_text())
        chosen = {}
        if (local / "metrics.json").exists():
            chosen = ((json.loads((local / "metrics.json").read_text()).get("cv") or {})
                      .get("operating_point") or {}).get("chosen") or {}
        threshold = float(os.environ.get("GAZE_SHADOW_THRESHOLD") or pointer.get("threshold")
                          or chosen.get("threshold") or 0.5)
        min_s = float(os.environ.get("GAZE_SHADOW_MIN_S") or pointer.get("min_s") or chosen.get("min_s")
                      or EVENT_DEFAULTS["min_s"])
        return cls(joblib.load(local / "model.joblib"), info["config"], info.get("run_name", model_dir),
                   threshold, min_s, model_dir)

    def prepare(self, feat: pd.DataFrame) -> pd.DataFrame:
        """The same derived columns train.py's prepare() adds (abs_<col>)."""
        extra = {f"abs_{c}": feat[c].abs() for c in (self.cfg.get("abs_features") or []) if c in feat.columns}
        return feat.assign(**extra)

    def prob_on_camera(self, X: pd.DataFrame) -> np.ndarray:
        classes = list(self.model.classes_)
        return self.model.predict_proba(X[self.features])[:, classes.index(1)]


# ---------------------------------------------------------------- comparing with the rule

def compare(feat: pd.DataFrame, shadow: ShadowModel) -> dict:
    """Score every usable frame with the model and compare with the rule's on_camera."""
    df = shadow.prepare(feat)
    t = df["t_ms"].to_numpy() / 1000.0
    usable = df["usable"].astype(bool).to_numpy() if "usable" in df.columns else np.ones(len(df), bool)
    missing = [c for c in shadow.features if c not in df.columns]
    if missing:
        raise ValueError(f"features missing from evaluate output: {missing}")
    complete = usable & df[shadow.features].notna().all(axis=1).to_numpy()
    rule_known = df["on_camera"].notna().to_numpy() if "on_camera" in df.columns else np.zeros(len(df), bool)
    scored = complete & rule_known

    prob = np.full(len(df), np.nan)
    if complete.any():
        prob[complete] = shadow.prob_on_camera(df.loc[complete])
    model_on = prob >= shadow.threshold
    rule_on = df["on_camera"].fillna(0).astype(float).to_numpy() >= 0.5

    ev = {**EVENT_DEFAULTS, "min_s": shadow.min_s}
    ts = t[scored]
    rule_events = find_events(ts, ~rule_on[scored], ev["min_s"], ev["smooth_s"], ev["max_frame_gap_s"])
    model_events = find_events(ts, ~model_on[scored], ev["min_s"], ev["smooth_s"], ev["max_frame_gap_s"])

    def overlap(a, events):
        return any(s <= a[1] and a[0] <= e for s, e in events)

    n = int(scored.sum())
    drift = {}
    for c in DRIFT_COLUMNS:
        if c in df.columns:
            v = df.loc[usable, c].dropna()
            if len(v):
                drift[c] = {"median": round(float(v.median()), 3), "p10": round(float(v.quantile(.1)), 3),
                            "p90": round(float(v.quantile(.9)), 3)}
    return {
        "model_version": shadow.version, "threshold": shadow.threshold, "min_event_s": shadow.min_s,
        "frames": len(df), "frames_scored": n,
        "scored_share": round(n / len(df), 3) if len(df) else None,
        "frame_agreement": round(float((model_on[scored] == rule_on[scored]).mean()), 3) if n else None,
        "rule_on_camera_share": round(float(rule_on[scored].mean()), 3) if n else None,
        "model_on_camera_share": round(float(model_on[scored].mean()), 3) if n else None,
        "rule_events": len(rule_events), "model_events": len(model_events),
        "model_only_events": sum(not overlap(m, rule_events) for m in model_events),
        "rule_only_events": sum(not overlap(r, model_events) for r in rule_events),
        "model_events_s": [[round(a, 2), round(b, 2)] for a, b in model_events],
        "rule_events_s": [[round(a, 2), round(b, 2)] for a, b in rule_events],
        "features": drift,
    }
