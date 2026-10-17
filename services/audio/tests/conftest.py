"""Shared pytest setup.

Makes `import app...` work when running `pytest` from services/audio/, and
provides reusable test inputs (the fake WhisperX output and a synthetic wav).
"""
from __future__ import annotations

import json
import sys
import wave
from pathlib import Path

import numpy as np
import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]   # services/audio
REPO_ROOT = SERVICE_ROOT.parents[1]
sys.path.insert(0, str(SERVICE_ROOT))

FIXTURES = REPO_ROOT / "fixtures"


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
