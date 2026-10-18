"""The real model on a real clip. Slow (loads WhisperX), so it only runs when asked:

    RUN_WHISPERX=1 uv run pytest tests/test_whisperx_slow.py -s

Use it after changing s1, the model size or the prompt, and as evidence that the
baseline model runs end to end.
"""
import json
import os

import pytest

from conftest import FIXTURES

pytestmark = pytest.mark.skipif(os.environ.get("RUN_WHISPERX") != "1",
                                reason="set RUN_WHISPERX=1 to run the real model")

CLIPS = sorted((FIXTURES / "clips").glob("*.webm")) if (FIXTURES / "clips").exists() else []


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
