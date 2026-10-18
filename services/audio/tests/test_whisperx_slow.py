"""The real model on real clips. Slow (loads WhisperX), so it only runs when asked:

    dvc pull                                    # get the team's recordings first
    RUN_WHISPERX=1 AUDIO_CLIPS_DIR=<folder with .webm clips> uv run pytest tests/test_whisperx_slow.py -s

Use it after changing s1, the model size or the prompt, and as evidence that the
baseline model runs end to end.
"""
import json
import os

import pytest

from conftest import RECORDINGS

pytestmark = pytest.mark.skipif(os.environ.get("RUN_WHISPERX") != "1" or RECORDINGS is None,
                                reason="set RUN_WHISPERX=1 and AUDIO_CLIPS_DIR to run the real model")

CLIPS = sorted(RECORDINGS.glob("*.webm")) if RECORDINGS and RECORDINGS.exists() else []


@pytest.mark.parametrize("clip", CLIPS, ids=[c.stem for c in CLIPS])
def test_real_clip_produces_words_and_valid_json(clip, tmp_path, monkeypatch):
    from app import pipeline
    from app.stages import s6_assemble

    monkeypatch.setattr(pipeline, "SESSIONS_DIR", tmp_path)
    data = pipeline.run_pipeline(clip.stem, str(clip))
    s6_assemble.validate(data)
    assert data["words"], "WhisperX returned no words"
    print(f"\n{clip.stem}: {len(data['words'])} words, {data['metrics']['speaking_rate_wpm']} WPM, "
          f"{data['metrics']['filler_count']} fillers, {data['metrics']['pause_count']} pauses")
    print("transcript:", data["transcript"])
