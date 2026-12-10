"""GCS requests must not leave each video's transient files on a long-running pod (Kubernetes or Cloud Run)."""
import tempfile

from fastapi.testclient import TestClient

from app import api, pipeline


def test_kubernetes_cloud_request_cleans_temporary_workspace(monkeypatch, tmp_path):
    monkeypatch.setenv("MOCK", "0")
    monkeypatch.setenv("RUNTIME_ENV", "kubernetes")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    seen = []

    def run(session, media, out_dir, config):
        assert media.startswith("gs://")
        (out_dir / "temporary.wav").write_bytes(b"transient")
        seen.append(out_dir)
        return {"session_id": session}

    monkeypatch.setattr(pipeline, "_run", run)
    response = TestClient(api.app).post("/analyze", json={"session_id": "remote", "media_uri": "gs://test/clip.webm"})
    assert response.status_code == 200 and seen and not seen[0].exists()
    assert list(tmp_path.iterdir()) == []
