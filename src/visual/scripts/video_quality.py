"""
Lighting quality per frame, measured on the FACE region (from v1 landmarks).

Debug on a clip (saves annotated frames, prints flag rates):
    uv run -m scripts.video_quality my_clip.mp4 --model models/face_landmarker.task

Thresholds for too_bright, too_dim, uneven_light and backlit were calibrated on 2026-12-07 against
the team's 21 practice clips (data/clips, labelled by eye: 19 fine, elizabeth_2 too dark, umms
backlit) plus controlled bad-lighting versions of every frame (x0.40 and x0.25 darker, x1.8
brighter, a 3:1 light ramp across the face). With these values no fine clip has a frame flagged
too dark, too bright or backlit; the darker versions are flagged 92%, the brighter 95%. See docs/lighting_calibration.md.
The src/frontend live hint (lighting.js) uses the same values; change both together.

Still uncalibrated: low_contrast, hazy, color_cast (no bad examples yet).
TODO: more skin tones and real bad-lighting clips.
"""

import argparse
from pathlib import Path

import cv2
import numpy as np
import pandas as pd

from .frames import iter_frames

THRESH = dict(
    bright_mean=175,     # face mean luma at/above this -> too bright (clipping also counts); fine clips <= ~160
    clip_val=245,        # pixel value counted as blown out
    clip_frac=0.05,      # >= this fraction of face pixels blown out -> too bright; fine clips ~0
    # Skin-tone-independent exposure: judged from the eye whites (sclera), not from skin luma.
    dim_eye=75,          # eye-white p90 at/below this ...
    dim_face=100,        # ... AND face mean luma below this -> too dim. Eye whites alone read dark when
                         # someone looks down or squints in good light; a lit face rules that out.
    ear_min=0.12,        # eye-openness ratio below this = blink/closed; eye metric skipped
    low_contrast_rel=0.35,  # (p95 - p5) / mean below this -> flat / washed-out / foggy
    uneven=0.22,         # |L-R| / (L+R) across the face -> side lighting (a 3:1 light ramp gives ~0.25)
    backlit_ratio=0.45,  # eye whites / background luma below this ...
    backlit_face=0.6,    # ... AND face mean / background mean below this (and a bright bg) -> backlit.
                         # A white wall behind a lit face gives ~0.55 for the eyes but >= 0.64 for the
                         # face; eye whites alone dip whenever someone looks down.
    backlit_bg_min=120,
    near_radius=1.5,     # "near the head" = within this many face-widths of the face center
    near_clip_frac=0.10, # >= this fraction of NEARBY pixels pure white (a window behind/beside the head) ...
                         # (ceiling lights in frame give ~0.06-0.07; a window right behind ~0.13-0.16)
    near_eye_ratio=0.7,  # ... AND eye-white level below this fraction of that bright level -> backlit
    black_val=10,        # pixel value counted as crushed black
    haze_floor=45,       # frame 1st-percentile luma at/above this: nothing is truly dark ...
    haze_dc=80,          # ... dark-channel mean at/above this (clear scenes are usually < ~40) ...
    haze_face_ratio=0.75,  # ... and the eye whites are well below a bright source -> veiling glare / haze
    # NOTE: the haze_* values were first set from one cropped frame and are UNCALIBRATED.
    # Calibrate against a control clip from the same camera before trusting `hazy`.
    cast_blue_red=1.0,   # face mean B/R at/above this -> colour cast (skin is normally R > B)
)
FLAGS = ["too_bright", "too_dim", "low_contrast", "uneven_light", "backlit", "hazy", "color_cast"]
METRICS = ["face_mean", "face_p5", "face_p95", "face_contrast", "face_rel_contrast",
           "eye_p90", "clip_frac",
           "face_clip_rgb", "bg_mean", "bg_p90", "bg_clip_frac", "near_clip_frac", "near_p97", "frame_clip_frac",
           "black_frac", "frame_p1", "dark_channel", "face_blue_red", "face_bg_ratio", "lr_asymmetry", "sharpness"]

def _face_mask(pts, shape):
    h, w = shape[:2]
    xy = (pts[:468, :2] * [w, h]).astype(np.int32)       # skip iris points
    mask = np.zeros((h, w), np.uint8)
    cv2.fillConvexPoly(mask, cv2.convexHull(xy), 255)
    return mask, xy

# MediaPipe face-mesh eye contours, and (top, bottom, corner, corner) for an openness ratio
RIGHT_EYE = [33, 7, 163, 144, 145, 153, 154, 155, 133, 173, 157, 158, 159, 160, 161, 246]
LEFT_EYE = [362, 382, 381, 380, 374, 373, 390, 249, 263, 466, 388, 387, 386, 385, 384, 398]
EYES = ((RIGHT_EYE, 159, 145, 33, 133), (LEFT_EYE, 386, 374, 362, 263))

