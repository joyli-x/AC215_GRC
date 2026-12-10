"""GCS requests must not leave each video's transient files on a long-running pod."""
from pathlib import Path

from fastapi.testclient import TestClient

from app import api


def test_kubernetes_cloud_request_cleans_temporary_workspace(monkeypatch):
    monkeypatch.setenv("MOCK", "0")
    monkeypatch.setenv("RUNTIME_ENV", "kubernetes")
    seen = []

    def run(session, media, *, work_root):
        assert media.startswith("gs://")
        folder = work_root / session
        folder.mkdir()
        (folder / "temporary.wav").write_bytes(b"transient")
        seen.append(work_root)
        return {"session_id": session}

    monkeypatch.setattr(api, "run_pipeline", run)
    response = TestClient(api.app).post("/analyze", json={"session_id": "remote", "media_uri": "gs://test/clip.webm"})
    assert response.status_code == 200 and seen and not Path(seen[0]).exists()
