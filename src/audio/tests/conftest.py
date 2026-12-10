"""Shared pytest setup.

Makes `import app...` work when running `pytest` from src/audio/, and
provides reusable test inputs (the fake WhisperX output and a synthetic wav).

Two data locations, on purpose:
  FIXTURES   = tests/testdata/   small, hand-made test inputs; committed with the tests, so
                                 the suite runs on a fresh clone with no `dvc pull`
  RECORDINGS = $AUDIO_CLIPS_DIR  real team recordings, versioned with DVC; only the opt-in
                                 real-model test (test_whisperx_slow.py) uses them
"""
from __future__ import annotations

import json
import os
import sys
import wave
from pathlib import Path

import numpy as np
import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]   # this service's folder (src/audio today)

def _find_repo_root(start: Path) -> Path:
    """The folder containing .git, searching upward. Works wherever the team moves this
    service (src/audio, src/audio, ...). Falls back to two levels up."""
    for parent in start.parents:
        if (parent / ".git").exists():
            return parent
    # In an image SERVICE_ROOT is /app, which has only one ancestor.
    return start.parents[1] if len(start.parents) > 1 else start.parent


REPO_ROOT = _find_repo_root(SERVICE_ROOT)
sys.path.insert(0, str(SERVICE_ROOT))

FIXTURES = Path(__file__).resolve().parent / "testdata"
RECORDINGS = Path(os.environ["AUDIO_CLIPS_DIR"]) if os.environ.get("AUDIO_CLIPS_DIR") else None


@pytest.fixture
def fake_whisperx() -> dict:
    with open(FIXTURES / "fake_whisperx_output.json", encoding="utf-8") as f:
        return json.load(f)


def write_tone_wav(path: Path, freq_hz: float = 150.0, seconds: float = 2.0, sr: int = 16000) -> Path:
    """A voiced-like test signal: a tone with harmonics. No real recording needed."""
    t = np.arange(int(seconds * sr)) / sr
    signal = sum(np.sin(2 * np.pi * freq_hz * k * t) / k for k in range(1, 6))
    signal = (signal / np.abs(signal).max() * 0.5 * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(signal.tobytes())
    return path


@pytest.fixture
def tone_wav(tmp_path) -> Path:
    return write_tone_wav(tmp_path / "audio_16k.wav")
