"""Tunable settings for the audio service.

Person B's section covers timing (s2), prosody (s3), fillers (s4), and
assembly (s6). Person A adds model/ASR settings in their own section.

Every value marked DECIDE is a team decision. Once decided, record the final
value in schemas/README.md so the evaluator and frontend read outputs the same way.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

RateMode = Literal["speech", "articulation"]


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
    pause_min_s: float = 0.3            # DECIDE: shortest gap that counts as a pause
    long_pause_s: float = 1.5           # DECIDE: gaps at least this long are flagged long=True
    rate_mode: RateMode = "articulation"           # DECIDE: "speech" (includes pauses) or "articulation" (excludes them)
    unaligned_warn_ratio: float = 0.05  # warn if more than 5% of words had to be interpolated
    min_words_for_rate: int = 5         # DECIDE: below this, WPM is null (1 word in 0.3 s is not "200 WPM")

    # --- s3 prosody ---
    pitch_floor_hz: float = 75.0        # Praat's usual adult-speech range
    pitch_ceiling_hz: float = 500.0
    prosody_time_step_s: float = 0.01   # one frame every 10 ms
    min_voiced_ratio: float = 0.10      # warn if under 10% of speech frames are voiced

    # --- s4 fillers ---
    count_discourse_markers: bool = True  # DECIDE: count "like", "you know", "I mean"?
    markers_require_context: bool = True  # apply MARKER_RULES in s4 (False = count every like/so/well)

    # --- s5 confidence (Person A owns this stage) ---
    low_conf_score: float = 0.5           # DECIDE with Person A


CONFIG = AudioConfig()