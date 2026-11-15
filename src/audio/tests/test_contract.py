"""Contract tests: inputs in -> JSON out that matches the frozen schema.

These run s2-s6 on the fake WhisperX fixture. The test that runs the whole
pipeline on a real clip is in test_whisperx_slow.py (opt-in, since it loads WhisperX).
"""
import json

import pytest

from app.models import LowConfidenceSegment
from app.stages import s2_timing, s3_prosody, s4_fillers, s6_assemble


def _build(fake, prosody=None, session_id="test-session"):
    timing = s2_timing.run(fake["segments"])
    fillers = s4_fillers.detect(timing.words)
    low_conf = [LowConfidenceSegment(start=7.75, end=8.15, text="backend", reason="low_alignment_score")]
    return s6_assemble.build(session_id, fake["duration_s"], timing, fillers, prosody, low_conf)


def test_fake_fixture_produces_valid_json(fake_whisperx):
    data = _build(fake_whisperx)          # build() validates internally; raises if invalid
    assert data["session_id"] == "test-session"
    # the fixture has five gaps; the 0.28 s and 0.32 s ones are below the 0.4 s threshold
    assert data["metrics"]["pause_count"] == 3
    assert data["metrics"]["filler_count"] == 4
    assert data["metrics"]["pitch_mean_hz"] is None
    assert "PROSODY_UNAVAILABLE" in {w["code"] for w in data["warnings"]}


def test_with_prosody(fake_whisperx, tone_wav):
    prosody = s3_prosody.extract(tone_wav)
    data = _build(fake_whisperx, prosody)
    assert data["metrics"]["pitch_mean_hz"] == pytest.approx(150, rel=0.02)


def test_floats_are_rounded(fake_whisperx):
    data = _build(fake_whisperx)
    wpm = data["metrics"]["speaking_rate_wpm"]
    assert wpm == round(wpm, 3)


def test_schema_rejects_bad_output(fake_whisperx):
    data = _build(fake_whisperx)
    data["metrics"]["pause_count"] = "four"
    with pytest.raises(s6_assemble.ContractError):
        s6_assemble.validate(data)
    del data["metrics"]["pause_count"]
    with pytest.raises(s6_assemble.ContractError):
        s6_assemble.validate(data)


def test_write_is_atomic_and_readable(fake_whisperx, tmp_path):
    data = _build(fake_whisperx)
    path = s6_assemble.write(data, tmp_path / "sessions" / "test-session")
    assert path.name == "01_audio_features.json"
    assert json.loads(path.read_text()) == data
    assert not list(path.parent.glob("*.tmp"))
