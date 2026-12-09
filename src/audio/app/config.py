"""Tunable settings for the audio service.

Grouped by stage: timing (s2), prosody (s3), fillers (s4), confidence (s5).
When a value changes, update templates/README.md too, so the evaluator and
frontend read the outputs the same way.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

RateMode = Literal["speech", "articulation"]


# Longest recording s0 accepts (seconds, whole seconds like the page's own check in
# src/frontend/logic.js). Longer ones are refused with 422 before transcription, so an upload whose
# length the browser could not read cannot run into the 900 s request timeouts. Visual has the same limit.
MAX_MEDIA_S = int(os.environ.get("MAX_MEDIA_S", "600"))

SCHEMA_FILE_NAME = "01_audio_features.schema.json"
# Folder names the team might keep the contract in (our repo uses "templates").
SCHEMA_FOLDER_NAMES = ("templates", "schemas")


def _default_schema_dir() -> Path:
    """Where the frozen audio schema lives.

    1. SCHEMA_DIR env var, if set (use this in Docker).
    2. Otherwise the nearest parent folder with templates/ or schemas/ that
       actually contains the audio schema file. Works locally (repo/templates)
       and in a container (/app/templates).
    Never crashes at import; if nothing is found, s6 fails loudly later.
    """
    env = os.environ.get("SCHEMA_DIR")
    if env:
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        for name in SCHEMA_FOLDER_NAMES:
            if (parent / name / SCHEMA_FILE_NAME).is_file():
                return parent / name
    return Path(SCHEMA_FOLDER_NAMES[0])


@dataclass(frozen=True)
class AudioConfig:
    # --- contract ---
    schema_version: str = "1.0.0"
    schema_dir: Path = field(default_factory=_default_schema_dir)

    # --- s2 timing ---
    pause_min_s: float = 0.4            # shortest gap that counts as a pause (chosen by sweep, MS3)
    long_pause_s: float = 1.5           # gaps at least this long are flagged long=True
    rate_mode: RateMode = "articulation"           # "speech" (includes pauses) or "articulation" (excludes them)
    unaligned_warn_ratio: float = 0.05  # warn if more than 5% of words had to be interpolated
    min_words_for_rate: int = 5         # below this, WPM is null (1 word in 0.3 s is not "200 WPM")

    # --- s3 prosody ---
    pitch_floor_hz: float = 75.0        # Praat's usual adult-speech range
    pitch_ceiling_hz: float = 500.0
    prosody_time_step_s: float = 0.01   # one frame every 10 ms
    min_voiced_ratio: float = 0.10      # warn if under 10% of speech frames are voiced

    # --- s4 fillers ---
    count_discourse_markers: bool = True  # count "like", "you know", "I mean"?
    markers_require_context: bool = True  # apply MARKER_RULES in s4 (False = count every like/so/well)

    # --- s5 confidence ---
    low_conf_score: float = 0.5           # words below this alignment score are flagged as unclear


CONFIG = AudioConfig()