def eye_white_level(gray, xy, T):
    """test exposure using eye sclera"""
    vals = []
    for ids, top, bot, c1, c2 in EYES:
        width = np.linalg.norm(xy[c1] - xy[c2]) + 1e-6
        if np.linalg.norm(xy[top] - xy[bot]) / width < T["ear_min"]:
            return np.nan
        poly = np.zeros(gray.shape, np.uint8)
        cv2.fillPoly(poly, [xy[ids].astype(np.int32)], 255)
        vals.append(gray[poly > 0])
    v = np.concatenate(vals)
    return float(np.percentile(v, 90)) if v.size >= 20 else np.nan

def frame_metrics(rgb, pts, T=THRESH):
    """Metrics + flags for one frame, or None if the face region is too small."""
    h, w = rgb.shape[:2]
    if w > 480:                                          # speed: lighting doesn't need full-res
        rgb = cv2.resize(rgb, (480, int(h * 480 / w)))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    mask, xy = _face_mask(pts, gray.shape)
    face = gray[mask > 0]
    if face.size < 100:
        return None

    p5, p95 = np.percentile(face, [5, 95])
    mean = float(face.mean())
    clip = float((face >= T["clip_val"]).mean())

    cx = int(xy[:, 0].mean())                            # split face at its horizontal center
    lm, rm = mask.copy(), mask.copy()
    lm[:, cx:] = 0
    rm[:, :cx] = 0
    l = gray[lm > 0].mean() if lm.any() else mean
    r = gray[rm > 0].mean() if rm.any() else mean
    asym = float(abs(l - r) / (l + r + 1e-6))

    # light sources near the head matter more than ones across the room
    bw = float(xy[:, 0].max() - xy[:, 0].min())
    yy, xx = np.ogrid[:gray.shape[0], :gray.shape[1]]
    zone = ((xx - xy[:, 0].mean()) ** 2 + (yy - xy[:, 1].mean()) ** 2
            <= (T["near_radius"] * bw) ** 2) & (mask == 0)
    near = gray[zone]
    near_clip = float((near >= T["clip_val"]).mean()) if near.size else 0.0
    near_p97 = float(np.percentile(near, 97)) if near.size else np.nan

    eye = eye_white_level(gray, xy, T)

    # any RGB channel clipped (skin often blows out in one channel before luma does)
    face_clip_rgb = float((rgb[mask > 0].max(axis=1) >= T["clip_val"]).mean())

    bg = gray[mask == 0]
    bg_mean = float(bg.mean()) if bg.size else np.nan
    bg_p90 = float(np.percentile(bg, 90)) if bg.size else np.nan
    bg_clip = float((bg >= T["clip_val"]).mean()) if bg.size else 0.0
    ratio = mean / (bg_mean + 1e-6) if bg.size else np.nan
    frame_clip = float((gray >= T["clip_val"]).mean())
    black = float((gray <= T["black_val"]).mean())

    # haze / veiling glare: strong light scatters in the lens, lifting blacks and tinting blue
    frame_p1 = float(np.percentile(gray, 1))                      # shadow floor
    dark_channel = float(cv2.erode(rgb.min(axis=2), np.ones((15, 15), np.uint8)).mean())
    fm = rgb[mask > 0].mean(axis=0)
    face_blue_red = float(fm[2] / (fm[0] + 1e-6))                 # skin is normally R > B
    sharp = float(cv2.Laplacian(gray, cv2.CV_64F)[mask > 0].var())

    m = dict(face_mean=mean, face_p5=float(p5), face_p95=float(p95),
             face_contrast=float(p95 - p5),
             face_rel_contrast=float((p95 - p5) / (mean + 1e-6)), eye_p90=eye, clip_frac=clip,
             face_clip_rgb=face_clip_rgb, bg_mean=bg_mean, bg_p90=bg_p90,
             bg_clip_frac=bg_clip, near_clip_frac=near_clip, near_p97=near_p97,
             frame_clip_frac=frame_clip, black_frac=black,
             frame_p1=frame_p1, dark_channel=dark_channel, face_blue_red=face_blue_red,
             face_bg_ratio=float(ratio), lr_asymmetry=asym, sharpness=sharp)
    m["too_bright"] = mean >= T["bright_mean"] or clip >= T["clip_frac"]
    m["too_dim"] = bool(eye <= T["dim_eye"] and mean < T["dim_face"])   # NaN (blink) -> False
    m["low_contrast"] = bool((p95 - p5) / (mean + 1e-6) < T["low_contrast_rel"])
    m["uneven_light"] = asym >= T["uneven"]
    # backlit: face much darker than the background, either by mean ratio, or because a
    # big chunk of the background is pure white and the face sits well below it
    ratio_rule = bool(bg.size and eye < T["backlit_ratio"] * bg_mean and mean < T["backlit_face"] * bg_mean
                      and bg_mean > T["backlit_bg_min"])
    clip_rule = bool(near.size and near_clip >= T["near_clip_frac"]
                     and eye < T["near_eye_ratio"] * near_p97)
    m["backlit"] = ratio_rule or clip_rule
    m["color_cast"] = face_blue_red >= T["cast_blue_red"]
    m["hazy"] = bool(bg.size and frame_p1 >= T["haze_floor"] and dark_channel >= T["haze_dc"]
                     and eye < T["haze_face_ratio"] * bg_p90)
    return m

