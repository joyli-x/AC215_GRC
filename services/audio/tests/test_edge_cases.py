"""Edge cases for s2 timing and s6 assemble.

Each test name says what situation it covers, so a failing test tells you
exactly which real-world case broke. Run with:  uv run pytest tests/test_edge_cases.py -v
"""
import json
import math

import pandas as pd
import pytest

from app.config import AudioConfig
from app.models import Word
from app.stages import s2_timing, s6_assemble
from app.stages.s3_prosody import ProsodyResult


def _w(word, start, end, score=0.9):
    return Word(word=word, start=start, end=end, score=score)


def _seg(words, start=None, end=None):
    return {"start": start, "end": end, "words": words}


# =====================================================================
# s2 TIMING
# =====================================================================

# ---- input shape problems (what WhisperX might hand us) ----

def test_segment_without_words_key_is_skipped():
    # WhisperX can return a segment whose words list is missing entirely.
    result = s2_timing.run([{"start": 0.0, "end": 1.0, "text": "hm"}])
    assert result.words == []


def test_segment_with_missing_start_falls_back_to_previous_word():
    segs = [
        _seg([{"word": "a", "start": 0.0, "end": 0.5}], 0.0, 0.5),
        _seg([{"word": "b"}], None, 2.0),           # no segment start, unaligned word
    ]
    words = s2_timing.normalize_words(segs)
    assert words[1].start == 0.5 and words[1].end == 2.0


def test_word_with_start_but_no_end_is_treated_as_unaligned():
    seg = _seg([
        {"word": "a", "start": 0.0, "end": 0.5},
        {"word": "b", "start": 0.6},                 # half-aligned
        {"word": "c", "start": 1.0, "end": 1.5},
    ], 0.0, 1.5)
    words = s2_timing.normalize_words([seg])
    assert words[1].interpolated is True
    assert (words[1].start, words[1].end) == (0.5, 1.0)


def test_null_times_are_treated_like_missing_times():
    seg = _seg([
        {"word": "a", "start": 0.0, "end": 0.5},
        {"word": "2023", "start": None, "end": None, "score": None},
        {"word": "c", "start": 1.0, "end": 1.5},
    ], 0.0, 1.5)
    assert s2_timing.normalize_words([seg])[1].interpolated is True


def test_unaligned_word_at_end_of_segment_uses_segment_end():
    seg = _seg([{"word": "a", "start": 0.0, "end": 0.5}, {"word": "2023"}], 0.0, 1.2)
    words = s2_timing.normalize_words([seg])
    assert (words[1].start, words[1].end) == (0.5, 1.2)


def test_segment_end_before_previous_word_gives_zero_length_not_negative():
    seg = _seg([{"word": "a", "start": 0.0, "end": 1.0}, {"word": "x"}], 0.0, 0.8)
    w = s2_timing.normalize_words([seg])[1]
    assert w.start == w.end == 1.0


def test_blank_words_are_dropped():
    seg = _seg([{"word": " ", "start": 0.0, "end": 0.1}, {"word": "hi", "start": 0.2, "end": 0.4}], 0.0, 0.4)
    assert [w.word for w in s2_timing.normalize_words([seg])] == ["hi"]


def test_extra_whisperx_keys_are_ignored():
    # Diarization or char alignment can add keys; they must not crash s2.
    seg = _seg([{"word": "hi", "start": 0.0, "end": 0.4, "score": 0.9, "speaker": "SPEAKER_00"}], 0.0, 0.4)
    assert s2_timing.normalize_words([seg])[0].word == "hi"


# ---- pause logic ----

def test_gap_of_exactly_the_threshold_counts_as_a_pause():
    # 4.3 - 4.0 is 0.2999999... in floating point; must still count as 0.3.
    words = [_w("a", 3.5, 4.0), _w("b", 4.3, 4.6)]
    pauses = s2_timing.find_pauses(words, 0.3, 3.0)
    assert len(pauses) == 1 and pauses[0].duration == 0.3


def test_gap_of_exactly_long_threshold_is_long():
    words = [_w("a", 0.0, 1.0), _w("b", 4.0, 4.5)]
    assert s2_timing.find_pauses(words, 0.3, 3.0)[0].long is True


def test_overlapping_words_produce_no_pause():
    # Alignment occasionally overlaps neighbours slightly: negative gap.
    words = [_w("a", 0.0, 1.0), _w("b", 0.95, 1.5)]
    assert s2_timing.find_pauses(words, 0.3, 3.0) == []


def test_pause_between_segments_is_detected():
    segs = [
        _seg([{"word": "one", "start": 0.0, "end": 0.5}], 0.0, 0.5),
        _seg([{"word": "two", "start": 2.0, "end": 2.5}], 2.0, 2.5),
    ]
    pauses = s2_timing.run(segs).pauses
    assert [(p.start, p.end) for p in pauses] == [(0.5, 2.0)]


def test_very_long_silence_is_one_long_pause():
    words = [_w("a", 0.0, 0.5), _w("b", 30.5, 31.0)]
    pauses = s2_timing.find_pauses(words, 0.3, 3.0)
    assert len(pauses) == 1 and pauses[0].long and pauses[0].duration == 30.0


