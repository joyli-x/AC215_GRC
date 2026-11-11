"""Build the gaze training table: visual's per-frame features + where the person was looking.

Inputs
  --frames CLIP=PATH   visual's v2 output (evaluate.parquet) for one recorded clip; repeat per clip
  --labels FILE        where the person was looking; repeat for several files. Either
                       a per-person JSON (yide_gaze_labels.json), where each clip's id is
                       its file name without extension:
                         {"person": "yide", "clips": [{"file": "yide_01.mp4", "segments": [
                           {"start": 105.25, "end": 109.73, "target": "camera", "on_camera": true}, ...]}]}
                       or a CSV with one row per look:
                         clip,person,start_s,end_s,target,on_camera
                         elaine_1,elaine,0.0,5.0,camera,1

Every frame whose timestamp falls inside a labelled look gets that label; frames
outside any look (switching between targets) are dropped. --trim drops a little
from the start and end of each look, because eyes take a moment to settle.

--calibrate adds rel_<col> features: each clip's first "camera" look is used as that
person's calibration (the median of each angle over its frames is "looking at the camera"
for them), and rel_<col> = <col> - that median. The calibration frames themselves are then
dropped from the table, since they define zero and would be trivially correct, and clips
without a camera look are dropped too, so every config trained on the table sees the same
frames. Build the table once with --calibrate and use it for both raw and calibrated configs.

  uv run python make_gaze_table.py \\
      --frames yide_01_learn_fast_laptopmic=../visual/out/yide_01_learn_fast_laptopmic/evaluate.parquet \\
      --frames elaine_1=../visual/out/elaine_1/evaluate.parquet \\
      --labels labels/yide_gaze_labels.json --labels labels/elaine_gaze_labels.json \\
      --out gaze_frames.csv --calibrate
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

LABEL_COLUMNS = ["clip", "person", "start_s", "end_s", "target", "on_camera"]
CALIBRATION_TARGET = "camera"
ANGLE_COLUMNS = ["yaw", "pitch", "eye_yaw", "eye_pitch", "gaze_yaw_err", "gaze_pitch_err"]
MIN_CALIBRATION_FRAMES = 10


def labels_from_json(path: Path) -> pd.DataFrame:
    """A per-person labels JSON -> one row per look, in the CSV columns."""
    doc = json.loads(path.read_text())
    person = doc.get("person")
    rows = []
    for clip in doc.get("clips", []):
        clip_id = Path(clip["file"]).stem
        for seg in clip.get("segments", []):
            rows.append({"clip": clip_id, "person": seg.get("person", person), "start_s": float(seg["start"]),
                         "end_s": float(seg["end"]), "target": seg["target"],
                         "on_camera": int(bool(seg["on_camera"]))})
    if not rows:
        raise SystemExit(f"{path}: no clips/segments found")
    if any(r["person"] is None for r in rows):
        raise SystemExit(f"{path}: no 'person' given")
    return pd.DataFrame(rows, columns=LABEL_COLUMNS)


def load_labels(paths: list[Path]) -> pd.DataFrame:
    """Read every labels file (.json per person, or .csv) into one table of looks."""
    parts = [labels_from_json(p) if p.suffix == ".json" else pd.read_csv(p) for p in paths]
    labels = pd.concat(parts, ignore_index=True)
    dupes = labels.groupby("clip")["person"].nunique()
    if (dupes > 1).any():
        raise SystemExit(f"clips labelled under more than one person: {sorted(dupes[dupes > 1].index)}")
    return labels


def parse_frames(pairs: list[str]) -> dict[str, Path]:
    out = {}
    for pair in pairs:
        clip, sep, path = pair.partition("=")
        if not sep or not clip or not path:
            raise SystemExit(f"--frames expects CLIP=PATH, got {pair!r}")
        out[clip] = Path(path)
    return out


def label_frames(frames: pd.DataFrame, looks: pd.DataFrame, trim_s: float) -> pd.DataFrame:
    """Attach person/target/label/look number to each frame inside a (trimmed) look; drop the rest."""
    t = frames["t_ms"].to_numpy() / 1000.0
    person = pd.Series(pd.NA, index=frames.index, dtype="object")
    target = pd.Series(pd.NA, index=frames.index, dtype="object")
    label = pd.Series(pd.NA, index=frames.index, dtype="Int64")
    look_idx = pd.Series(pd.NA, index=frames.index, dtype="Int64")
    looks = looks.sort_values("start_s").reset_index(drop=True)
    for i, look in enumerate(looks.itertuples(index=False)):
        start, end = look.start_s + trim_s, look.end_s - trim_s
        if end <= start:
            continue
        inside = (t >= start) & (t < end) & label.isna().to_numpy()
        person[inside], target[inside], label[inside] = look.person, look.target, int(look.on_camera)
        look_idx[inside] = i
    out = frames.assign(t_s=t, person=person, target=target, on_camera_label=label, look=look_idx)
    return out[out["on_camera_label"].notna()].reset_index(drop=True)


def calibrate(df: pd.DataFrame, clip: str) -> pd.DataFrame | None:
    """Add rel_<col> relative to this clip's first usable camera look, and drop that look's frames.

    Uses the first camera look with at least MIN_CALIBRATION_FRAMES usable frames, so a camera
    look that's too short after trimming falls through to the next one. Returns None when no
    camera look is usable.
    """
    cols = [c for c in ANGLE_COLUMNS if c in df.columns]
    looks = sorted(df.loc[df["target"] == CALIBRATION_TARGET, "look"].unique())
    if not looks:
        print(f"  {clip}: no '{CALIBRATION_TARGET}' look to calibrate from, clip dropped")
        return None
    for i, look in enumerate(looks):
        calib = df[df["look"] == look]
        if "usable" in calib.columns:
            calib = calib[calib["usable"].astype(bool)]
        calib = calib.dropna(subset=cols)
        if len(calib) >= MIN_CALIBRATION_FRAMES:
            break
        print(f"  {clip}: camera look {i + 1} has only {len(calib)} usable frames, trying the next")
    else:
        print(f"  {clip}: no camera look with {MIN_CALIBRATION_FRAMES}+ usable frames, clip dropped")
        return None
    center = calib[cols].median()
    rest = df[df["look"] != look]
    rest = rest.assign(**{f"rel_{c}": rest[c] - center[c] for c in cols},
                       **{f"calib_{c}": center[c] for c in cols})
    offsets = ", ".join(f"{c}={center[c]:+.1f}" for c in ("gaze_yaw_err", "gaze_pitch_err") if c in center)
    left = int(rest["on_camera_label"].sum())
    print(f"  {clip}: calibrated from {len(calib)} frames ({offsets}); {len(rest)} frames kept, "
          f"{left} on camera")
    if left == 0:
        print(f"  {clip}: warning: no on-camera frames left after calibration "
              f"(record a second camera look)")
    return rest


def build(frames_by_clip: dict[str, Path], labels: pd.DataFrame, trim_s: float = 0.5,
          calibrated: bool = False) -> pd.DataFrame:
    missing = [c for c in LABEL_COLUMNS if c not in labels.columns]
    if missing:
        raise SystemExit(f"labels file is missing columns: {missing}")
    unknown = set(labels["clip"]) - set(frames_by_clip)
    if unknown:
        raise SystemExit(f"labels mention clips with no --frames file: {sorted(unknown)}")
    parts = []
    for clip, path in frames_by_clip.items():
        looks = labels[labels["clip"] == clip]
        if looks.empty:
            print(f"  {clip}: no labelled looks, skipped")
            continue
        df = label_frames(pd.read_parquet(path), looks, trim_s).assign(clip=clip)
        print(f"  {clip}: {len(df)} labelled frames ({int(df['on_camera_label'].sum())} on camera)")
        if calibrated:
            df = calibrate(df, clip)
            if df is None:
                continue
        parts.append(df)
    if not parts:
        raise SystemExit("no labelled frames: check clip names and time ranges")
    table = pd.concat(parts, ignore_index=True)
    table["on_camera_label"] = table["on_camera_label"].astype(int)
    return table


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--frames", action="append", required=True, metavar="CLIP=PATH")
    ap.add_argument("--labels", type=Path, action="append", required=True,
                    help="labels file (.json per person or .csv); repeat for several")
    ap.add_argument("--out", type=Path, required=True, help=".csv or .parquet")
    ap.add_argument("--trim", type=float, default=0.5, help="seconds dropped at each end of a look")
    ap.add_argument("--calibrate", action="store_true",
                    help="add rel_<col> features from each clip's first camera look (see above)")
    args = ap.parse_args(argv)

    table = build(parse_frames(args.frames), load_labels(args.labels), args.trim, args.calibrate)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.out.suffix == ".parquet":
        table.to_parquet(args.out, index=False)
    else:
        table.to_csv(args.out, index=False)
    print(f"wrote {args.out}: {len(table)} frames, {table['person'].nunique()} people, "
          f"{table['on_camera_label'].mean():.0%} on camera")


if __name__ == "__main__":
    main()
