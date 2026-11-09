"""MS3: /analyze accepts media_uri (local path or gs://) and still accepts the old media_path."""
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from google.api_core.exceptions import NotFound  # noqa: E402

from app import api  # noqa: E402
from app.pipeline import StageError  # noqa: E402


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(api.s1_transcribe, "load_models", lambda: None)  # don't load Whisper
    with TestClient(api.app) as c:
        yield c


def test_media_uri_and_old_media_path_both_work(client, monkeypatch):
    calls = []
    monkeypatch.setattr(api, "run_pipeline", lambda sid, uri: calls.append((sid, uri)) or {"ok": True})

    assert client.post("/analyze", json={"session_id": "a", "media_uri": "gs://b/x.webm"}).status_code == 200
    assert client.post("/analyze", json={"session_id": "b", "media_path": "/tmp/x.webm"}).status_code == 200
    assert calls == [("a", "gs://b/x.webm"), ("b", "/tmp/x.webm")]


def test_media_uri_wins_when_both_are_sent(client, monkeypatch):
    calls = []
    monkeypatch.setattr(api, "run_pipeline", lambda sid, uri: calls.append(uri) or {"ok": True})
    client.post("/analyze", json={"session_id": "a", "media_uri": "gs://b/new.webm", "media_path": "/old.webm"})
    assert calls == ["gs://b/new.webm"]


def test_missing_media_field_is_422(client):
    r = client.post("/analyze", json={"session_id": "c"})
    assert r.status_code == 422
    assert r.json()["detail"]["error"] == "media_uri is required"


def test_missing_gs_object_is_a_422_not_a_500(client, monkeypatch):
    def boom(sid, uri):
        raise StageError("s0_prep", NotFound("no such object"))

    monkeypatch.setattr(api, "run_pipeline", boom)
    r = client.post("/analyze", json={"session_id": "d", "media_uri": "gs://b/missing.webm"})
    assert r.status_code == 422
    assert r.json()["detail"]["stage"] == "s0_prep"


def test_bad_session_id_is_rejected(client):
    r = client.post("/analyze", json={"session_id": "../x", "media_uri": "gs://b/x.webm"})
    assert r.status_code == 422