"""Pydantic models mirroring schemas/01_audio_features.schema.json.

In plain terms: these classes describe the exact shape of the audio JSON in
Python, so a typo or a missing field fails immediately instead of reaching
the evaluator. If the frozen schema changes, change these to match.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    # Reject unknown fields so the Python side can't drift from the schema.
    model_config = ConfigDict(extra="forbid")


class Word(_Strict):
    word: str
    start: float = Field(ge=0, description="seconds from media start")
    end: float = Field(ge=0, description="seconds from media start")
    score: float | None = Field(
        default=None,
        description="wav2vec2 forced-alignment score (0-1), NOT ASR confidence; null if unaligned",
    )
    interpolated: bool = Field(
        default=False,
        description="True if WhisperX could not align this word and s2 estimated its times",
    )


class Pause(_Strict):
    start: float
    end: float
    duration: float
    long: bool = False


class Filler(_Strict):
    text: str
    start: float
    end: float
    kind: Literal["filled_pause", "discourse_marker"]


class LowConfidenceSegment(_Strict):
    start: float
    end: float
    text: str
    reason: str  # Person A defines the values, e.g. "low_alignment_score", "unaligned"


class PipelineWarning(_Strict):
    code: str      # machine-readable, listed in schemas/README.md
    message: str   # human-readable


class Metrics(_Strict):
    speech_start_s: float | None
    speech_end_s: float | None
    speaking_duration_s: float
    rate_mode: Literal["speech", "articulation"]
    speaking_rate_wpm: float | None
    pauses: list[Pause]
    pause_count: int
    long_pause_count: int
    pitch_mean_hz: float | None
    pitch_std_semitones: float | None
    energy_mean_db: float | None
    filler_words: list[Filler]
    filler_count: int


class AudioFeatures(_Strict):
    schema_version: str
    session_id: str
    duration_s: float
    transcript: str
    words: list[Word]
    metrics: Metrics
    low_confidence_segments: list[LowConfidenceSegment]
    warnings: list[PipelineWarning]
