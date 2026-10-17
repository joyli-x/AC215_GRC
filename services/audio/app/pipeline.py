"""Runs the audio stages in order and writes 01_audio_features.json.

Order: s0 prep -> s1 transcribe -> (shift to media time) -> s2 timing
       -> s4 fillers -> s3 prosody -> s5 confidence -> s6 assemble + write

Owners: Person A = s0, s1, s5 and this orchestration file.
        Person B = s2, s3, s4, s6.
s1 and s5 are still stubs. Everything else is real, so even now the output
is valid against schemas/01_audio_features.schema.json (with a NO_SPEECH
warning, because the s1 stub returns no words).
"""
from __future__ import annotations

import logging
import os
import wave
from pathlib import Path

from app.config import CONFIG, AudioConfig
from app.models import LowConfidenceSegment, Word
from app.stages import s2_timing, s3_prosody, s4_fillers, s6_assemble
from app.stages.s0_prep import prep_audio

log = logging.getLogger(__name__)
SESSIONS_DIR = Path(os.environ.get("SESSIONS_DIR", "/sessions"))


class StageError(RuntimeError):
    """Wraps any failure with the name of the stage it came from (for the API's error reply)."""

    def __init__(self, stage: str, original: Exception):
        super().__init__(f"{stage}: {type(original).__name__}: {original}")
        self.stage = stage
        self.original = original


def _stage(name, fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception as e:
        raise StageError(name, e) from e


# ---------- stubs: Person A replaces these ----------

def s1_transcribe_stub(wav_path: str) -> dict:
    """Replace with stages/s1_transcribe.py: WhisperX transcribe + align.
    Must return WhisperX's aligned dict: {"segments": [{"start", "end", "text", "words": [...]}]}
    with times in WAV time (the pipeline shifts them below)."""
    return {"segments": []}


def s5_confidence_stub(words: list[Word], config: AudioConfig) -> list[LowConfidenceSegment]:
    """Replace with stages/s5_confidence.py. Flag words with score < config.low_conf_score
    OR interpolated=True, merging neighbours into spans."""
    return []


# ---------- helpers ----------

def audio_offset_s(prep: dict) -> float:
    """How late the audio track starts compared with the file (README section 2).

    Uses prep["audio_offset_s"] if s0 provides it; otherwise estimates it from
    the per-stream start times s0 already logs (audio start - earliest start).
    """
    if prep.get("audio_offset_s") is not None:
        return float(prep["audio_offset_s"])
    starts = {k: v for k, v in (prep.get("stream_offsets") or {}).items() if v is not None}
    if "audio" not in starts:
        return 0.0
    return round(max(starts["audio"] - min(starts.values()), 0.0), 3)


def shift_to_media_time(segments: list[dict], offset: float) -> list[dict]:
    """WhisperX times are measured from the start of the wav; add the offset once."""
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


def media_duration_s(prep: dict, offset: float) -> float:
    """Length of the recording in media time. s0 measures the wav; fall back to reading it."""
    wav_len = prep.get("duration_s")
    if wav_len is None:
        with wave.open(prep["wav_path"]) as w:
            wav_len = w.getnframes() / w.getframerate()
    return round(wav_len + offset, 3)


# ---------- main entry point ----------

def run_pipeline(session_id: str, media_path: str, config: AudioConfig = CONFIG) -> dict:
    out_dir = SESSIONS_DIR / session_id

    prep = _stage("s0_prep", prep_audio, media_path, out_dir)
    offset = audio_offset_s(prep)
    log.info("session %s: audio offset %.3fs", session_id, offset)

    aligned = _stage("s1_transcribe", s1_transcribe_stub, prep["wav_path"])
    segments = shift_to_media_time(aligned["segments"], offset)

    timing = _stage("s2_timing", s2_timing.run, segments, config)
    fillers = _stage("s4_fillers", s4_fillers.detect, timing.words, config)

    # Prosody is optional: if it fails, s6 adds PROSODY_UNAVAILABLE instead of crashing.
    try:
        bounds = (timing.speech_start_s, timing.speech_end_s) if timing.words else None
        prosody = s3_prosody.extract(prep["wav_path"], config, offset_s=offset, speech_bounds=bounds)
        s3_prosody.write_frames(prosody.frames, out_dir)
    except Exception:
        log.exception("s3_prosody failed; continuing without pitch/energy")
        prosody = None

    low_conf = _stage("s5_confidence", s5_confidence_stub, timing.words, config)

    data = _stage("s6_assemble", s6_assemble.build, session_id, media_duration_s(prep, offset),
                  timing, fillers, prosody, low_conf, config=config)
    _stage("s6_assemble", s6_assemble.write, data, out_dir)
    log.info("session %s: wrote %s", session_id, out_dir / s6_assemble.OUTPUT_FILE)
    return data
