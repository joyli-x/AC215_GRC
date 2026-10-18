"""Stage 2 - timing: clean word timestamps, find pauses, compute speaking rate.

In plain terms: WhisperX tells us when each word starts and ends. A pause is
the silence between one word ending and the next one starting. Speaking rate
is how many words per minute the person said.

Input:  WhisperX aligned segments (list of dicts with "words").
        Times must already be in media time (Person A's pipeline adds the
        audio offset from s0 before calling this stage).
Output: TimingResult (clean words, pauses, WPM, warnings).

Speaking-rate definition (DECIDE as a team, then keep this docstring in sync):
  - "speech" rate       = words / (last word end - first word start) * 60
                          -> includes pauses; reflects overall pacing.
  - "articulation" rate = words / (that same span - total pause time) * 60
                          -> excludes pauses; reflects how fast they talk while talking.
  Leading and trailing silence are always excluded, because pauses are only
  measured between words. All words count, including fillers.

Known limitation: an unaligned word is stretched to fill the gap around it,
so a real pause right next to an unaligned word is hidden.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.config import CONFIG, AudioConfig, RateMode
from app.models import Pause, PipelineWarning, Word


@dataclass
class TimingResult:
    words: list[Word]
    pauses: list[Pause]
    speech_start_s: float | None
    speech_end_s: float | None
    speaking_duration_s: float
    speaking_rate_wpm: float | None
    rate_mode: RateMode
    warnings: list[PipelineWarning] = field(default_factory=list)

    @property
    def speech_bounds(self) -> tuple[float, float] | None:
        """(first word start, last word end), or None if nobody spoke. Used by s3."""
        if self.speech_start_s is None or self.speech_end_s is None:
            return None
        return (self.speech_start_s, self.speech_end_s)


def _has_times(w: dict) -> bool:
    return w.get("start") is not None and w.get("end") is not None


def _fill_segment(raw_words: list[dict], seg_start: float, seg_end: float) -> list[Word]:
    """Return Words for one segment, estimating times for any unaligned words.

    A run of unaligned words is spread evenly across the gap between the
    previous aligned word's end and the next aligned word's start (or the
    segment edges if there is no neighbour).
    """
    out: list[Word] = []
    prev_end = seg_start
    i, n = 0, len(raw_words)
    while i < n:
        w = raw_words[i]
        if _has_times(w):
            out.append(
                Word(
                    word=str(w.get("word", "")).strip(),
                    start=float(w["start"]),
                    end=float(w["end"]),
                    score=float(w["score"]) if w.get("score") is not None else None,
                )
            )
            prev_end = float(w["end"])
            i += 1
            continue

        # Collect the whole run of consecutive unaligned words.
        j = i
        while j < n and not _has_times(raw_words[j]):
            j += 1
        left = prev_end
        right = float(raw_words[j]["start"]) if j < n else seg_end
        right = max(right, left)
        step = (right - left) / (j - i)
        for k, uw in enumerate(raw_words[i:j]):
            out.append(
                Word(
                    word=str(uw.get("word", "")).strip(),
                    start=left + k * step,
                    end=left + (k + 1) * step,
                    score=None,
                    interpolated=True,
                )
            )
        prev_end = right
        i = j
    return [w for w in out if w.word]


def normalize_words(segments: list[dict]) -> list[Word]:
    """Flatten WhisperX segments into one ordered word list with no missing times."""
    words: list[Word] = []
    for seg in segments:
        fallback = words[-1].end if words else 0.0
        seg_start = float(seg["start"]) if seg.get("start") is not None else fallback
        seg_end = float(seg["end"]) if seg.get("end") is not None else seg_start
        words.extend(_fill_segment(seg.get("words") or [], seg_start, seg_end))
    return words


def find_pauses(words: list[Word], pause_min_s: float, long_pause_s: float) -> list[Pause]:
    """Every gap between consecutive words that is at least pause_min_s long."""
    pauses: list[Pause] = []
    for prev, nxt in zip(words, words[1:]):
        # Round to 1 ms first: in floating point, 4.3 - 4.0 = 0.29999999999999982,
        # which would wrongly miss a gap of exactly pause_min_s.
        gap = round(nxt.start - prev.end, 3)
        if gap >= pause_min_s:
            pauses.append(
                Pause(start=prev.end, end=nxt.start, duration=gap, long=gap >= long_pause_s)
            )
    return pauses


def speaking_rate(
    words: list[Word], pauses: list[Pause], mode: str
) -> tuple[float | None, float, float | None, float | None]:
    """Return (wpm, duration_used_s, speech_start_s, speech_end_s)."""
    if mode not in ("speech", "articulation"):
        raise ValueError(f"rate_mode must be 'speech' or 'articulation', got {mode!r}")
    if not words:
        return None, 0.0, None, None
    start = words[0].start
    end = max(w.end for w in words)
    duration = end - start
    if mode == "articulation":
        duration -= sum(p.duration for p in pauses)
    if duration <= 0:
        return None, 0.0, start, end
    return len(words) / duration * 60.0, duration, start, end


def run(segments: list[dict], config: AudioConfig = CONFIG) -> TimingResult:
    """Entry point Person A's pipeline calls."""
    words = normalize_words(segments)
    pauses = find_pauses(words, config.pause_min_s, config.long_pause_s)
    wpm, duration, s_start, s_end = speaking_rate(words, pauses, config.rate_mode)

    warnings: list[PipelineWarning] = []
    if 0 < len(words) < config.min_words_for_rate:
        wpm = None
        warnings.append(
            PipelineWarning(
                code="TOO_SHORT_FOR_RATE",
                message=f"Only {len(words)} words; speaking rate not reported.",
            )
        )
    if not words:
        warnings.append(PipelineWarning(code="NO_SPEECH", message="No words were transcribed."))
    else:
        n_interp = sum(w.interpolated for w in words)
        if n_interp / len(words) > config.unaligned_warn_ratio:
            warnings.append(
                PipelineWarning(
                    code="UNALIGNED_WORDS",
                    message=f"{n_interp} of {len(words)} words could not be aligned; "
                    "their times are estimated.",
                )
            )

    return TimingResult(
        words=words,
        pauses=pauses,
        speech_start_s=s_start,
        speech_end_s=s_end,
        speaking_duration_s=duration,
        speaking_rate_wpm=wpm,
        rate_mode=config.rate_mode,
        warnings=warnings,
    )