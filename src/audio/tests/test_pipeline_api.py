"""End-to-end: a real webm goes in through the API, a schema-valid JSON comes out.

This is the "sample input -> output artifact" evidence the MS2 rubric asks for.
s1 (WhisperX) is replaced by a fake that returns the fake fixture's segments, so
these tests check the wiring (offset shift, s2-s6, s5 spans) in seconds without
loading a model. The real model is tested in test_whisperx_slow.py.
Needs ffmpeg and fastapi; skipped otherwise.
"""
import copy
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app import api, config, pipeline  # noqa: E402
from app.stages import s0_prep, s1_transcribe, s6_assemble  # noqa: E402
from conftest import FIXTURES  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


@pytest.fixture
def work_tmp(tmp_path, monkeypatch):
    """Where the pipeline's temporary folders go, so a test can check they are gone."""
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    return tmp_path / "tmp"


@pytest.fixture
def client(work_tmp, monkeypatch):
    fake = json.loads((FIXTURES / "fake_whisperx_output.json").read_text())
    # Fake s1: WhisperX-shaped output in WAV time (deep copy: the pipeline shifts it in place).
    monkeypatch.setattr(s1_transcribe, "transcribe_and_align",
                        lambda wav_path: {"language": "en", "segments": copy.deepcopy(fake["segments"])})
    return TestClient(api.app)   # not used as a context manager, so the model isn't loaded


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


def test_webm_in_valid_json_out(client, webm):
    r = client.post("/analyze", json={"session_id": "e2e-1", "media_path": str(webm)})
    assert r.status_code == 200, r.text
    data = r.json()
    s6_assemble.validate(data)                       # matches the frozen schema
    assert data["duration_s"] == pytest.approx(3.0, abs=0.15)    # media length, offset included
    assert len(data["words"]) == 24 and data["metrics"]["filler_count"] == 4


def test_word_times_are_shifted_by_audio_offset_once(client, webm):
    # The test webm's audio starts 0.5 s late; the fake says "Um," starts at 0.82 s in the wav.
    data = client.post("/analyze", json={"session_id": "e2e-shift", "media_path": str(webm)}).json()
    assert data["words"][0]["start"] == pytest.approx(0.82 + 0.5, abs=0.02)


def test_s5_spans_reach_the_output(client, webm):
    data = client.post("/analyze", json={"session_id": "e2e-s5", "media_path": str(webm)}).json()
    spans = {(s["text"], s["reason"]) for s in data["low_confidence_segments"]}
    assert ("2023", "unaligned") in spans and ("backend", "low_alignment_score") in spans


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

# ---------------------------------------------------------------- work files

def test_local_path_leaves_no_files_behind(client, webm, work_tmp):
    """Docker Compose: no copy of the user's voice (audio_16k.wav) is left next to the upload."""
    r = client.post("/analyze", json={"session_id": "e2e-local", "media_path": str(webm)})
    assert r.status_code == 200, r.text
    assert not any(work_tmp.iterdir())                          # the temp folder is gone ...
    assert sorted(p.name for p in webm.parent.iterdir()) == ["raw.webm", "tmp"]   # ... nothing added


def test_local_path_files_are_removed_when_a_stage_fails(client, webm, work_tmp, monkeypatch):
    def boom(wav_path):
        raise RuntimeError("model crashed")

    monkeypatch.setattr(s1_transcribe, "transcribe_and_align", boom)
    r = client.post("/analyze", json={"session_id": "e2e-fail", "media_path": str(webm)})
    assert r.status_code == 500 and r.json()["detail"]["stage"] == "s1_transcribe"
    assert not any(work_tmp.iterdir())
    assert sorted(p.name for p in webm.parent.iterdir()) == ["raw.webm", "tmp"]


def test_keep_dir_keeps_the_work_files_for_local_debugging(client, webm, tmp_path):
    out = tmp_path / "debug"
    data = pipeline.run_pipeline("dbg", str(webm), keep_dir=out)
    assert json.loads((out / "01_audio_features.json").read_text()) == data
    assert (out / "audio_16k.wav").exists() and (out / "01_audio_frames.parquet").exists()

