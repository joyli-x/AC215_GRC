"""Stage 4 - filler words, option (a): keyword matching on the transcript.

In plain terms: look through the transcribed words for "um", "uh", and
similar sounds, plus phrases like "you know" and "I mean", and record when
each one happened.

KNOWN LIMITATION (state this in the README and slides): Whisper tends to
delete disfluencies, so this only finds the fillers that survived
transcription. Person A's disfluency initial_prompt helps, but recall will
still be well below 100%. Measure it with eval/audio_eval.py. Options (b)
dedicated disfluency model and (c) acoustic detection are future work.

Two kinds:
  filled_pause      um, uh, er, ... (almost always a filler)
  discourse_marker  like, you know, I mean (often legitimate words, so these
                    are tagged separately and the evaluator can weigh them less)
"""
from __future__ import annotations

import re

from app.config import CONFIG, AudioConfig
from app.models import Filler, Word

# Compared after _canon(), which lowercases, strips punctuation, and collapses
# repeated letters ("Ummm" -> "um", "hmm" -> "hm", "mm" -> "m").
FILLED_PAUSES = {"um", "uh", "uhm", "er", "erm", "ah", "eh", "hm", "m", "em"}

# DECIDE as a team which phrases count. Longest phrases first.
DISCOURSE_MARKERS: list[tuple[str, ...]] = [
    ("you", "know"),
    ("i", "mean"),
    ("like",),
]

_NON_LETTERS = re.compile(r"[^a-z']")
_REPEATS = re.compile(r"(.)\1+")


def _canon(token: str) -> str:
    return _REPEATS.sub(r"\1", _NON_LETTERS.sub("", token.lower()))


def _plain(token: str) -> str:
    return _NON_LETTERS.sub("", token.lower())


def _like_is_filler(words: list[Word], i: int) -> bool:
    """Heuristic: "like," or ", like" is usually a filler; "I like Python" is not."""
    here = words[i].word
    before = words[i - 1].word if i > 0 else ""
    return here.endswith(",") or before.endswith(",") or i == 0


def detect(words: list[Word], config: AudioConfig = CONFIG) -> list[Filler]:
    fillers: list[Filler] = []
    plain = [_plain(w.word) for w in words]
    i = 0
    while i < len(words):
        if _canon(words[i].word) in FILLED_PAUSES:
            w = words[i]
            fillers.append(Filler(text=w.word, start=w.start, end=w.end, kind="filled_pause"))
            i += 1
            continue

        matched = 0
        if config.count_discourse_markers:
            for phrase in DISCOURSE_MARKERS:
                n = len(phrase)
                if tuple(plain[i : i + n]) != phrase:
                    continue
                if phrase == ("like",) and config.like_requires_comma and not _like_is_filler(words, i):
                    continue
                span = words[i : i + n]
                fillers.append(
                    Filler(
                        text=" ".join(w.word for w in span),
                        start=span[0].start,
                        end=span[-1].end,
                        kind="discourse_marker",
                    )
                )
                matched = n
                break
        i += matched or 1
    return fillers
