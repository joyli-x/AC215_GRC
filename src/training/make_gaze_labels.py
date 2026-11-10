"""Write gaze_labels.csv rows for one scripted recording, from its transcript.

The person says each target's name, then looks at it for ~5 s. We find the
spoken names in the audio service's word timestamps; each look runs from the
end of its cue word to the start of the next one. Trimming for eye movement is
left to make_gaze_table.py --trim, so ranges here are untrimmed.

Output columns match make_gaze_table.py:  clip,person,start_s,end_s,target,on_camera

  uv run python make_gaze_labels.py ../audio/out/elaine_1/01_audio_features.json \
      --clip elaine_1 --person elaine --out gaze_labels.csv

Rows are appended, so run it once per clip into the same gaze_labels.csv.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

SCRIPT_ORDER = ["camera", "screen", "red", "blue", "green", "yellow", "notes", "wall", "camera"]
END_WORD = "done"
# Spoken cue word -> target name used in gaze_labels.csv (matches gaze_labels_example.csv).
# Colors are spoken because Whisper transcribes them reliably; "top left" is easy to mangle.
TARGET_NAMES = {"camera": "camera", "screen": "screen_center", "red": "top_left", "blue": "top_right",
                "green": "bottom_left", "yellow": "bottom_right", "notes": "desk_note", "wall": "side"}
ON_CAMERA = {"camera", "screen_center"}   # change this to test whether screen center counts
MAX_LOOK_S = 7.0                   # cap a look if someone lingers before the next cue
MIN_LOOK_S = 1.5                   # anything shorter can't survive --trim, so skip it
COLUMNS = ["clip", "person", "start_s", "end_s", "target", "on_camera"]


def normalize(word: str) -> str:
    return re.sub(r"[^a-z]", "", word.lower())


def find_cues(words: list[dict]) -> tuple[list[tuple[str, float, float]], list[str]]:
    expected = SCRIPT_ORDER + [END_WORD]
    cues, i = [], 0
    for w in words:
        if i == len(expected):
            break
        if "start" in w and "end" in w and normalize(w["word"]) == expected[i]:
            cues.append((expected[i], w["start"], w["end"]))
            i += 1
    return cues, expected[i:]


def looks_from_cues(cues, clip: str, person: str) -> list[dict]:
    rows = []
    for (target, _, cue_end), (_, next_start, _) in zip(cues, cues[1:]):
        start, end = cue_end, min(next_start, cue_end + MAX_LOOK_S)
        if end - start < MIN_LOOK_S:
            print(f"  warning: {clip} '{target}' look is {end - start:.1f}s, skipped", file=sys.stderr)
            continue
        name = TARGET_NAMES[target]
        rows.append({"clip": clip, "person": person, "start_s": round(start, 2), "end_s": round(end, 2),
                     "target": name, "on_camera": int(name in ON_CAMERA)})
    return rows


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("audio_json", type=Path, help="audio output ({'words': [...]}) or raw WhisperX JSON")
    ap.add_argument("--clip", required=True)
    ap.add_argument("--person", required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)

    data = json.loads(args.audio_json.read_text())
    words = data.get("words") or [w for seg in data.get("segments", []) for w in seg.get("words", [])]
    cues, missing = find_cues(words)
    if missing:
        print(f"  warning: {args.clip} never heard {missing}; add those looks by hand", file=sys.stderr)
    rows = looks_from_cues(cues, args.clip, args.person)

    new_file = not args.out.exists()
    with args.out.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        if new_file:
            writer.writeheader()
        writer.writerows(rows)
    print(f"  {args.clip}: appended {len(rows)} looks to {args.out}")


if __name__ == "__main__":
    main()
