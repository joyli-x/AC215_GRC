import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # src/visual, so `import api` works


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("MOCK", "1")
    import api
    return TestClient(api.app)  # no `with`: skips the lifespan (shadow model load)


def test_mock_analyze_does_not_need_the_video(client):
    r = client.post("/analyze", json={"session_id": "v-1", "media_uri": "/nope/raw.webm"})
    assert r.status_code == 200, r.text
    assert r.json()["session_id"] == "v-1"
