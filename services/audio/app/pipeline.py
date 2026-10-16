"""Runs the audio stages in order. Stubs are replaced as stages are built."""
import json
import os
from pathlib import Path

from stages.s0_prep import prep_audio

SESSIONS_DIR = Path(os.environ.get("SESSIONS_DIR", "/sessions"))


def s1_transcribe_stub(wav_path):
    return {"segments": []}  # replaced by stages/s1_transcribe.py


def s5_confidence_stub(aligned):
    return []  # replaced by stages/s5_confidence.py


def run_pipeline(session_id: str, media_path: str) -> dict:
    out_dir = SESSIONS_DIR / session_id
    out_dir.mkdir(parents=True, exist_ok=True)

    prep = prep_audio(media_path, out_dir)
    aligned = s1_transcribe_stub(prep["wav_path"])
    low_conf = s5_confidence_stub(aligned)

    result = {
        "session_id": session_id,
        "duration_s": prep["duration_s"],
        "stream_offsets": prep["stream_offsets"],
        "transcript": aligned,
        "low_confidence_segments": low_conf,
        "status": "stub",  # placeholder until the frozen schema is in
    }
    (out_dir / "01_audio_features.json").write_text(json.dumps(result, indent=2))
    return result