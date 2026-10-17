"""Stage 5: flag low-confidence words and merge neighbours into spans.

A word is flagged if it is unaligned (score is None or interpolated=True) or its
alignment score is below config.low_conf_score. Adjacent flagged words with the
same reason are merged into one span.
"""
from __future__ import annotations

from app.config import AudioConfig
from app.models import LowConfidenceSegment, Word

REASON_UNALIGNED = "unaligned"
REASON_LOW_SCORE = "low_alignment_score"


def _reason(word: Word, threshold: float) -> str | None:
    if word.interpolated or word.score is None:
        return REASON_UNALIGNED
    if word.score < threshold:
        return REASON_LOW_SCORE
    return None


def flag_low_confidence(words: list[Word], config: AudioConfig) -> list[LowConfidenceSegment]:
    spans: list[dict] = []
    current: dict | None = None

    for w in words:
        reason = _reason(w, config.low_conf_score)
        if reason is None:
            if current:
                spans.append(current)
                current = None
            continue
        if current and current["reason"] == reason:
            current["end"] = w.end
            current["words"].append(w.word)
        else:
            if current:
                spans.append(current)
            current = {"start": w.start, "end": w.end, "words": [w.word], "reason": reason}

    if current:
        spans.append(current)

    return [
        LowConfidenceSegment(
            start=s["start"], end=s["end"], text=" ".join(s["words"]), reason=s["reason"]
        )
        for s in spans
    ]