"""Tunable settings for the audio service.

Person B's section covers timing (s2), prosody (s3), fillers (s4), and
assembly (s6). Person A adds model/ASR settings in their own section.

Every value marked DECIDE is a team decision. Once decided, record the final
value in schemas/README.md so the evaluator and frontend read outputs the same way.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# services/audio/app/config.py -> parents[3] is the repo root
REPO_ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class AudioConfig:
    # --- contract ---
    schema_version: str = "1.0.0"
    # In Docker, set SCHEMA_DIR=/app/schemas (wherever the Dockerfile copies them)
    schema_dir: Path = Path(os.environ.get("SCHEMA_DIR", REPO_ROOT / "schemas"))

    # --- s2 timing ---
    pause_min_s: float = 0.3            # DECIDE: shortest gap that counts as a pause
    long_pause_s: float = 3.0           # DECIDE: gaps at least this long are flagged long=True
    rate_mode: str = "speech"           # DECIDE: "speech" (includes pauses) or "articulation" (excludes them)
    unaligned_warn_ratio: float = 0.05  # warn if more than 5% of words had to be interpolated

    # --- s3 prosody ---
    pitch_floor_hz: float = 75.0        # Praat's usual adult-speech range
    pitch_ceiling_hz: float = 500.0
    prosody_time_step_s: float = 0.01   # one frame every 10 ms
    min_voiced_ratio: float = 0.10      # warn if under 10% of speech frames are voiced

    # --- s4 fillers ---
    count_discourse_markers: bool = True  # DECIDE: count "like", "you know", "I mean"?
    like_requires_comma: bool = True      # only count "like" when Whisper puts a comma next to it

    # --- s5 confidence (Person A owns this stage) ---
    low_conf_score: float = 0.5           # DECIDE with Person A


CONFIG = AudioConfig()
