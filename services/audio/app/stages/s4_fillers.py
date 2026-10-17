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
    ("basically",),
    ("so",),
    ("well",),
]

# Words that are only fillers in certain positions, and the rule each must pass.
# Markers not listed here (e.g. "you know") are always counted.
#   "comma":        a comma right before or after it, or first word of the answer
#                   counts:  "it was, like, huge"   "basically, we rebuilt it"
#                   skips:   "I like Python"        "it basically works"
#   "clause_start": starts a clause (first word, or the word before ends in , . ? ! ; :)
#                   AND has a comma after it
#                   counts:  "So, I led the team"   "Well, I think..."
#                   skips:   "so that we could"     "it went well, and"   "I think so, but"
MARKER_RULES: dict[tuple[str, ...], str] = {
    ("like",): "comma",
    ("basically",): "comma",
    ("so",): "clause_start",
    ("well",): "clause_start",
}
_CLAUSE_END = (",", ".", "?", "!", ";", ":")

_NON_LETTERS = re.compile(r"[^a-z']")
_REPEATS = re.compile(r"(.)\1+")


def _canon(token: str) -> str:
    return _REPEATS.sub(r"\1", _NON_LETTERS.sub("", token.lower()))


def _plain(token: str) -> str:
    return _NON_LETTERS.sub("", token.lower())


def _passes_rule(words: list[Word], i: int, n: int, rule: str) -> bool:
    """Does the marker starting at words[i] (n words long) sit in a filler position?"""
    here = words[i + n - 1].word          # last word of the marker, with Whisper's punctuation
    before = words[i - 1].word if i > 0 else ""
    if rule == "comma":
        return i == 0 or here.endswith(",") or before.endswith(",")
    if rule == "clause_start":
        return (i == 0 or before.endswith(_CLAUSE_END)) and here.endswith(",")
    raise ValueError(f"unknown marker rule {rule!r}")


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
                rule = MARKER_RULES.get(phrase)
                if rule and config.markers_require_context and not _passes_rule(words, i, n, rule):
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
