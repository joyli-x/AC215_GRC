"""Build the gaze training table: visual's per-frame features + where the person was looking.

Inputs
  --frames CLIP=PATH   visual's v2 output (evaluate.parquet) for one recorded clip; repeat per clip
  --labels LABELS.csv  one row per scripted look, from the recording script:
                         clip,person,start_s,end_s,target,on_camera
                         elaine_1,elaine,0.0,5.0,camera,1
                         elaine_1,elaine,5.0,10.0,top_left,0

Every frame whose timestamp falls inside a labelled look gets that label; frames
outside any look (switching between targets) are dropped. --trim drops a little
from the start and end of each look, because eyes take a moment to settle.

  uv run python make_gaze_table.py \\
      --frames elaine_1=../visual/out/elaine_1/evaluate.parquet \\
      --frames kefan_1=../visual/out/kefan_1/evaluate.parquet \\
      --labels gaze_labels.csv --out gaze_frames.csv
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

LABEL_COLUMNS = ["clip", "person", "start_s", "end_s", "target", "on_camera"]


def parse_frames(pairs: list[str]) -> dict[str, Path]:
    out = {}
    for pair in pairs:
        clip, sep, path = pair.partition("=")
        if not sep or not clip or not path:
            raise SystemExit(f"--frames expects CLIP=PATH, got {pair!r}")
        out[clip] = Path(path)
    return out


def label_frames(frames: pd.DataFrame, looks: pd.DataFrame, trim_s: float) -> pd.DataFrame:
    """Attach person/target/label to each frame inside a (trimmed) look; drop the rest."""
    t = frames["t_ms"].to_numpy() / 1000.0
    person = pd.Series(pd.NA, index=frames.index, dtype="object")
    target = pd.Series(pd.NA, index=frames.index, dtype="object")
    label = pd.Series(pd.NA, index=frames.index, dtype="Int64")
    for look in looks.itertuples(index=False):
        start, end = look.start_s + trim_s, look.end_s - trim_s
        if end <= start:
            continue
        inside = (t >= start) & (t < end) & label.isna().to_numpy()
        person[inside], target[inside], label[inside] = look.person, look.target, int(look.on_camera)
    out = frames.assign(t_s=t, person=person, target=target, on_camera_label=label)
    return out[out["on_camera_label"].notna()].reset_index(drop=True)


def build(frames_by_clip: dict[str, Path], labels: pd.DataFrame, trim_s: float = 0.5) -> pd.DataFrame:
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
        parts.append(df)
    if not parts:
        raise SystemExit("no labelled frames: check clip names and time ranges")
    table = pd.concat(parts, ignore_index=True)
    table["on_camera_label"] = table["on_camera_label"].astype(int)
    return table


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--frames", action="append", required=True, metavar="CLIP=PATH")
    ap.add_argument("--labels", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True, help=".csv or .parquet")
    ap.add_argument("--trim", type=float, default=0.5, help="seconds dropped at each end of a look")
    args = ap.parse_args(argv)

    table = build(parse_frames(args.frames), pd.read_csv(args.labels), args.trim)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.out.suffix == ".parquet":
        table.to_parquet(args.out, index=False)
    else:
        table.to_csv(args.out, index=False)
    print(f"wrote {args.out}: {len(table)} frames, {table['person'].nunique()} people, "
          f"{table['on_camera_label'].mean():.0%} on camera")


if __name__ == "__main__":
    main()
