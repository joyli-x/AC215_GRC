"""Tests for Person A's s5: flag unclear words and merge neighbours into spans."""
from app.config import AudioConfig
from app.models import Word
from app.stages import s5_confidence


def _w(word, start, score, interpolated=False):
    return Word(word=word, start=start, end=start + 0.4, score=score, interpolated=interpolated)


CFG = AudioConfig(low_conf_score=0.5)


def test_clear_words_produce_no_spans():
    assert s5_confidence.flag_low_confidence([_w("hi", 0, 0.9), _w("there", 1, 0.8)], CFG) == []


def test_low_score_word_is_flagged():
    spans = s5_confidence.flag_low_confidence([_w("a", 0, 0.9), _w("backend", 1, 0.3)], CFG)
    assert [(s.text, s.reason) for s in spans] == [("backend", "low_alignment_score")]


def test_interpolated_or_unscored_word_is_unaligned():
    words = [_w("in", 0, 0.9), _w("2023", 1, None, interpolated=True), _w("x", 2, None)]
    spans = s5_confidence.flag_low_confidence(words, CFG)
    assert [(s.text, s.reason) for s in spans] == [("2023 x", "unaligned")]


def test_adjacent_same_reason_words_merge_into_one_span():
    words = [_w("a", 0, 0.2), _w("b", 1, 0.3), _w("c", 2, 0.9), _w("d", 3, 0.1)]
    spans = s5_confidence.flag_low_confidence(words, CFG)
    assert [(s.text, s.start, s.end) for s in spans] == [("a b", 0, 1.4), ("d", 3, 3.4)]


def test_different_reasons_stay_separate():
    words = [_w("a", 0, 0.2), _w("2023", 1, None, interpolated=True)]
    assert len(s5_confidence.flag_low_confidence(words, CFG)) == 2


def test_threshold_comes_from_config():
    words = [_w("a", 0, 0.6)]
    assert s5_confidence.flag_low_confidence(words, AudioConfig(low_conf_score=0.5)) == []
    assert len(s5_confidence.flag_low_confidence(words, AudioConfig(low_conf_score=0.7))) == 1
