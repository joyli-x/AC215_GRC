"""Serve only an immutable, gate-approved release. Rule mode remains the default.

GAZE_MODEL_MANIFEST points to this pipeline run's release.json, never CANDIDATE.json.
An invalid release blocks readiness; per-video inference errors fall back to the rule
and are included in the response so degraded serving is visible.
"""
import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn

import shadow
from config import cfg
from scripts import aggregate, recompile


class ModelServer:
    def __init__(self):
        self.mode = os.environ.get("GAZE_SERVING_MODE", "rule")
        self.model = None
        self.error = None
        try:
            if self.mode not in {"rule", "model"}:
                raise ValueError("GAZE_SERVING_MODE must be rule or model")
            if self.mode == "model":
                uri = os.environ["GAZE_MODEL_MANIFEST"]
                release = json.loads(shadow._read_text(uri))
                if release.get("status") != "approved" or not release.get("run_id"):
                    raise ValueError("A gate-approved release with a run_id is required")
                if not release.get("checks") or not all(c.get("passed") is True for c in release["checks"]):
                    raise ValueError("Release must contain passing promotion checks")
                local = shadow._fetch_dir(release["model_dir"], ("model.joblib", "run_info.json", "metrics.json"))
                for name in ("model.joblib", "run_info.json", "metrics.json"):
                    digest = hashlib.sha256((local / name).read_bytes()).hexdigest()
                    if digest != release["sha256"].get(name):
                        raise ValueError(f"Artifact checksum mismatch: {name}")
                info = json.loads((local / "run_info.json").read_text())
                if info.get("versions", {}).get("scikit-learn") != sklearn.__version__:
                    raise ValueError("Training and serving scikit-learn versions must match")
                self.model = shadow.ShadowModel.from_env(str(local))
                self.model.threshold = float(release["threshold"])
                self.model.min_s = float(release["min_s"])
                if not 0 <= self.model.threshold <= 1 or not np.isfinite(self.model.threshold):
                    raise ValueError("Invalid model probability threshold")
                if not np.isfinite(self.model.min_s) or self.model.min_s <= 0:
                    raise ValueError("Invalid event length")
                self.model.version = release["run_id"]
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            self.model = None

    def status(self):
        return {"mode": self.mode, "version": self.model.version if self.model else "rule-12-15",
                "ready": self.error is None, "error": self.error}

    def apply(self, result, out_dir):
        metadata = self.status()
        if self.mode != "model" or self.model is None:
            return {**result, "gaze_model": {**metadata, "mode": "rule"}}
        try:
            out_dir = Path(out_dir)
            features = self.model.prepare(pd.read_parquet(out_dir / "evaluate.parquet"))
            valid = features["usable"].astype(bool) & features[self.model.features].notna().all(axis=1)
            if not valid.any():
                raise ValueError("No frames have all required model features")
            features["on_camera"] = np.nan
            probability = self.model.prob_on_camera(features.loc[valid])
            if not np.isfinite(probability).all():
                raise ValueError("Non-finite model probabilities")
            features.loc[valid, "on_camera"] = (probability >= self.model.threshold).astype(float)
            # Keep the raw features unchanged for training/baseline comparisons.
            light = pd.read_parquet(out_dir / "video_quality.parquet")
            windows = recompile.run(features, light, cfg)
            final = aggregate.run(windows, features, cfg, session_id=result["session_id"])
            return {**final, "gaze_model": metadata}
        except Exception as exc:
            return {**result, "gaze_model": {**metadata, "mode": "rule", "ready": False,
                    "error": f"Model inference fell back to the rule: {type(exc).__name__}: {exc}"}}
