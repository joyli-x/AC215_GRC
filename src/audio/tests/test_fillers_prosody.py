"""Tests for s4 fillers and s3 prosody."""
import pytest

from app.config import AudioConfig
from app.models import Word
from app.stages import s2_timing, s3_prosody, s4_fillers


def _words(text: str) -> list[Word]:
    return [Word(word=t, start=i * 0.5, end=i * 0.5 + 0.4) for i, t in enumerate(text.split())]


# ---------- s4 fillers ----------

def test_filled_pauses_with_punctuation_and_repeats():
    found = s4_fillers.detect(_words("Ummm, I think, uh, hmm yes"))
    assert [f.text for f in found] == ["Ummm,", "uh,", "hmm"]
    assert all(f.kind == "filled_pause" for f in found)


def test_multiword_marker_uses_first_start_and_last_end():
    words = _words("it was, you know, fine")
    found = s4_fillers.detect(words)
    assert len(found) == 1 and found[0].text == "you know,"
    assert found[0].start == words[2].start and found[0].end == words[3].end


def test_like_as_a_verb_is_not_a_filler():
    assert s4_fillers.detect(_words("I like Python")) == []
    assert len(s4_fillers.detect(_words("it was, like, huge"))) == 1


def test_discourse_markers_can_be_switched_off():
    cfg = AudioConfig(count_discourse_markers=False)
    found = s4_fillers.detect(_words("um, you know, like, yes"), cfg)
    assert [f.text for f in found] == ["um,"]


def test_fake_fixture_fillers(fake_whisperx):
    words = s2_timing.run(fake_whisperx["segments"]).words
    found = s4_fillers.detect(words)
    assert [f.text for f in found] == ["Um,", "like,", "I mean,", "Uh,"]


# ---------- s3 prosody (synthetic tone, no real recording needed) ----------

def test_pitch_of_known_tone(tone_wav):
    result = s3_prosody.extract(tone_wav)
    assert result.pitch_mean_hz == pytest.approx(150.0, rel=0.02)
    assert result.pitch_std_semitones is not None
    assert result.pitch_std_semitones < 0.5          # a steady tone is "monotone"
    assert result.energy_mean_db is not None
    assert result.voiced_ratio > 0.8


def test_offset_shifts_frame_times(tone_wav):
    a = s3_prosody.extract(tone_wav, offset_s=0.0)
    b = s3_prosody.extract(tone_wav, offset_s=0.25)
    assert b.frames.time_s.iloc[0] == pytest.approx(a.frames.time_s.iloc[0] + 0.25)


def test_frames_written_to_parquet(tone_wav, tmp_path):
    result = s3_prosody.extract(tone_wav)
    path = s3_prosody.write_frames(result.frames, tmp_path)
    assert path.name == "01_audio_frames.parquet" and path.stat().st_size > 0


# ---------- position rules for single-word markers ----------

@pytest.mark.parametrize("text, expected", [
    ("Well, I think it worked", ["Well,"]),          # clause start + comma
    ("It went well, and we shipped", []),            # "well" ends a clause, not a filler
    ("So, I led the team", ["So,"]),
    ("We met daily, so, we stayed aligned", ["so,"]),
    ("We met daily so that we stayed aligned", []),  # "so that" is real grammar
    ("I think so, but not sure", []),                # "think" doesn't end a clause
    ("Basically, we rebuilt it", ["Basically,"]),
    ("It basically works", []),
    ("It was, basically, done", ["basically,"]),
])
def test_marker_position_rules(text, expected):
    assert [f.text for f in s4_fillers.detect(_words(text))] == expected


def test_context_rules_can_be_switched_off():
    cfg = AudioConfig(markers_require_context=False)
    found = s4_fillers.detect(_words("so that it went well"), cfg)
    assert [f.text for f in found] == ["so", "well"]