"""Runs the audio stages in order and writes 01_audio_features.json.

Order: s0 prep -> s1 transcribe -> (shift to media time) -> s2 timing
       -> s4 fillers -> s3 prosody -> s5 confidence -> s6 assemble + write

All stages are real. Output is validated against the frozen audio schema
in s6 before it is written.
"""
from __future__ import annotations

import logging
import tempfile
import wave
from pathlib import Path

from app.config import CONFIG, AudioConfig
from app.stages import s1_transcribe, s2_timing, s3_prosody, s4_fillers, s5_confidence, s6_assemble
from app.stages.s0_prep import prep_audio
import contextvars
import json
import time

log = logging.getLogger(__name__)


class StageError(RuntimeError):
    """Wraps any failure with the name of the stage it came from (for the API's error reply)."""

    def __init__(self, stage: str, original: Exception):
        super().__init__(f"{stage}: {type(original).__name__}: {original}")
        self.stage = stage
        self.original = original


_session_id = contextvars.ContextVar("session_id", default=None)


def _log(stage, status, t0, error=None):
    print(json.dumps({
        "severity": "ERROR" if status == "error" else "INFO",
        "session_id": _session_id.get(), "service": "audio", "stage": stage,
        "duration_ms": round((time.perf_counter() - t0) * 1000),
        "status": status, "error": error,
    }), flush=True)


def _stage(name, fn, *args, **kwargs):
    t0 = time.perf_counter()
    try:
        out = fn(*args, **kwargs)
    except Exception as e:
        _log(name, "error", t0, f"{type(e).__name__}: {e}")
        raise StageError(name, e) from e
    _log(name, "ok", t0)
    return out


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

def run_pipeline(session_id: str, media_path: str, config: AudioConfig = CONFIG,
                 keep_dir: str | Path | None = None) -> dict:
    """Works in a private temporary folder that is deleted afterwards, also when a stage fails, for
    gs:// and local paths (Docker Compose) alike: audio_16k.wav is a copy of the user's voice, and
    the page says the recording is deleted once analysed (on Cloud Run, /tmp also uses memory).
    Only the returned result is kept. keep_dir (local debugging, README section 4) keeps the work
    files there instead."""
    _session_id.set(session_id)
    if keep_dir is not None:
        return _run(session_id, media_path, Path(keep_dir), config)
    with tempfile.TemporaryDirectory(prefix=f"audio_{session_id}_") as work:
        return _run(session_id, media_path, Path(work), config)


def _run(session_id: str, media_path: str, out_dir: Path, config: AudioConfig) -> dict:
    prep = _stage("s0_prep", prep_audio, media_path, out_dir)
    offset = audio_offset_s(prep)
    log.info("session %s: audio offset %.3fs", session_id, offset)

    aligned = _stage("s1_transcribe", s1_transcribe.transcribe_and_align, prep["wav_path"])
    segments = shift_to_media_time(aligned["segments"], offset)

    timing = _stage("s2_timing", s2_timing.run, segments, config)
    fillers = _stage("s4_fillers", s4_fillers.detect, timing.words, config)

    # Prosody is optional: if it fails, s6 adds PROSODY_UNAVAILABLE instead of crashing.
    t0 = time.perf_counter()
    try:
        bounds = timing.speech_bounds
        prosody = s3_prosody.extract(prep["wav_path"], config, offset_s=offset, speech_bounds=bounds)
        s3_prosody.write_frames(prosody.frames, out_dir)
        _log("s3_prosody", "ok", t0)
    except Exception as e:
        log.exception("s3_prosody failed; continuing without pitch/energy")
        _log("s3_prosody", "error", t0, f"{type(e).__name__}: {e}")
        prosody = None

    low_conf = _stage("s5_confidence", s5_confidence.flag_low_confidence, timing.words, config)

    data = _stage("s6_assemble", s6_assemble.build, session_id, media_duration_s(prep, offset),
                  timing, fillers, prosody, low_conf, config=config)
    _stage("s6_write", s6_assemble.write, data, out_dir)
    log.info("session %s: wrote %s", session_id, out_dir / s6_assemble.OUTPUT_FILE)
    return data