def run(video_path, lm_df, fps, T=THRESH):
    """One row per row of lm_df (the v1 output), aligned on t_ms."""
    rows = []
    frames = iter(iter_frames(video_path, fps))
    for _, r in lm_df.iterrows():
        t_ms, rgb = next(frames)
        if t_ms != int(r["t_ms"]):
            raise ValueError(f"frame/landmark misalignment at {t_ms} vs {r['t_ms']}: "
                             "v0 settings changed since v1 was cached? rerun v1")
        m = frame_metrics(rgb, np.asarray(r["landmarks"]), T) if r["detected"] else None
        row = dict(t_ms=t_ms, face_present=m is not None)
        if m is None:
            row.update({k: np.nan for k in METRICS}, **{f: False for f in FLAGS})
        else:
            row.update(m)
        rows.append(row)
    return pd.DataFrame(rows)

def window_summary(light, window_ms):
    """Aggregate per window for v3. Flag fractions are over frames WITH a face."""
    g = light.assign(win=light["t_ms"] // window_ms).groupby("win")
    present = g["face_present"].sum().replace(0, np.nan)
    out = pd.DataFrame({
        "window_start_ms": g["t_ms"].min().index * window_ms,
        "face_mean_mean": g["face_mean"].mean(),
        "face_contrast_mean": g["face_contrast"].mean(),
        "eye_p90_mean": g["eye_p90"].mean(),
        "clip_frac_mean": g["clip_frac"].mean(),
        "bg_clip_frac_mean": g["bg_clip_frac"].mean(),
        "near_clip_frac_mean": g["near_clip_frac"].mean(),
        "frame_clip_frac_mean": g["frame_clip_frac"].mean(),
        "dark_channel_mean": g["dark_channel"].mean(),
        "face_blue_red_mean": g["face_blue_red"].mean(),
    })
    for f in FLAGS:
        out[f"{f}_frac"] = g[f].sum() / present
    return out.reset_index(drop=True)


# ------------------------------------------------------------------ debug
if __name__ == "__main__":
    from . import landmarks
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--fps", type=int, default=10)
    ap.add_argument("--model", default="models/face_landmarker.task")
    ap.add_argument("--out", default="debug_out")
    a = ap.parse_args()
    Path(a.out).mkdir(exist_ok=True)

    lm = landmarks.run(a.video, a.model, a.fps)
    df = run(a.video, lm, a.fps)
    p = df[df.face_present]
    print(f"video: {a.video}")
    print(f"face present: {len(p)}/{len(df)} frames")
    print(p[METRICS].describe().loc[["mean", "min", "max"]].T.round(2).to_string())
    for f in FLAGS:
        print(f"{f:14s} {p[f].mean():.0%} of face frames")

    picks = set(np.linspace(0, len(df) - 1, 6, dtype=int))
    for i, (t_ms, rgb) in enumerate(iter_frames(a.video, a.fps)):
        if i in picks and df.loc[i, "face_present"]:
            img = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
            mask, _ = _face_mask(np.asarray(lm.loc[i, "landmarks"]), img.shape)
            cnt, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            cv2.drawContours(img, cnt, -1, (0, 255, 255), 2)
            on = [f for f in FLAGS if df.loc[i, f]]
            txt = f"mean={df.loc[i,'face_mean']:.0f} clip={df.loc[i,'clip_frac']:.0%} {','.join(on) or 'ok'}"
            cv2.putText(img, txt, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)
            cv2.imwrite(f"{a.out}/lighting_{i:04d}.jpg", img)
    print(f"annotated frames saved to {a.out}/ (yellow outline = measured face region)")