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
    monkeypatch.setattr(smoke, "identify", lambda _base: "t" * 43)

    def request(_base, path, *_args, **_kwargs):
        return {"followups": []} if path.endswith("/followups") else {}

    monkeypatch.setattr(smoke, "request", request)
    with pytest.raises(RuntimeError, match="expected model"):
        smoke.run("https://example.org", state, tmp_path / "clip.webm", "new-model")
    assert len(uploads) == 2


class Reply:
    def __init__(self, body, cookies=()):
        self.body, self.cookies = body, list(cookies)
        self.headers = self

    def get_all(self, name):
        return self.cookies if name == "Set-Cookie" else None

    def read(self, *_args):
        return json.dumps(self.body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def test_smoke_uses_its_own_identity_cookie_and_keeps_it_private(tmp_path, monkeypatch):
    """The API keeps history only for a browser with the grc_learner cookie, which only GET /me with
    X-GRC-Page: 1 hands out. Every later call sends it; no X-Client-ID, no client_id field."""
    smoke = module("smoke")
    token = "k" * 43
    sent = []

    def urlopen(req, timeout):
        headers = {k.lower(): v for k, v in req.header_items()}
        sent.append((req.get_method(), req.full_url, headers, req.data or b""))
        path = req.full_url.split("/api", 1)[1]
        if path == "/me":
            assert headers.get("x-grc-page") == "1" and "cookie" not in headers
            return Reply({"user": "x"}, [f"grc_learner={token}; HttpOnly; Path=/; SameSite=strict; Secure"])
        assert headers.get("cookie") == f"grc_learner={token}"
        if path == "/analyze":
            n = sum(1 for s in sent if s[1].endswith("/analyze"))
            return Reply({"session_id": f"s{n}", "grading": {"status": "done"}, "history": {"saved": True}})
        if path.endswith("/followups"):
            return Reply({"followups": []})
        if path == "/sessions/s2":
            return Reply({"attempts": [{"session_id": "s1"}, {"session_id": "s2"}]})
        if path == "/progress":
            return Reply({"session_count": 2})
        if path == "/ready":
            return Reply({"pod": "api-1"})
        return Reply({})

    monkeypatch.setattr(smoke.urllib.request, "urlopen", urlopen)
    video = tmp_path / "clip.webm"
    video.write_bytes(b"speech")
    state = tmp_path / "state.json"
    assert smoke.run("https://example.org", state, video)["passed"]
    assert all("x-client-id" not in headers and b"client_id" not in body for _m, _u, headers, body in sent)
    assert json.loads(state.read_text()) == {"learner": token, "first": "s1", "retry": "s2"}
    assert state.stat().st_mode & 0o077 == 0
    # a later run (scaling) reuses that identity without a new /me or a new upload
    sent.clear()
    assert smoke.run("https://example.org", state)["passed"]
    assert not any(u.endswith("/me") or u.endswith("/analyze") for _m, u, _h, _b in sent)


def test_smoke_fails_when_the_api_sets_no_identity_cookie(monkeypatch):
    smoke = module("smoke")
    monkeypatch.setattr(smoke.urllib.request, "urlopen", lambda req, timeout: Reply({}))
    with pytest.raises(RuntimeError, match="no identity cookie"):
        smoke.identify("https://example.org")


def test_no_script_puts_the_smoke_cookie_in_the_evidence():
    """smoke.py's --state holds its test identity's cookie; evidence folders are uploaded or put in reports."""
    import re
    for script in (ROOT / "infra/k8s").glob("*.sh"):
        for state in re.findall(r'--state\s+"?([^"\s]+)', script.read_text()):
            assert "EVIDENCE_DIR" not in state, (script.name, state)


def test_the_gke_ingress_redirects_plain_http_to_https():
    """Audit: http://APP_DOMAIN reached the app, which set the identity cookie without Secure."""
    items = module("render").manifests("p", "us-central1", "grc", "a" * 40, domain="interview.example.org")["items"]
    by_kind = {o["kind"]: o for o in items}
    ingress = by_kind["Ingress"]["metadata"]["annotations"]
    config = by_kind["FrontendConfig"]
    assert ingress["networking.gke.io/v1beta1.FrontendConfig"] == config["metadata"]["name"]
    assert config["spec"]["redirectToHttps"]["enabled"] is True


def test_the_gke_load_balancer_waits_longer_than_nginx():
    """Audit: the load balancer gave up on /analyze at 900 s with its own 502, before nginx's 504 (which the page
    reads as 'may still finish'), so the page offered to send an answer again that was still being saved."""
    import re
    items = module("render").manifests("p", "us-central1", "grc", "a" * 40, domain="interview.example.org")["items"]
    backend = next(o for o in items if o["kind"] == "BackendConfig")
    nginx = (ROOT / "src/frontend/nginx.conf").read_text()
    read_timeout = int(re.search(r"proxy_read_timeout (\d+)s;", nginx).group(1))
    assert backend["spec"]["timeoutSec"] > read_timeout


def test_nginx_takes_the_largest_multipart_answer_api_service_takes():
    """Audit: a 500 MiB video plus its form fields is over nginx's 500m, so local compose refused (with nginx's HTML
    413) a video the page had accepted; api-service allows the video plus MULTIPART_SLACK."""
    import re
    nginx = (ROOT / "src/frontend/nginx.conf").read_text()
    main = (ROOT / "src/api-service/main.py").read_text()
    body = int(re.search(r"client_max_body_size (\d+)m;", nginx).group(1)) * 1024 * 1024
    upload = eval(re.search(r"^UPLOAD_MAX_BYTES = ([\d *]+)", main, re.M).group(1))
    slack = eval(re.search(r"^MULTIPART_SLACK = ([\d *]+)", main, re.M).group(1))
    assert body >= upload + slack


def test_every_served_pod_keeps_serving_while_the_load_balancer_drops_it():
    """Live scaling demo: right after 3 -> 1 the load balancer still sent a request to a stopping api-service pod (502)."""
    items = module("render").manifests("p", "us-central1", "grc", "a" * 40, domain="interview.example.org")["items"]
    for d in (i for i in items if i["kind"] == "Deployment"):
        container = d["spec"]["template"]["spec"]["containers"][0]
        assert container["lifecycle"]["preStop"]["sleep"]["seconds"] >= 15, d["metadata"]["name"]


def test_the_question_bank_job_outlasts_chromadb_starting():
    """chromadb's headless DNS name exists only once its pod is ready: two fast retries failed the first GKE deploy."""
    items = module("render").manifests("p", "us-central1", "grc", "a" * 40, domain="interview.example.org")["items"]
    job = next(i for i in items if i["kind"] == "Job")
    assert job["spec"]["backoffLimit"] >= 5
