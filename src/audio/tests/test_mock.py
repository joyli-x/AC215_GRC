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