# ---------------------------------------------------------------- length limit (MAX_MEDIA_S)

@pytest.fixture
def tone(tmp_path):
    def make(seconds):
        path = tmp_path / f"tone_{seconds}.webm"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=150:d={seconds}",
                        "-c:a", "libopus", str(path)], check=True)
        return path
    return make


def test_too_long_audio_is_422_video_too_long(client, webm, work_tmp, monkeypatch):
    monkeypatch.setattr(config, "MAX_MEDIA_S", 1)                # the test webm has 2.5 s of audio
    r = client.post("/analyze", json={"session_id": "e2e-long", "media_path": str(webm)})
    assert r.status_code == 422
    assert r.json()["detail"] == {"error": "video_too_long", "limit_s": 1, "stage": "s0_prep"}
    assert not any(work_tmp.iterdir())


def test_extraction_stops_just_past_the_limit(tone, tmp_path, monkeypatch):
    """A long upload is cut at limit + 2 s, not converted in full, then refused."""
    monkeypatch.setattr(config, "MAX_MEDIA_S", 2)
    with pytest.raises(s0_prep.MediaTooLong) as e:
        s0_prep.prep_audio(tone(10), tmp_path / "out")
    assert e.value.limit_s == 2 and e.value.seconds == pytest.approx(4.0, abs=0.1)


def test_frozen_timestamps_cant_carry_a_long_track_past_the_limit(tmp_path, monkeypatch):
    """Every packet at one timestamp: -t alone never stops, and 1 MB could unpack to hours of wav in /tmp."""
    frozen = tmp_path / "frozen.webm"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=150:d=30", "-af", "asetpts=0",
                    "-c:a", "libopus", str(frozen)], check=True)
    monkeypatch.setattr(config, "MAX_MEDIA_S", 2)
    with pytest.raises(s0_prep.MediaTooLong) as e:
        s0_prep.prep_audio(frozen, tmp_path / "out")
    assert e.value.seconds <= 4.5                                 # stopped near limit + 2 s, not 30 s
    assert (tmp_path / "out" / "audio_16k.wav").stat().st_size <= (2 + 2) * 16000 * 2 + 4096


def test_length_is_counted_in_whole_seconds_like_the_page(tone, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MAX_MEDIA_S", 2)
    assert s0_prep.prep_audio(tone(2.5), tmp_path / "out")["duration_s"] == pytest.approx(2.5, abs=0.05)

# ---------------------------------------------------------------- gs:// work files (Cloud Run)

@pytest.fixture
def gs_upload(webm, tmp_path, monkeypatch):
    """gs://b/sessions/<id>/raw.webm "downloads" the test webm."""
    downloads = []

    class Blob:
        def __init__(self, name):
            pass

        def download_to_filename(self, dest):
            downloads.append(Path(dest))
            shutil.copy(webm, dest)

    class Client:
        def bucket(self, name):
            return type("Bucket", (), {"blob": lambda self, name: Blob(name)})()

    monkeypatch.setattr("google.cloud.storage.Client", Client)
    return downloads


def test_gs_upload_leaves_no_files_behind(client, gs_upload, work_tmp):
    r = client.post("/analyze", json={"session_id": "cloud-1", "media_uri": "gs://b/sessions/cloud-1/raw.webm"})
    assert r.status_code == 200, r.text
    s6_assemble.validate(r.json())
    assert gs_upload[0].parent.parent == work_tmp               # downloaded into a temp folder ...
    assert not any(work_tmp.iterdir())                          # ... which is gone afterwards


def test_gs_upload_files_are_removed_when_a_stage_fails(client, gs_upload, work_tmp, monkeypatch):
    def boom(wav_path):
        raise RuntimeError("model crashed")

    monkeypatch.setattr(s1_transcribe, "transcribe_and_align", boom)
    r = client.post("/analyze", json={"session_id": "cloud-2", "media_uri": "gs://b/sessions/cloud-2/raw.webm"})
    assert r.status_code == 500 and r.json()["detail"]["stage"] == "s1_transcribe"
    assert gs_upload and not any(work_tmp.iterdir())
