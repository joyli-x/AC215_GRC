"""Run WhisperX on every test clip once and save the results (the slow, GPU part).

Transcription is the expensive step, so we do it once per
ASR setting (e.g. "small.en with the um/uh prompt") and save the output.
Experiments then re-use these saved files, so trying a different pause
threshold takes seconds instead of re-running Whisper.

Runs anywhere WhisperX is installed: Google Colab (GPU), the audio service's
container, or a laptop (CPU, slower). Needs ffmpeg/ffprobe.

Usage:
  python eval/asr_dump.py --clips-dir <clips folder> --out-dir eval/aligned/base_prompt
  python eval/asr_dump.py --clips-dir <clips folder> --out-dir eval/aligned/base_noprompt --no-prompt
  python eval/asr_dump.py ... --model small.en         # compare model sizes

Output folder:
  {clip}.json      WhisperX aligned segments, times shifted to MEDIA time
  {clip}.wav       the exact 16 kHz mono audio WhisperX heard (gitignored)
  run_info.json    every setting + library versions + per-clip runtime
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import time
import wave
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from typing import Any

import numpy as np

# Must stay identical to app/stages/s1_transcribe.INITIAL_PROMPT, so experiments
# measure the same setup the service runs (a test checks this).
DEFAULT_PROMPT = "Umm, let me think like, hmm... Okay, here's what I'm, like, thinking. Uh, so, yeah."
# Same rule as s1_transcribe.MODEL_NAME, so experiments default to the model the service runs.
DEFAULT_MODEL = os.environ.get("WHISPER_MODEL", "base")
MEDIA_EXTS = {".webm", ".mp4", ".m4a", ".wav", ".mov", ".mkv"}
SAMPLE_RATE = 16000


def probe_offset_and_duration(path: Path) -> tuple[float, float | None]:
    """Audio offset (audio stream start - container start) and container duration.

    Same convention as schemas/README.md section 2. Browser webm files often
    have no duration, so duration may come back None.
    """
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "format=start_time,duration:stream=codec_type,start_time", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    info = json.loads(out.stdout)

    def num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    fmt_start = num(info.get("format", {}).get("start_time")) or 0.0
    audio = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), {})
    audio_start = num(audio.get("start_time"))
    offset = (audio_start - fmt_start) if audio_start is not None else 0.0
    return round(max(offset, 0.0), 3), num(info.get("format", {}).get("duration"))


def shift_times(segments: list[dict], offset: float) -> list[dict]:
    """Move every segment and word time from wav time to media time."""
    if not offset:
        return segments
    for seg in segments:
        for key in ("start", "end"):
            if seg.get(key) is not None:
                seg[key] = round(seg[key] + offset, 3)
        for w in seg.get("words", []):
            for key in ("start", "end"):
                if w.get(key) is not None:
                    w[key] = round(w[key] + offset, 3)
    return segments


def write_wav(audio: np.ndarray, path: Path, sr: int = SAMPLE_RATE) -> None:
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def peak_memory_mb() -> float | None:
    """Peak memory this process has used so far (model + transcription), in MB.

    Used to size the Cloud Run container. ru_maxrss is in KB on Linux and bytes on macOS.
    """
    try:
        import resource
    except ImportError:  # Windows
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (1024 * 1024) if platform.system() == "Darwin" else peak / 1024, 1)


def versions() -> dict[str, str | None]:
    out: dict[str, str | None] = {"python": platform.python_version()}
    for pkg in ("whisperx", "faster-whisper", "ctranslate2", "torch", "transformers"):
        try:
            out[pkg] = metadata.version(pkg)
        except metadata.PackageNotFoundError:
            out[pkg] = None
    return out


def align_model_name(language: str) -> str | None:
    """Name of the wav2vec2 model WhisperX uses for alignment (for the experiment log)."""
    try:
        from whisperx.alignment import DEFAULT_ALIGN_MODELS_HF, DEFAULT_ALIGN_MODELS_TORCH
    except ImportError:
        return None
    return DEFAULT_ALIGN_MODELS_TORCH.get(language) or DEFAULT_ALIGN_MODELS_HF.get(language)


def to_jsonable(obj: Any) -> Any:
    """WhisperX sometimes returns numpy numbers; make everything plain JSON."""
    if isinstance(obj, dict):
        return {k: to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, np.generic):
        return obj.item()
    return obj


MAX_TERMS = 60   # Whisper keeps only the last ~224 prompt tokens; stay well under that


def load_terms(path: Path) -> list[str]:
    """Technical terms, one per line or comma-separated; '#' starts a comment. Order kept, duplicates dropped."""
    seen, terms = set(), []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0]
        for t in (x.strip() for x in line.split(",")):
            if t and t.lower() not in seen:
                seen.add(t.lower())
                terms.append(t)
    if len(terms) > MAX_TERMS:
        print(f"note: using the first {MAX_TERMS} of {len(terms)} terms (prompt length limit)")
    return terms[:MAX_TERMS]


def build_prompt(base: str | None, terms: list[str]) -> str | None:
    """Terms first, filler examples last: when a prompt is too long Whisper keeps its END,
    so the disfluency examples (which keep the ums) must never be the part that gets cut."""
    if not terms:
        return base
    vocab = "Terms: " + ", ".join(terms) + "."
    return f"{vocab} {base}" if base else vocab


def labelled_clip_names(labels_dir: Path) -> set[str]:
    return {json.loads(p.read_text(encoding="utf-8"))["clip"] for p in labels_dir.glob("*.labels.json")}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clips-dir", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--device", default="auto", help="cuda, cpu, or auto")
    ap.add_argument("--compute-type", default=None, help="default: float16 on GPU, int8 on CPU")
    ap.add_argument("--batch-size", type=int, default=8)
    ap.add_argument("--language", default="en")
    ap.add_argument("--prompt", default=DEFAULT_PROMPT, help="initial_prompt for Whisper")
    ap.add_argument("--no-prompt", action="store_true", help="run without any initial_prompt")
    ap.add_argument("--context-terms", type=Path, default=None,
                    help="text file of technical terms (like a job description's vocabulary) added to the prompt")
    ap.add_argument("--only-labelled", type=Path, default=None, metavar="LABELS_DIR",
                    help="transcribe only clips that have a CLIP.labels.json in this folder")
    args = ap.parse_args()

    import torch
    import whisperx

    device = ("cuda" if torch.cuda.is_available() else "cpu") if args.device == "auto" else args.device
    compute_type = args.compute_type or ("float16" if device == "cuda" else "int8")
    terms = load_terms(args.context_terms) if args.context_terms else []
    prompt = build_prompt(None if args.no_prompt else args.prompt, terms)

    asr_options = {"initial_prompt": prompt} if prompt else {}
    model = whisperx.load_model(args.model, device, compute_type=compute_type,
                                language=args.language, asr_options=asr_options)
    align_model, align_meta = whisperx.load_align_model(language_code=args.language, device=device)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    clips = sorted(p for p in args.clips_dir.iterdir() if p.suffix.lower() in MEDIA_EXTS)
    if args.only_labelled:
        wanted = labelled_clip_names(args.only_labelled)
        clips = [c for c in clips if c.stem in wanted]
    if not clips:
        raise SystemExit(f"No media files in {args.clips_dir}")

    per_clip = {}
    for clip in clips:
        t0 = time.perf_counter()
        audio = whisperx.load_audio(str(clip))
        result = model.transcribe(audio, batch_size=args.batch_size, language=args.language)
        aligned = whisperx.align(result["segments"], align_model, align_meta, audio, device)
        runtime = time.perf_counter() - t0

        offset, duration = probe_offset_and_duration(clip)
        duration = duration or round(len(audio) / SAMPLE_RATE + offset, 3)
        segments = shift_times(to_jsonable(aligned["segments"]), offset)

        (args.out_dir / f"{clip.stem}.json").write_text(json.dumps({
            "clip": clip.stem,
            "duration_s": duration,
            "audio_offset_s": offset,
            "segments": segments,
        }, indent=2), encoding="utf-8")
        write_wav(audio, args.out_dir / f"{clip.stem}.wav")

        per_clip[clip.stem] = {"runtime_s": round(runtime, 2), "audio_offset_s": offset,
                               "duration_s": duration}
        print(f"{clip.stem}: {runtime:.1f}s, offset {offset}s, {len(segments)} segments")

    (args.out_dir / "run_info.json").write_text(json.dumps({
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "asr": {
            "model": args.model,
            "align_model": align_model_name(args.language),
            "device": device,
            "compute_type": compute_type,
            "batch_size": args.batch_size,
            "language": args.language,
            "initial_prompt": prompt,
            "context_terms": terms,
            "context_terms_file": str(args.context_terms) if args.context_terms else None,
        },
        "versions": versions(),
        "peak_memory_mb": peak_memory_mb(),
        "clips": per_clip,
    }, indent=2), encoding="utf-8")
    print(f"\nwrote {len(clips)} clips + run_info.json to {args.out_dir}")


if __name__ == "__main__":
    main()
