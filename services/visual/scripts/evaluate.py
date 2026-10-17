"""
evaluate: per-frame features from the raw v1 output.

    feat = evaluate.run(v1_df, cfg, aspect=1920/1080)   # flat DataFrame, one row per v1 row

Conventions (all in the IMAGE frame, un-mirrored video):
    yaw    > 0  nose points toward image-right        (degrees)
    pitch  > 0  nose points up
    roll   > 0  top of head tilts toward image-right  (clockwise on screen)
    eye_h  > 0  iris is toward image-right, eye_v > 0 iris is up (fractions of half eye width)

Head pose comes from MediaPipe's facial transformation matrix, assuming its camera space is
OpenGL-like (x right, y up, the frontal face looks along +z). Cross-checks the yaw/pitch
signs against nose position and raises a quality flag if they look flipped.

Every NaN means "not measurable in this frame", never "low value".
"""
import numpy as np
import pandas as pd

from .feature_config import get

NOSE = 1
# image-left to image-right corners, lids and iris centre for each eye
EYES = (
    dict(left=33, right=133, top=159, bottom=145, iris=468),    # subject's right eye (image left)
    dict(left=362, right=263, top=386, bottom=374, iris=473),   # subject's left eye (image right)
)

NUMERIC = ["face_cx", "face_cy", "face_w", "face_h", "out_frac",
           "yaw", "pitch", "roll", "nose_off_x", "nose_off_y",
           "eye_h", "eye_v", "eye_open", "eye_yaw", "eye_pitch",
           "bearing_x", "bearing_y", "gaze_yaw_err", "gaze_pitch_err", "on_camera"]


def head_pose(M):
    """(yaw, pitch, roll) in degrees from a 4x4 transform (scale is removed)."""
    R = np.asarray(M, dtype=float)[:3, :3]
    R = R / (np.linalg.norm(R, axis=0, keepdims=True) + 1e-12)
    yaw = np.degrees(np.arctan2(R[0, 2], R[2, 2]))                 # azimuth of the nose direction
    pitch = np.degrees(np.arctan2(R[1, 2], np.hypot(R[0, 2], R[2, 2])))   # elevation of the nose
    roll = np.degrees(np.arctan2(R[0, 1], R[1, 1]))                # tilt of the "up" vector
    return float(yaw), float(pitch), float(roll)


def _eye(P, e):
    """(h, v, openness) for one eye. P is in units where x and y are equal length."""
    cl, cr = P[e["left"]], P[e["right"]]
    axis = cr - cl
    width = np.linalg.norm(axis)
    if width < 1e-9:
        return np.nan, np.nan, np.nan
    u = axis / width                          # along the eye, roll-invariant
    n = np.array([u[1], -u[0]])               # "up" in image coordinates (y points down)
    mid = (cl + cr) / 2
    lid = (P[e["top"]] + P[e["bottom"]]) / 2
    h = float(np.dot(P[e["iris"]] - mid, u) / (width / 2))
    v = float(np.dot(P[e["iris"]] - lid, n) / (width / 2))
    openness = float(np.linalg.norm(P[e["top"]] - P[e["bottom"]]) / width)
    return h, v, openness


def run(lm_df, cfg, aspect=None):
    aspect = float(aspect or get(cfg, "frame_aspect"))
    tan_h = np.tan(np.radians(get(cfg, "camera_hfov_deg")) / 2)
    tan_v = tan_h / aspect
    gain = get(cfg, "eye_gain")
    min_w, max_out, ear_min = get(cfg, "min_face_w"), get(cfg, "max_out_frac"), get(cfg, "ear_min")
    yaw_tol, pitch_tol = get(cfg, "gaze_yaw_deg"), get(cfg, "gaze_pitch_deg")

    rows, bs_rows = [], []
    for r in lm_df.itertuples(index=False):
        row = {k: np.nan for k in NUMERIC}
        row.update(t_ms=int(r.t_ms), detected=bool(r.detected), usable=False)
        bs_rows.append(dict(r.blendshapes) if r.detected and r.blendshapes else {})

        if r.detected:
            pts = np.asarray(r.landmarks, dtype=float)
            xy = pts[:468, :2]
            (xmin, ymin), (xmax, ymax) = xy.min(0), xy.max(0)
            fw, fh = xmax - xmin, ymax - ymin
            cx, cy = (xmin + xmax) / 2, (ymin + ymax) / 2
            out = float(np.mean((xy[:, 0] < 0) | (xy[:, 0] > 1) | (xy[:, 1] < 0) | (xy[:, 1] > 1)))
            row.update(face_cx=cx, face_cy=cy, face_w=fw, face_h=fh, out_frac=out)
            row["usable"] = bool(out <= max_out and fw >= min_w)

        if row["usable"]:
            yaw, pitch, roll = head_pose(r.matrix)
            row.update(yaw=yaw, pitch=pitch, roll=roll,
                       nose_off_x=(pts[NOSE, 0] - cx) / fw, nose_off_y=(pts[NOSE, 1] - cy) / fh)

            P = pts[:, :2] * np.array([aspect, 1.0])      # equal-length axes for angle geometry
            eyes = [_eye(P, e) for e in EYES]
            row["eye_open"] = float(np.nanmean([e[2] for e in eyes]))
            if all(e[2] >= ear_min for e in eyes):         # skip blinks / closed eyes
                h = np.mean([e[0] for e in eyes])
                v = np.mean([e[1] for e in eyes])
                eye_yaw = np.degrees(np.arcsin(np.clip(gain * h, -1, 1)))
                eye_pitch = np.degrees(np.arcsin(np.clip(gain * v, -1, 1)))
                # where the face sits relative to the optical axis: someone at the right edge
                # must look left to look at the lens
                bx = np.degrees(np.arctan((cx - 0.5) * 2 * tan_h))
                by = np.degrees(np.arctan((0.5 - cy) * 2 * tan_v))
                yaw_err = yaw + eye_yaw + bx
                pitch_err = pitch + eye_pitch + by
                row.update(eye_h=h, eye_v=v, eye_yaw=eye_yaw, eye_pitch=eye_pitch,
                           bearing_x=bx, bearing_y=by,
                           gaze_yaw_err=yaw_err, gaze_pitch_err=pitch_err,
                           on_camera=float(abs(yaw_err) <= yaw_tol and abs(pitch_err) <= pitch_tol))
        rows.append(row)

    feat = pd.DataFrame(rows)
    bs = pd.DataFrame(bs_rows).add_prefix("bs_")           # empty dict rows become NaN
    return pd.concat([feat, bs], axis=1)