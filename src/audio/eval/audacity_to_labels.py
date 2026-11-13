"""Turn an Audacity label export into a CLIP.labels.json for audio_eval / experiments / sweep.

How to label one clip in Audacity (about 15 minutes):
  1. File > Import > Audio, choose the clip (webm/mp4 work; Audacity reads the audio track).
  2. Pauses: drag across a silence between two words, press Cmd+B, type  p
  3. Fillers: click where the filler starts, press Cmd+B, type the word as heard: um, uh, like, so ...
  4. File > Export > Export Labels...  ->  saves a .txt (start<TAB>end<TAB>text per line)

  uv run python eval/audacity_to_labels.py --audacity ~/Desktop/yide_01.txt \\
      --clip yide_01_learn_fast_laptopmic --speaker yide \\
      --transcript-file ~/Desktop/yide_01_transcript.txt \\
      --terms "random forest, A/B test" --out-dir eval/labels

The transcript is typed by listening (verbatim, including um and uh). --terms lists the technical
terms actually said, for the technical-term experiment. Times are on the audio track's clock;
--offset adds the clip's audio offset (asr_dump prints it) to put them on the video's clock.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

PAUSE_TAGS = {"p", "pause"}
FILLER_WORDS = {"um", "uh", "er", "erm", "ah", "eh", "hm", "hmm", "mm", "like", "so", "well",
                "basically", "you know", "i mean", "m"}


def parse_audacity(text: str, offset: float = 0.0) -> tuple[list[list[float]], list[dict], list[str]]:
    """Return (pauses, fillers, skipped lines). Lines are 'start<TAB>end<TAB>label'."""
    pauses, fillers, skipped = [], [], []
    for raw in text.splitlines():
        if not raw.strip() or raw.startswith("\\"):        # '\' lines are Audacity frequency info
            continue
        parts = raw.split("\t")
        if len(parts) < 3:
            skipped.append(raw)
            continue
        start, end, tag = float(parts[0]) + offset, float(parts[1]) + offset, parts[2].strip().lower()
        if tag in PAUSE_TAGS:
            if end <= start:
                skipped.append(raw)                       # a pause needs a selected range, not a point
                continue
            pauses.append([round(start, 3), round(end, 3)])
        elif tag in FILLER_WORDS:
            fillers.append({"text": tag, "t": round(start, 3)})
        else:
            skipped.append(raw)
    pauses.sort()
    fillers.sort(key=lambda f: f["t"])
    return pauses, fillers, skipped


def build_label(clip: str, pauses: list, fillers: list, transcript: str | None = None,
                speaker: str | None = None, terms: list[str] | None = None) -> dict:
    label: dict = {"clip": clip}
    if speaker:
        label["speaker"] = speaker
    if transcript:
        label["transcript"] = " ".join(transcript.split())
    label["fillers"] = fillers
    label["pauses"] = pauses
    if terms:
        label["terms"] = terms
    return label


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--audacity", type=Path, required=True, help="Audacity label export (.txt)")
    ap.add_argument("--clip", required=True, help="clip name = media file name without extension")
    ap.add_argument("--speaker", required=True)
    ap.add_argument("--transcript", default=None, help="verbatim transcript (or use --transcript-file)")
    ap.add_argument("--transcript-file", type=Path, default=None)
    ap.add_argument("--terms", default="", help="comma-separated technical terms actually said")
    ap.add_argument("--offset", type=float, default=0.0, help="seconds added to every time")
    ap.add_argument("--out-dir", type=Path, default=Path("eval/labels"))
    ap.add_argument("--force", action="store_true", help="overwrite an existing labels file")
    args = ap.parse_args(argv)

    transcript = args.transcript or (args.transcript_file.read_text(encoding="utf-8")
                                     if args.transcript_file else None)
    pauses, fillers, skipped = parse_audacity(args.audacity.read_text(encoding="utf-8"), args.offset)
    terms = [t.strip() for t in args.terms.split(",") if t.strip()]
    label = build_label(args.clip, pauses, fillers, transcript, args.speaker, terms)

    out = args.out_dir / f"{args.clip}.labels.json"
    if out.exists() and not args.force:
        raise SystemExit(f"{out} already exists; pass --force to overwrite")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(label, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}: {len(pauses)} pauses, {len(fillers)} fillers, {len(terms)} terms, "
          f"transcript {'yes' if transcript else 'MISSING'}")
    for line in skipped:
        print(f"  skipped (not a pause or known filler): {line!r}")


if __name__ == "__main__":
    main()
