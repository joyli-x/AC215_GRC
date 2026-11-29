import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("MOCK", "1")
    from app import api
    return TestClient(api.app)  # no `with`: the lifespan (model loading) must not be needed in mock mode


def test_health(client):
    assert client.get("/health").json() == {"ok": True}


def test_mock_analyze_returns_example_with_session_id(client):
    # both field names, so this works whichever one api.py's request model uses
    r = client.post("/analyze", json={"session_id": "abc-1", "media_uri": "gs://x/y.webm",
                                      "media_path": "gs://x/y.webm"})
    assert r.status_code == 200, r.text
    assert r.json()["session_id"] == "abc-1"
    assert r.json()["transcript"]


def test_mock_works_with_the_container_layout(monkeypatch, tmp_path):
    """In the image the file is /app/app/mock.py: only 3 parent folders (CI crash, Nov 29)."""
    from pathlib import Path
    from app import mock
    (tmp_path / "01_audio_features.json").write_text('{"transcript": "hi"}')
    monkeypatch.setattr(mock, "_HERE", Path("/app/app/mock.py"))
    monkeypatch.setenv("MOCK_TEMPLATES", str(tmp_path))
    assert mock.response("s1") == {"transcript": "hi", "session_id": "s1"}
