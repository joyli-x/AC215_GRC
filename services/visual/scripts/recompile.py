"""
recompile: aggregate per-frame features (v2) and per-frame lighting into fixed time windows.

    win = recompile.run(feat, light, cfg)       # flat DataFrame, one row per window

"Face absent" is kept separate from "feature is low": measurements are NaN unless the window
has enough usable face frames, and lighting fractions are over frames that have a face.
"""
import numpy as np
import pandas as pd

from .feature_config import get

# lighting flag (from lighting.py) -> label used in quality_flags
LIGHT_FLAGS = {
    "too_bright": "overexposed",
    "too_dim": "underexposed",
    "low_contrast": "low_contrast",
    "uneven_light": "uneven_lighting",
    "backlit": "backlit",
    "hazy": "hazy",
}
LIGHT_INFO = ["face_mean", "eye_p90", "near_clip_frac", "dark_channel", "face_blue_red"]
EXPR_SKIP = ("bs__neutral", "bs_eyeBlink", "bs_eyeLook")   # blinks and gaze are not expression


def _expression_variation(u, cols, cfg):
    if not cols or len(u) < get(cfg, "min_expr_frames"):
        return np.nan
    spread = u[cols].astype(float).std(ddof=0).mean()       # mean over blendshapes of std over time
    return float(np.clip(spread / get(cfg, "expr_scale"), 0.0, 1.0))


def run(feat, light, cfg):
    W = int(round(get(cfg, "window_s") * 1000))
    fps = get(cfg, "fps")
    step = 1000.0 / fps
    expected = fps * get(cfg, "window_s")

    df = feat.copy()
    if light is not None:
        df = df.merge(light, on="t_ms", how="left", suffixes=("", "_light"))
    expr_cols = [c for c in df.columns if c.startswith("bs_") and not c.startswith(EXPR_SKIP)]
    duration_s = (df["t_ms"].max() + step) / 1000

    rows = []
    for wid, g in df.groupby(df["t_ms"] // W):
        n = len(g)
        u = g[g["usable"].astype(bool)]
        face_frac = len(u) / n
        visible = face_frac >= get(cfg, "min_face_frac")

        row = dict(window=int(wid), start=wid * W / 1000, end=min((wid + 1) * W / 1000, duration_s),
                   n_frames=n, face_frac=face_frac, face_visible=bool(visible),
                   yaw=np.nan, pitch=np.nan, roll=np.nan,
                   gaze_on_camera_ratio=np.nan, gaze_valid_frames=0, expression_variation=np.nan)
        flags = []
        if visible:
            row.update(yaw=u["yaw"].median(), pitch=u["pitch"].median(), roll=u["roll"].median())
            gc = u["on_camera"].dropna()
            row["gaze_valid_frames"] = len(gc)
            if len(gc) >= get(cfg, "min_gaze_frames"):
                row["gaze_on_camera_ratio"] = float(gc.mean())
            row["expression_variation"] = _expression_variation(u, expr_cols, cfg)
        else:
            flags.append("face_not_visible")

        # lighting: fractions over frames that have a face
        if light is not None:
            lp = g[g["face_present"].fillna(False).astype(bool)]
            for flag, label in LIGHT_FLAGS.items():
                frac = lp[flag].astype(float).mean() if len(lp) else np.nan
                row[f"{flag}_frac"] = frac
                if frac >= get(cfg, "flag_frac"):
                    flags.append(label)
            for c in LIGHT_INFO:
                row[f"{c}_mean"] = lp[c].mean() if (len(lp) and c in lp) else np.nan

        if n < 0.5 * expected:
            flags.append("partial_window")
        row["quality_flags"] = ",".join(flags)
        rows.append(row)

    return pd.DataFrame(rows)