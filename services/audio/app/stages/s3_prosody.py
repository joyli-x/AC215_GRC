"""Stage 3 - prosody: pitch and loudness from the audio signal.

In plain terms: WhisperX only knows *what* was said. This stage measures
*how* it sounded: how high or low the voice was (pitch, in Hz), how much it
moved up and down (pitch variation, in semitones; low = monotone), and how
loud it was (intensity, in dB). It reads the same audio_16k.wav that WhisperX
used, so the timestamps line up.

Input:  path to audio_16k.wav, the audio offset from s0, and optionally the
        speech span from s2 (so silence before/after speaking is ignored).
Output: ProsodyResult with summary numbers for the JSON, plus a per-frame
        table (one row every 10 ms) saved separately as 01_audio_frames.parquet.

Definitions (record in schemas/README.md):
  pitch_mean_hz        mean F0 over voiced frames inside the speech span
  pitch_std_semitones  std of F0 converted to semitones relative to the
                       speaker's own median F0 (comparable across voices)
  energy_mean_db       mean Praat intensity (dB) over voiced frames, i.e.
                       "how loud when actually speaking". dB here is relative
                       to the recording level, so compare within a speaker,
                       not across different microphones.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import parselmouth

from app.config import CONFIG, AudioConfig
from app.models import PipelineWarning


@dataclass
class ProsodyResult:
    pitch_mean_hz: float | None
    pitch_std_semitones: float | None
    energy_mean_db: float | None
    voiced_ratio: float
    frames: pd.DataFrame
    warnings: list[PipelineWarning] = field(default_factory=list)


def extract(
    wav_path: str | Path,
    config: AudioConfig = CONFIG,
    offset_s: float = 0.0,
    speech_bounds: tuple[float, float] | None = None,
) -> ProsodyResult:
    snd = parselmouth.Sound(str(wav_path))

    # Pitch: Praat's autocorrelation pitch tracker. Unvoiced frames come back as 0 Hz.
    pitch = snd.to_pitch(
        time_step=config.prosody_time_step_s,
        pitch_floor=config.pitch_floor_hz,
        pitch_ceiling=config.pitch_ceiling_hz,
    )
    t = pitch.xs()
    f0 = pitch.selected_array["frequency"].astype(float)
    f0[f0 <= 0] = np.nan

    # Intensity (loudness) in dB, resampled onto the pitch frame times.
    intensity = snd.to_intensity(
        minimum_pitch=config.pitch_floor_hz, time_step=config.prosody_time_step_s
    )
    db = np.interp(t, intensity.xs(), intensity.values[0], left=np.nan, right=np.nan)

    frames = pd.DataFrame(
        {
            "time_s": t + offset_s,  # media time, same timebase as the words
            "f0_hz": f0,
            "intensity_db": db,
            "voiced": ~np.isnan(f0),
        }
    )

    span = frames
    if speech_bounds is not None:
        lo, hi = speech_bounds
        span = frames.loc[(frames["time_s"] >= lo) & (frames["time_s"] <= hi)]

    voiced = span.loc[span["voiced"]]
    voiced_ratio = float(len(voiced) / len(span)) if len(span) else 0.0

    f0 = voiced["f0_hz"].to_numpy(dtype=float)
    pitch_mean = float(f0.mean()) if len(f0) else None
    pitch_std_st = None
    if len(f0) >= 2:
        semitones = 12.0 * np.log2(f0 / np.median(f0))
        pitch_std_st = float(semitones.std(ddof=0))
    energy_db = float(np.nanmean(voiced["intensity_db"].to_numpy(dtype=float))) if len(voiced) else None

    warnings: list[PipelineWarning] = []
    if voiced_ratio < config.min_voiced_ratio:
        warnings.append(
            PipelineWarning(
                code="LOW_VOICING",
                message=f"Only {voiced_ratio:.0%} of speech frames had a detectable pitch; "
                "pitch and energy may be unreliable.",
            )
        )

    return ProsodyResult(
        pitch_mean_hz=pitch_mean,
        pitch_std_semitones=pitch_std_st,
        energy_mean_db=energy_db,
        voiced_ratio=voiced_ratio,
        frames=frames,
        warnings=warnings,
    )


def write_frames(frames: pd.DataFrame, session_dir: str | Path) -> Path:
    """Save the per-frame series next to the JSON (kept out of the JSON to stay small)."""
    path = Path(session_dir) / "01_audio_frames.parquet"
    frames.to_parquet(path, index=False)
    return path