# ---- speaking rate ----

def test_one_word_answer_reports_no_wpm():
    seg = _seg([{"word": "yes", "start": 1.0, "end": 1.3, "score": 0.9}], 1.0, 1.3)
    result = s2_timing.run([seg])
    assert result.speaking_rate_wpm is None
    assert "TOO_SHORT_FOR_RATE" in {w.code for w in result.warnings}


def test_exactly_min_words_reports_wpm():
    raw = [{"word": f"w{i}", "start": i * 0.5, "end": i * 0.5 + 0.4} for i in range(5)]
    result = s2_timing.run([_seg(raw, 0.0, 2.4)], AudioConfig(min_words_for_rate=5))
    assert result.speaking_rate_wpm is not None


def test_many_unaligned_words_trigger_warning():
    raw = [{"word": "a", "start": 0.0, "end": 0.5}] + [{"word": "x"}] * 5 + [{"word": "b", "start": 3.0, "end": 3.5}]
    codes = {w.code for w in s2_timing.run([_seg(raw, 0.0, 3.5)]).warnings}
    assert "UNALIGNED_WORDS" in codes


# =====================================================================
# s6 ASSEMBLE
# =====================================================================

def _timing(fake):
    return s2_timing.run(fake["segments"])


def test_no_speech_still_produces_valid_json():
    data = s6_assemble.build("s", 5.0, s2_timing.run([]), [], None, [])
    assert data["transcript"] == "" and data["words"] == []
    assert data["metrics"]["speaking_rate_wpm"] is None
    assert {"NO_SPEECH", "PROSODY_UNAVAILABLE"} <= {w["code"] for w in data["warnings"]}


def test_nan_and_infinity_become_null(fake_whisperx):
    prosody = ProsodyResult(float("nan"), None, float("inf"), 0.5, pd.DataFrame())
    data = s6_assemble.build("s", 14.0, _timing(fake_whisperx), [], prosody, [])
    assert data["metrics"]["pitch_mean_hz"] is None
    assert data["metrics"]["energy_mean_db"] is None


def test_nan_in_a_required_number_is_rejected(fake_whisperx):
    with pytest.raises(s6_assemble.ContractError):
        s6_assemble.build("s", float("nan"), _timing(fake_whisperx), [], None, [])


def test_written_file_is_strict_json(fake_whisperx, tmp_path):
    data = s6_assemble.build("s", 14.0, _timing(fake_whisperx), [], None, [])
    text = s6_assemble.write(data, tmp_path).read_text()
    # parse_constant is only called for NaN/Infinity; it must never fire.
    json.loads(text, parse_constant=lambda c: pytest.fail(f"non-JSON constant {c}"))


def test_empty_session_id_is_rejected(fake_whisperx):
    with pytest.raises(s6_assemble.ContractError):
        s6_assemble.build("", 14.0, _timing(fake_whisperx), [], None, [])


def test_negative_duration_is_rejected(fake_whisperx):
    with pytest.raises(s6_assemble.ContractError):
        s6_assemble.build("s", -1.0, _timing(fake_whisperx), [], None, [])


def test_rerun_overwrites_previous_output(fake_whisperx, tmp_path):
    t = _timing(fake_whisperx)
    s6_assemble.write(s6_assemble.build("first", 14.0, t, [], None, []), tmp_path)
    path = s6_assemble.write(s6_assemble.build("second", 14.0, t, [], None, []), tmp_path)
    assert json.loads(path.read_text())["session_id"] == "second"


def test_creates_missing_session_folder(fake_whisperx, tmp_path):
    target = tmp_path / "sessions" / "new-id"
    path = s6_assemble.write(s6_assemble.build("new-id", 14.0, _timing(fake_whisperx), [], None, []), target)
    assert path == target / "01_audio_features.json"


def test_non_english_characters_survive(tmp_path):
    seg = _seg([{"word": "café", "start": 0.0, "end": 0.5}, {"word": "naïve", "start": 0.6, "end": 1.0}], 0.0, 1.0)
    data = s6_assemble.build("s", 2.0, s2_timing.run([seg]), [], None, [])
    path = s6_assemble.write(data, tmp_path)
    assert "café naïve" in path.read_text(encoding="utf-8")


def test_wrong_schema_dir_fails_loudly(fake_whisperx, tmp_path):
    # Catches a misconfigured SCHEMA_DIR in Docker on the first request, not silently.
    cfg = AudioConfig(schema_dir=tmp_path / "nope")
    with pytest.raises(FileNotFoundError):
        s6_assemble.build("s", 14.0, _timing(fake_whisperx), [], None, [], config=cfg)


def test_every_schema_field_is_filled(fake_whisperx):
    # If someone adds a field to the schema but forgets build(), this fails.
    schema = json.loads((AudioConfig().schema_dir / s6_assemble.SCHEMA_FILE).read_text())
    data = s6_assemble.build("s", 14.0, _timing(fake_whisperx), [], None, [])
    assert set(schema["required"]) == set(data)
    assert set(schema["properties"]["metrics"]["required"]) == set(data["metrics"])
