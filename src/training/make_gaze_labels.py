"""Write gaze_labels.csv rows for one scripted recording, from its transcript.

The person says where they're about to look ("camera", "top left", "bottom right", "notes",
...), then looks there for ~5 s. We find those cue phrases in the audio service's word
timestamps; each look runs from the end of its cue to the start of the next cue. Trimming for
eye movement is left to make_gaze_table.py --trim, so ranges here are untrimmed.

Directions are the PERSON's own left and right, as they said them. In the (unmirrored) video,
the person's left is on the right side of the image.

Output, by --out's extension:
  .json  the per-person labels file (same shape as yide_gaze_labels.json); the clip is added,
         or replaced if it's already there. Run it once per clip into <person>_gaze_labels.json.
  .csv   rows appended:  clip,person,start_s,end_s,target,on_camera

  uv run python make_gaze_labels.py /tmp/gaze_transcripts/zhuoying_clip_1.json \\
      --video zhuoying_clip_1.mp4 --person zhuoying --out labels/zhuoying_gaze_labels.json
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

# Spoken cue -> target name. Longest phrases are matched first, so "top left" wins over "left".
CUES = {
    "top left": "top_left", "top right": "top_right",
    "bottom left": "bottom_left", "bottom right": "bottom_right",
    "camera": "camera",
    "screen": "screen_script",   # reading notes/a script on the screen (as in Yide's clips): off camera
    "desk note": "desk_note", "desk notes": "desk_note", "desk node": "desk_note", "desk": "desk_note",
    "notes": "desk_note", "note": "desk_note", "node": "desk_note", "nodes": "desk_note",  # Whisper often hears "node"
    "side": "side", "wall": "side",
}
END_WORDS = {"done", "finished", "stop"}
ON_CAMERA = {"camera"}  # only looking into the lens counts; reading the screen does not (team rule)
LAST_LOOK_S = 5.0    # the final look has no next cue: assume the scripted hold
MAX_LOOK_S = 7.0     # cap a look if someone lingers before the next cue
MIN_LOOK_S = 1.5     # anything shorter can't survive --trim, so skip it
COLUMNS = ["clip", "person", "start_s", "end_s", "target", "on_camera"]

# Each cue as a token sequence, longest first
_CUE_TOKENS = sorted(((tuple(phrase.split()), target) for phrase, target in CUES.items()),
                     key=lambda c: -len(c[0]))


def tokens(word: str) -> list[str]:
    """'Top-left,' -> ['top', 'left'];  'Notes.' -> ['notes']"""
    return [t for t in re.split(r"[^a-z]+", word.lower()) if t]


def find_cues(words: list[dict]) -> list[tuple[str, float, float]]:
    """(target, start, end) for each spoken cue, in the order spoken; also END_WORDS as 'END'."""
    # Flatten to tokens that keep their word's timing (a hyphenated word gives two tokens)
    toks = []
    for w in words:
        if "start" not in w or "end" not in w:
            continue  # WhisperX could not align this word
        toks += [(t, w["start"], w["end"]) for t in tokens(w["word"])]
    cues, i = [], 0
    while i < len(toks):
        for seq, target in _CUE_TOKENS:
            if tuple(t for t, _, _ in toks[i:i + len(seq)]) == seq:
                cues.append((target, toks[i][1], toks[i + len(seq) - 1][2]))
                i += len(seq)
                break
        else:
            if toks[i][0] in END_WORDS:
                cues.append(("END", toks[i][1], toks[i][2]))
            i += 1
    return cues


def looks_from_cues(cues, clip: str, person: str) -> list[dict]:
    rows = []
    for k, (target, _, cue_end) in enumerate(cues):
        if target == "END":
            continue
        if k + 1 < len(cues):
            end = min(cues[k + 1][1], cue_end + MAX_LOOK_S)
        else:
            end = cue_end + LAST_LOOK_S
            print(f"  note: {clip} last look '{target}' has no following cue; assumed {LAST_LOOK_S:.0f}s",
                  file=sys.stderr)
        if end - cue_end < MIN_LOOK_S:
            print(f"  warning: {clip} '{target}' look is {end - cue_end:.1f}s, skipped", file=sys.stderr)
            continue
        rows.append({"clip": clip, "person": person, "start_s": round(cue_end, 2), "end_s": round(end, 2),
                     "target": target, "on_camera": int(target in ON_CAMERA)})
    return rows


def write_json(path: Path, person: str, video: str, rows: list[dict]) -> None:
    """Add (or replace) this clip in the person's labels JSON."""
    doc = json.loads(path.read_text()) if path.exists() else {
        "person": person,
        "source": "call-out times from the transcript's word timestamps (make_gaze_labels.py)",
        "label_rule": f"on_camera is true for targets {sorted(ON_CAMERA)}", "clips": []}
    if doc.get("person") != person:
        raise SystemExit(f"{path} belongs to {doc.get('person')!r}, not {person!r}")
    segments = [{"start": r["start_s"], "end": r["end_s"], "target": r["target"],
                 "on_camera": bool(r["on_camera"])} for r in rows]
    doc["clips"] = [c for c in doc["clips"] if c["file"] != video] + [{"file": video, "segments": segments}]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=1) + "\n")
    print(f"  wrote {path}: {len(doc['clips'])} clip(s) for {person}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("audio_json", type=Path, help="audio output ({'words': [...]}) or raw WhisperX JSON")
    ap.add_argument("--clip", help="clip id (default: --video's file name without extension)")
    ap.add_argument("--video", help="the video's file name, recorded in the JSON (default: --clip)")
    ap.add_argument("--person", required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    if not (args.clip or args.video):
        ap.error("give --clip or --video")
    args.clip = args.clip or Path(args.video).stem
    if args.video and Path(args.video).stem != args.clip:
        ap.error("--clip must be --video's file name without extension (that's how clips are matched)")

    data = json.loads(args.audio_json.read_text())
    words = data.get("words") or [w for seg in data.get("segments", []) for w in seg.get("words", [])]
    rows = looks_from_cues(find_cues(words), args.clip, args.person)
    found = sorted({r["target"] for r in rows})
    print(f"  {args.clip}: {len(rows)} looks, targets {found}")
    if "camera" not in found:
        print(f"  warning: {args.clip} has no camera look; --calibrate will drop this clip", file=sys.stderr)

    if args.out.suffix == ".json":
        write_json(args.out, args.person, args.video or args.clip, rows)
        return
    new_file = not args.out.exists()
    with args.out.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        if new_file:
            writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
