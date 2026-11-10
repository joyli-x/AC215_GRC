"""MS3: gs:// input and one-JSON-line-per-stage logging (no cloud access or models needed)."""
import json
from pathlib import Path

import pytest

from app import pipeline
from app.stages.s0_prep import fetch_media


def test_local_path_is_returned_unchanged(tmp_path):
    assert fetch_media("/some/local/file.webm", tmp_path) == Path("/some/local/file.webm")


def test_gs_uri_is_downloaded_to_the_session_folder(tmp_path, monkeypatch):
    seen = {}

    class FakeBlob:
        def __init__(self, name):
            seen["blob"] = name

        def download_to_filename(self, dest):
            Path(dest).write_bytes(b"fake video bytes")

    class FakeBucket:
        def __init__(self, name):
            seen["bucket"] = name

        def blob(self, name):
            return FakeBlob(name)

    class FakeClient:
        def bucket(self, name):
            return FakeBucket(name)

    monkeypatch.setattr("google.cloud.storage.Client", FakeClient)
    out = fetch_media("gs://my-bucket/sessions/s1/raw.webm", tmp_path)

    assert seen == {"bucket": "my-bucket", "blob": "sessions/s1/raw.webm"}
    assert out == tmp_path / "raw.webm"
    assert out.read_bytes() == b"fake video bytes"


def _last_log_line(capsys):
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_stage_success_logs_one_json_line(capsys):
    pipeline._session_id.set("t1")
    assert pipeline._stage("demo", lambda: 42) == 42
    line = _last_log_line(capsys)
    assert line["session_id"] == "t1"
    assert line["service"] == "audio"
    assert line["stage"] == "demo"
    assert line["status"] == "ok"
    assert line["severity"] == "INFO"
    assert line["error"] is None
    assert isinstance(line["duration_ms"], int)


def test_stage_failure_logs_an_error_line_and_wraps_the_exception(capsys):
    pipeline._session_id.set("t2")
    with pytest.raises(pipeline.StageError) as exc:
        pipeline._stage("boom", lambda: 1 / 0)
    assert exc.value.stage == "boom"
    line = _last_log_line(capsys)
    assert line["session_id"] == "t2"
    assert line["severity"] == "ERROR"
    assert line["status"] == "error"
    assert "ZeroDivisionError" in line["error"]