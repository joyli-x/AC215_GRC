"""End-to-end: a real webm goes in through the API, a schema-valid JSON comes out.

This is the "sample input -> output artifact" evidence the MS2 rubric asks for.
s1 is still a stub, so the transcript is empty and NO_SPEECH is expected.
Needs ffmpeg and fastapi; skipped otherwise.
"""
import json
import shutil
import subprocess

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app import api, pipeline  # noqa: E402
from app.stages import s6_assemble  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "SESSIONS_DIR", tmp_path / "sessions")
    return TestClient(api.app)


@pytest.fixture
def webm(tmp_path):
    """3 s browser-like webm whose audio starts 0.5 s after the video."""
    path = tmp_path / "raw.webm"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=3:s=64x64:r=10",
        "-itsoffset", "0.5", "-f", "lavfi", "-i", "sine=frequency=150:d=2.5",
        "-c:v", "libvpx", "-c:a", "libopus", str(path),
    ], check=True)
    return path


def test_health(client):
    assert client.get("/health").json() == {"ok": True}


def test_webm_in_valid_json_out(client, webm, tmp_path):
    r = client.post("/analyze", json={"session_id": "e2e-1", "media_path": str(webm)})
    assert r.status_code == 200, r.text
    data = r.json()
    s6_assemble.validate(data)                       # matches the frozen schema
    out = tmp_path / "sessions" / "e2e-1"
    assert json.loads((out / "01_audio_features.json").read_text()) == data
    assert (out / "audio_16k.wav").exists() and (out / "01_audio_frames.parquet").exists()
    assert "NO_SPEECH" in {w["code"] for w in data["warnings"]}   # s1 is a stub
    assert data["duration_s"] == pytest.approx(3.0, abs=0.15)    # media length, offset included


def test_offset_is_estimated_from_stream_starts():
    prep = {"stream_offsets": {"video": 0.0, "audio": 0.5}}
    assert pipeline.audio_offset_s(prep) == 0.5
    assert pipeline.audio_offset_s({"audio_offset_s": 0.2, "stream_offsets": {}}) == 0.2


def test_missing_file_is_422_with_stage(client):
    r = client.post("/analyze", json={"session_id": "e2e-2", "media_path": "/nope.webm"})
    assert r.status_code == 422
    assert r.json()["detail"]["stage"] == "s0_prep"


def test_session_id_cannot_escape_sessions_folder(client, webm):
    r = client.post("/analyze", json={"session_id": "../../etc", "media_path": str(webm)})
    assert r.status_code == 422
