"""Can reading be told apart from eye contact by how the eyes MOVE, when single frames can't?

Per frame, reading a screen next to the camera looks almost like eye contact (same gaze angles,
same eye openness). But reading moves the eyes in a rhythm: small steps along a line, then a
jump back to the start of the next one. Looking at the camera is still. This script cuts every
labelled look into short windows and compares two kinds of window features:

  still   what single frames already give, averaged over the window
          (gaze angles, eye angles, eye openness)
  motion  how the eyes moved during the window
          (spread and speed of horizontal/vertical eye angle, big jumps, direction changes)
  spread  only the spread part of motion, which doesn't depend on frame rate: the check that
          motion results aren't just picking up whose recording had which frame rate

then trains logistic regression on still / motion / both, holding out one person at a time,
and reports balanced accuracy per held-out person for "reading vs eye contact".

--relative measures every window against the same clip's first camera look (a calibration
look, like a "look at the camera" step at the start of a session): motion features become
log(feature / the calibration look's value) and still features become differences from it.
People's eyes jitter by different amounts even when still, so absolute motion levels don't
transfer between people; relative ones might. The calibration windows are left out of the
evaluation, and clips without a camera look are dropped.

Input is the table from make_gaze_table.py (no --calibrate needed):

  uv run python reading_over_time.py --data gaze_frames_raw.csv --out outputs/reading
  uv run --with matplotlib python reading_over_time.py --data gaze_frames_raw.csv --out outputs/reading --plot
  uv run python reading_over_time.py --data gaze_frames_raw.csv --out outputs/reading_rel --relative

Writes windows.csv (one row per window), results.json, and with --plot, traces.png (one person's
eye angle over time while reading vs while looking at the camera).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import balanced_accuracy_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

STILL = ["mean_gaze_yaw_err", "mean_gaze_pitch_err", "mean_eye_yaw", "mean_eye_pitch", "mean_eye_open"]
MOTION = ["std_eye_yaw", "std_eye_pitch", "range_eye_yaw", "speed_eye_yaw", "speed_eye_pitch",
          "p90_speed_eye_yaw", "jumps_per_s", "turns_per_s"]
# Spread only: how far the eyes range within the window. Unlike speeds and jump counts, this
# doesn't change with frame rate (jitter between frames looks faster when frames are closer
# together), and frame rate differs between people's recordings.
SPREAD = ["std_eye_yaw", "std_eye_pitch", "range_eye_yaw"]
JUMP_DEG_PER_S = 20.0      # horizontal eye speed counted as a jump (e.g. back to the start of a line);
                           # reading next to the camera moves the eyes only a few degrees (see --jump)
MIN_FRAMES = 6             # a window needs at least this many valid frames


def windows_for_segment(seg: pd.DataFrame, win_s: float, step_s: float, jump: float) -> list[dict]:
    """Sliding windows over one continuous look (frames already sorted by time)."""
    t = seg["t_s"].to_numpy()
    rows = []
    start = t[0]
    while start + win_s <= t[-1] + 1e-9:
        w = seg[(t >= start) & (t < start + win_s)].dropna(subset=["eye_yaw", "eye_pitch"])
        if len(w) >= MIN_FRAMES:
            rows.append(window_features(w, jump))
        start += step_s
    return rows


def window_features(w: pd.DataFrame, jump: float = JUMP_DEG_PER_S) -> dict:
    t = w["t_s"].to_numpy()
    yaw, pitch = w["eye_yaw"].to_numpy(), w["eye_pitch"].to_numpy()
    dt = np.diff(t)
    dt[dt <= 0] = np.nan
    v_yaw, v_pitch = np.diff(yaw) / dt, np.diff(pitch) / dt          # degrees per second
    duration = max(t[-1] - t[0], 1e-6)
    moving = v_yaw[np.abs(v_yaw) > 5.0]                               # ignore jitter when counting turns
    turns = int(np.sum(np.diff(np.sign(moving)) != 0)) if len(moving) > 1 else 0
    return {
        "mean_gaze_yaw_err": w["gaze_yaw_err"].mean(), "mean_gaze_pitch_err": w["gaze_pitch_err"].mean(),
        "mean_eye_yaw": yaw.mean(), "mean_eye_pitch": pitch.mean(), "mean_eye_open": w["eye_open"].mean(),
        "std_eye_yaw": yaw.std(), "std_eye_pitch": pitch.std(), "range_eye_yaw": np.ptp(yaw),
        "speed_eye_yaw": np.nanmean(np.abs(v_yaw)), "speed_eye_pitch": np.nanmean(np.abs(v_pitch)),
        "p90_speed_eye_yaw": np.nanpercentile(np.abs(v_yaw), 90),
        "jumps_per_s": np.sum(np.abs(v_yaw) > jump) / duration,
        "turns_per_s": turns / duration,
        "fps": (len(w) - 1) / duration,
    }


def build_windows(table: pd.DataFrame, targets: list[str], win_s: float, step_s: float,
                  jump: float = JUMP_DEG_PER_S) -> pd.DataFrame:
    table = table[table["target"].isin(targets)]
    if "usable" in table.columns:
        table = table[table["usable"].astype(bool)]
    seg_cols = ["clip", "look"] if "look" in table.columns else ["clip", "target"]
    rows = []
    for _, seg in table.sort_values("t_s").groupby(seg_cols):
        info = {"person": seg["person"].iloc[0], "clip": seg["clip"].iloc[0], "target": seg["target"].iloc[0],
                "look": seg["look"].iloc[0] if "look" in seg.columns else 0}
        rows += [{**info, **f} for f in windows_for_segment(seg, win_s, step_s, jump)]
    return pd.DataFrame(rows)


def make_relative(win: pd.DataFrame, calib_target: str) -> pd.DataFrame:
    """Express each window relative to its clip's first camera look, and drop that look's windows.

    Motion features become log(value / calibration median) (so 0 = "moves as much as when looking
    at the camera", +0.7 = twice as much); counts (jumps, turns per second), which are often 0
    while looking at the camera, and still features become value - calibration median.
    """
    counts = ["jumps_per_s", "turns_per_s"]
    motion_cols = [c for c in MOTION if c not in counts]
    still_cols = STILL + counts
    out = []
    for clip, w in win.groupby("clip"):
        cam = w[w["target"] == calib_target]
        if cam.empty:
            print(f"  {clip}: no {calib_target} look to calibrate from, clip dropped")
            continue
        first = cam["look"].min()
        base = cam[cam["look"] == first]
        rest = w[~((w["target"] == calib_target) & (w["look"] == first))].copy()
        eps = 1e-3
        for c in motion_cols:
            rest[c] = np.log((rest[c] + eps) / (base[c].median() + eps))
        for c in still_cols:
            rest[c] = rest[c] - base[c].median()
        rest["calibration_windows"] = len(base)
        out.append(rest)
    if not out:
        raise SystemExit("no clip has a camera look to calibrate from")
    rel = pd.concat(out, ignore_index=True)
    for p in sorted(win["person"].unique()):
        left = rel.loc[rel["person"] == p, "target"].value_counts().to_dict()
        if left.get(calib_target, 0) == 0:
            print(f"  {p}: no {calib_target} windows left after calibration (needs a second camera look); "
                  f"can't be scored")
    return rel


def leave_one_person_out(win: pd.DataFrame, features: list[str], positive: str) -> dict:
    """Balanced accuracy for each held-out person; every person and both classes weighted equally."""
    y = (win["target"] == positive).astype(int).to_numpy()
    people = sorted(p for p in win["person"].unique()
                    if win.loc[win["person"] == p, "target"].nunique() == 2)   # needs both classes to score
    out = {}
    for held in people:
        tr, te = win["person"] != held, win["person"] == held
        if len(set(y[tr])) < 2:
            continue
        # weight: each (person, class) cell gets the same total weight
        cell = win.loc[tr, "person"] + "|" + win.loc[tr, "target"]
        w = (1.0 / cell.map(cell.value_counts())).to_numpy()
        model = make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000))
        model.fit(win.loc[tr, features], y[tr], logisticregression__sample_weight=w)
        out[held] = round(float(balanced_accuracy_score(y[te], model.predict(win.loc[te, features]))), 3)
    vals = list(out.values())
    return {"per_person": out, "mean": round(float(np.mean(vals)), 3) if vals else None,
            "std": round(float(np.std(vals)), 3) if vals else None}


def plot_traces(table: pd.DataFrame, reading: str, still: str, path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    both = [p for p in table["person"].unique()
            if {reading, still} <= set(table.loc[table["person"] == p, "target"])]
    if not both:
        print("  no person has both targets; no plot")
        return
    person = both[0]
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.2), sharey=True)
    for ax, target in zip(axes, (still, reading)):
        seg = table[(table["person"] == person) & (table["target"] == target)].sort_values("t_s")
        seg = seg[seg["look"] == seg["look"].iloc[0]] if "look" in seg.columns else seg
        seg = seg[seg["t_s"] < seg["t_s"].iloc[0] + 6]
        ax.plot(seg["t_s"] - seg["t_s"].iloc[0], seg["eye_yaw"], marker=".", lw=1)
        ax.set_title(f"{person}: {target.replace('_', ' ')}")
        ax.set_xlabel("seconds")
    axes[0].set_ylabel("horizontal eye angle (deg)")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    print(f"  wrote {path}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, required=True, help="gaze_frames_raw.csv from make_gaze_table.py")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--reading", default="screen_script", help="target that counts as reading")
    ap.add_argument("--still", default="camera", help="target it is compared with")
    ap.add_argument("--window", type=float, default=2.0, help="window length in seconds")
    ap.add_argument("--step", type=float, default=0.5, help="window step in seconds")
    ap.add_argument("--plot", action="store_true", help="also write traces.png (needs matplotlib)")
    ap.add_argument("--relative", action="store_true",
                    help="measure windows relative to each clip's first camera look (see above)")
    ap.add_argument("--jump", type=float, default=JUMP_DEG_PER_S,
                    help="horizontal eye speed (deg/s) counted as a jump")
    args = ap.parse_args(argv)

    table = pd.read_csv(args.data) if args.data.suffix != ".parquet" else pd.read_parquet(args.data)
    win = build_windows(table, [args.reading, args.still], args.window, args.step, args.jump)
    if win.empty:
        raise SystemExit("no windows: check target names and that looks are longer than --window")
    raw_win = win
    if args.relative:
        win = make_relative(win, args.still)
    args.out.mkdir(parents=True, exist_ok=True)
    win.to_csv(args.out / "windows.csv", index=False)

    mode = " (relative to each clip's first camera look)" if args.relative else ""
    print(f"{len(win)} windows of {args.window:g}s, {args.reading} vs {args.still}{mode}")
    counts = win.groupby(["person", "target"]).size().unstack(fill_value=0)
    print(counts.to_string())
    print("\nframes per second (median per person):")
    print(win.groupby("person")["fps"].median().round(1).to_string())

    med = win.groupby(["person", "target"])[["std_eye_yaw", "speed_eye_yaw", "jumps_per_s", "mean_eye_open"]] \
             .median().round(2)
    label = ("relative to calibration look: spread/speed as log ratio (0 = same as looking at the camera, "
             "+0.69 = twice as much), jumps and eye openness as differences"
             if args.relative else "per window")
    print(f"\nmedian {label}:\n" + med.to_string())

    results = {"windows": len(win), "window_s": args.window, "reading": args.reading, "still": args.still,
               "relative": args.relative, "jump_deg_per_s": args.jump,
               "counts": counts.to_dict(), "medians": {f"{p}|{t}": r for (p, t), r in med.to_dict("index").items()}}
    print(f"\nreading ({args.reading}) vs eye contact ({args.still}), one person held out at a time:")
    for name, feats in (("still only", STILL), ("motion only", MOTION), ("still + motion", STILL + MOTION),
                        ("still + spread", STILL + SPREAD)):
        r = leave_one_person_out(win, feats, args.reading)
        results[name] = r
        per = "  ".join(f"{p} {v:.2f}" for p, v in r["per_person"].items())
        print(f"  {name:15s} balanced acc {r['mean']:.2f} ± {r['std']:.2f}   ({per})")
    (args.out / "results.json").write_text(json.dumps(results, indent=2, default=float))
    print(f"\nwrote {args.out / 'windows.csv'} and {args.out / 'results.json'}")

    if args.plot:
        plot_traces(table, args.reading, args.still, args.out / "traces.png")
    del raw_win


if __name__ == "__main__":
    main()
