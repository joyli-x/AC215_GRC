"""Pure-function tests for s2 timing. No model, no audio, runs in under a second."""
import pytest

from app.config import AudioConfig
from app.models import Word
from app.stages import s2_timing


def _w(word, start, end):
    return Word(word=word, start=start, end=end, score=0.9)


# ---------- interpolation ----------

def test_unaligned_word_is_interpolated_between_neighbours():
    seg = {"start": 0.0, "end": 2.0, "words": [
        {"word": "in", "start": 0.0, "end": 0.5, "score": 0.9},
        {"word": "2023"},                                   # no times
        {"word": "we", "start": 1.5, "end": 2.0, "score": 0.9},
    ]}
    words = s2_timing.normalize_words([seg])
    assert [w.word for w in words] == ["in", "2023", "we"]
    assert words[1].interpolated is True
    assert words[1].score is None
    assert (words[1].start, words[1].end) == (0.5, 1.5)


def test_run_of_unaligned_words_is_split_evenly():
    seg = {"start": 0.0, "end": 3.0, "words": [
        {"word": "a", "start": 0.0, "end": 1.0},
        {"word": "x"}, {"word": "y"},
        {"word": "b", "start": 2.0, "end": 3.0},
    ]}
    words = s2_timing.normalize_words([seg])
    assert words[1].start == pytest.approx(1.0) and words[1].end == pytest.approx(1.5)
    assert words[2].start == pytest.approx(1.5) and words[2].end == pytest.approx(2.0)


def test_fully_unaligned_segment_uses_segment_bounds():
    seg = {"start": 4.0, "end": 5.0, "words": [{"word": "hmm"}]}
    words = s2_timing.normalize_words([seg])
    assert (words[0].start, words[0].end) == (4.0, 5.0)


# ---------- pauses ----------

def test_pause_threshold_and_long_flag():
    words = [_w("a", 0.0, 0.5), _w("b", 0.6, 1.0), _w("c", 1.5, 2.0), _w("d", 6.0, 6.5)]
    pauses = s2_timing.find_pauses(words, pause_min_s=0.3, long_pause_s=3.0)
    assert [(p.start, p.end) for p in pauses] == [(1.0, 1.5), (2.0, 6.0)]
    assert [p.long for p in pauses] == [False, True]


def test_no_pause_when_words_touch():
    words = [_w("a", 0.0, 0.5), _w("b", 0.5, 1.0)]
    assert s2_timing.find_pauses(words, 0.3, 3.0) == []


# ---------- speaking rate ----------

def test_speech_rate_excludes_leading_and_trailing_silence():
    # 4 words between 10 s and 12 s -> 120 wpm regardless of what's before/after.
    words = [_w("a", 10.0, 10.4), _w("b", 10.5, 11.0), _w("c", 11.1, 11.5), _w("d", 11.6, 12.0)]
    wpm, dur, start, end = s2_timing.speaking_rate(words, [], "speech")
    assert (start, end, dur) == (10.0, 12.0, 2.0)
    assert wpm == pytest.approx(120.0)


def test_articulation_rate_excludes_pauses():
    words = [_w("a", 0.0, 1.0), _w("b", 3.0, 4.0)]
    pauses = s2_timing.find_pauses(words, 0.3, 3.0)
    wpm_speech, *_ = s2_timing.speaking_rate(words, pauses, "speech")
    wpm_artic, dur, *_ = s2_timing.speaking_rate(words, pauses, "articulation")
    assert wpm_speech == pytest.approx(30.0)   # 2 words / 4 s
    assert dur == pytest.approx(2.0)
    assert wpm_artic == pytest.approx(60.0)    # 2 words / 2 s


def test_empty_input_does_not_crash():
    result = s2_timing.run([])
    assert result.words == [] and result.speaking_rate_wpm is None
    assert result.warnings[0].code == "NO_SPEECH"


def test_invalid_rate_mode_raises():
    with pytest.raises(ValueError):
        s2_timing.speaking_rate([_w("a", 0, 1)], [], "fast")


# ---------- on the shared fake fixture ----------

# Settings are spelled out so these tests don't depend on config.py's defaults.
FAKE_CFG = dict(pause_min_s=0.3, long_pause_s=3.0)


def test_fake_fixture_expected_numbers(fake_whisperx):
    result = s2_timing.run(fake_whisperx["segments"], AudioConfig(**FAKE_CFG, rate_mode="speech"))
    assert len(result.words) == 24
    assert sum(w.interpolated for w in result.words) == 1
    assert len(result.pauses) == 4
    assert sum(p.long for p in result.pauses) == 1
    assert result.speech_start_s == 0.82 and result.speech_end_s == 12.90
    # speech rate: 24 words over the whole 12.08 s span, pauses included
    assert result.speaking_rate_wpm == pytest.approx(24 / 12.08 * 60, rel=1e-3)


def test_fake_fixture_articulation_rate(fake_whisperx):
    result = s2_timing.run(fake_whisperx["segments"], AudioConfig(**FAKE_CFG, rate_mode="articulation"))
    # articulation rate: same 24 words over 12.08 s minus 5.47 s of pauses = 6.61 s of talking
    assert result.rate_mode == "articulation"
    assert result.speaking_rate_wpm == pytest.approx(24 / 6.61 * 60, rel=1e-3)
