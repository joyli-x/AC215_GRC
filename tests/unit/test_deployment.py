"""Exercise release configuration and smoke-test failure behavior without a cluster."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "infra/k8s" / f"{name}.py")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def test_render_uses_shared_state_and_immutable_images(tmp_path):
    render = module("render")
    images = {name: f"us-central1-docker.pkg.dev/project/grc/{name}@sha256:" + "b" * 64 for name in render.SERVICES}
    mapping = tmp_path / "images.json"
    mapping.write_text(json.dumps(images))
    data = render.manifests("project", "us-central1", "grc", "a" * 40, images_json=mapping)
    deployments = {o["metadata"]["name"]: o for o in data["items"] if o["kind"] == "Deployment"}
    for name, deployment in deployments.items():
        container = deployment["spec"]["template"]["spec"]["containers"][0]
        assert container["image"] == images[name]
        assert "startupProbe" in container and "readinessProbe" in container
        assert all("hostPath" not in volume for volume in deployment["spec"]["template"]["spec"].get("volumes", []))
    api_env = deployments["api-service"]["spec"]["template"]["spec"]["containers"][0]["env"]
    assert next(e for e in api_env if e["name"] == "DATABASE_URL")["valueFrom"]["secretKeyRef"]["name"] == "grc-database"
    images["visual"] = "unverified:latest"
    mapping.write_text(json.dumps(images))
    with pytest.raises(ValueError, match="immutable"):
        render.manifests("project", "us-central1", "grc", "a" * 40, images_json=mapping)


def test_live_smoke_rejects_mocked_grading(tmp_path, monkeypatch):
    smoke = module("smoke")
    video = tmp_path / "answer.webm"
    video.write_bytes(b"controlled test")
    monkeypatch.setattr(smoke, "request", lambda *args, **kwargs: {
        "grading": {"status": "done"}, "history": {"saved": True}, "evaluation": {"mock": True}})
    with pytest.raises(RuntimeError, match="mocked downstream"):
        smoke.upload("https://example.org", video, "this-tests-own-browser")


def test_smoke_rechecks_expected_model_instead_of_reusing_old_state(tmp_path, monkeypatch):
    smoke = module("smoke")
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"client_id": "old", "first": "s1", "retry": "s2"}))
    monkeypatch.setattr(smoke, "request", lambda *args, **kwargs: {})
    uploads = []

    def upload(*args):
        uploads.append(args)
        return {"session_id": f"s{len(uploads)}", "visual": {"gaze_model": {"version": "old-model"}}}

    monkeypatch.setattr(smoke, "upload", upload)

    def request(_base, path, *_args, **_kwargs):
        return {"followups": []} if path.endswith("/followups") else {}

    monkeypatch.setattr(smoke, "request", request)
    with pytest.raises(RuntimeError, match="expected model"):
        smoke.run("https://example.org", state, tmp_path / "clip.webm", "new-model")
    assert len(uploads) == 2
