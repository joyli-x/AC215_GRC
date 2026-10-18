"""Stage 6 - assemble the final audio JSON, validate it, and write it.

In plain terms: gather every stage's results into one JSON file in exactly
the agreed shape, check it against the frozen schema, and refuse to write it
if anything is wrong. Failing loudly here is the point: a broken file caught
now is much easier to fix than a confusing error in the evaluator later.

Input:  results from s2 (timing), s3 (prosody, may be None if it failed),
        s4 (fillers), s5 (low-confidence spans, from Person A).
Output: dict matching 01_audio_features.schema.json, written atomically to
        sessions/{session_id}/01_audio_features.json.
"""
from __future__ import annotations

import json
import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from app.config import CONFIG, SCHEMA_FILE_NAME, AudioConfig
from app.models import (
    AudioFeatures,
    Filler,
    LowConfidenceSegment,
    Metrics,
    PipelineWarning,
)
from app.stages.s2_timing import TimingResult
from app.stages.s3_prosody import ProsodyResult

SCHEMA_FILE = SCHEMA_FILE_NAME
OUTPUT_FILE = "01_audio_features.json"
FLOAT_DECIMALS = 3


class ContractError(RuntimeError):
    """The output does not match the frozen schema. Never write a file in this case."""


@lru_cache(maxsize=4)
def _validator(schema_path: str) -> Draft202012Validator:
    with open(schema_path, encoding="utf-8") as f:
        schema = json.load(f)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def _round(obj: Any) -> Any:
    if isinstance(obj, float):
        # NaN/infinity are not valid JSON and would slip past the schema
        # (they count as "number"). Treat them as "couldn't measure" -> null.
        if not math.isfinite(obj):
            return None
        return round(obj, FLOAT_DECIMALS)
    if isinstance(obj, dict):
        return {k: _round(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_round(v) for v in obj]
    return obj


def validate(data: dict, config: AudioConfig = CONFIG) -> None:
    validator = _validator(str(Path(config.schema_dir) / SCHEMA_FILE))
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.path))
    if errors:
        lines = [f"  {'/'.join(map(str, e.path)) or '<root>'}: {e.message}" for e in errors[:10]]
        raise ContractError("Audio output violates the schema:\n" + "\n".join(lines))


def build(
    session_id: str,
    duration_s: float,
    timing: TimingResult,
    fillers: list[Filler],
    prosody: ProsodyResult | None,
    low_confidence: list[LowConfidenceSegment],
    extra_warnings: list[PipelineWarning] | None = None,
    config: AudioConfig = CONFIG,
) -> dict:
    warnings = list(timing.warnings) + list(extra_warnings or [])
    if prosody is None:
        warnings.append(
            PipelineWarning(code="PROSODY_UNAVAILABLE", message="Pitch/energy extraction failed.")
        )
    else:
        warnings.extend(prosody.warnings)

    try:
        features = AudioFeatures(
            schema_version=config.schema_version,
            session_id=session_id,
            duration_s=duration_s,
            transcript=" ".join(w.word for w in timing.words),
            words=timing.words,
            metrics=Metrics(
                speech_start_s=timing.speech_start_s,
                speech_end_s=timing.speech_end_s,
                speaking_duration_s=timing.speaking_duration_s,
                rate_mode=timing.rate_mode,
                speaking_rate_wpm=timing.speaking_rate_wpm,
                pauses=timing.pauses,
                pause_count=len(timing.pauses),
                long_pause_count=sum(p.long for p in timing.pauses),
                pitch_mean_hz=prosody.pitch_mean_hz if prosody else None,
                pitch_std_semitones=prosody.pitch_std_semitones if prosody else None,
                energy_mean_db=prosody.energy_mean_db if prosody else None,
                filler_words=fillers,
                filler_count=len(fillers),
            ),
            low_confidence_segments=low_confidence,
            warnings=warnings,
        )
    except ValidationError as e:
        raise ContractError(f"Could not build AudioFeatures:\n{e}") from e

    data = _round(features.model_dump(mode="json"))
    validate(data, config)
    return data


def write(data: dict, session_dir: str | Path) -> Path:
    """Write atomically: a poller never sees a half-written file."""
    session_dir = Path(session_dir)
    session_dir.mkdir(parents=True, exist_ok=True)
    final = session_dir / OUTPUT_FILE
    tmp = final.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    os.replace(tmp, final)
    return final