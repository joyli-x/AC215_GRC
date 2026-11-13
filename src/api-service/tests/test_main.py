"""The front desk saves the upload, calls each service with the same path, and merges the answers."""
import json
import httpx

import pytest
from fastapi.testclient import TestClient

import main

AUDIO = {"transcript": "I led the migration.", "metrics": {"speaking_rate_wpm": 140, "filler_count": 2}}
VISUAL = {"session_id": "x", "fps_analyzed": 10, "quality_flags": ["ok"], "windows": [
    {"face_visible": True, "gaze_on_camera_ratio": 0.8},
    {"face_visible": False, "gaze_on_camera_ratio": None},
]}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def calls(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "SESSIONS_DIR", tmp_path)
    seen = []

    async def fake_post(service, url, payload):
        seen.append((service, payload))
        return {"audio": AUDIO, "visual": VISUAL, "rag": {"evaluation": {"scores": {"relevance": 4}}}}[service]

    monkeypatch.setattr(main, "post_json", fake_post)
    return seen


def upload(**form):
    return TestClient(main.app).post("/analyze", files={"video": ("clip.webm", b"fake video")}, data=form)


def test_analyze_merges_services(calls, tmp_path):
    r = upload(session_id="abc", question_id="q1", question_text="Tell me about a migration.")
    assert r.status_code == 200
    body = r.json()
    assert (tmp_path / "abc" / "abc.webm").read_bytes() == b"fake video"
    assert [s for s, _ in calls] == ["audio", "visual", "rag"]
    assert calls[0][1] == calls[1][1] == {"session_id": "abc", "media_path": str(tmp_path / "abc" / "abc.webm")}
    rag = calls[2][1]
    assert rag["question_id"] == "q1" and rag["answer_text"] == "I led the migration."
    assert body["delivery_signals"]["gaze_on_camera_ratio_mean"] == 0.8
    assert body["delivery_signals"]["face_visible_ratio"] == 0.5
    assert body["evaluation"]["evaluation"]["scores"] == {"relevance": 4}
    assert json.loads((tmp_path / "abc" / "result.json").read_text())["session_id"] == "abc"


def test_no_question_skips_evaluation(calls):
    body = upload().json()
    assert [s for s, _ in calls] == ["audio", "visual"]
    assert body["evaluation"] is None and body["session_id"].startswith("s")


def test_bad_session_id_rejected(calls):
    assert upload(session_id="../etc").status_code == 422
    assert calls == []


def test_both_analysis_services_failing_is_502(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "SESSIONS_DIR", tmp_path)

    async def broken(service, url, payload):
        raise main.ServiceError(service, "unreachable")

    monkeypatch.setattr(main, "post_json", broken)
    r = upload(session_id="abc")
    assert r.status_code == 502
    assert "audio service failed" in r.json()["detail"] and "visual service failed" in r.json()["detail"]


def failing(monkeypatch, tmp_path, down):
    """Fake services where the ones named in `down` are unreachable."""
    monkeypatch.setattr(main, "SESSIONS_DIR", tmp_path)
    seen = []

    async def fake_post(service, url, payload):
        seen.append(service)
        if service in down:
            raise main.ServiceError(service, "unreachable (ConnectError)")
        return {"audio": AUDIO, "visual": VISUAL, "rag": {"evaluation": {"scores": {"relevance": 4}}}}[service]

    monkeypatch.setattr(main, "post_json", fake_post)
    return seen


def test_audio_down_still_returns_face_results_and_skips_grading(monkeypatch, tmp_path):
    seen = failing(monkeypatch, tmp_path, {"audio"})
    r = upload(session_id="abc", question_text="Tell me about a migration.")
    body = r.json()
    assert r.status_code == 200 and body["status"] == "partial"
    assert [u["service"] for u in body["unavailable"]] == ["audio"]
    assert body["audio"] is None and body["visual"] == VISUAL
    assert body["evaluation"] is None and "rag" not in seen         # grading needs the transcript
    assert body["delivery_signals"]["gaze_on_camera_ratio_mean"] == 0.8
    assert body["delivery_signals"]["speaking_rate_wpm"] is None
    assert json.loads((tmp_path / "abc" / "result.json").read_text())["status"] == "partial"


def test_visual_down_still_returns_speech_and_grading(monkeypatch, tmp_path):
    failing(monkeypatch, tmp_path, {"visual"})
    body = upload(session_id="abc", question_text="Tell me about a migration.").json()
    assert body["status"] == "partial" and [u["service"] for u in body["unavailable"]] == ["visual"]
    assert body["audio"] == AUDIO and body["visual"] is None
    assert body["evaluation"]["evaluation"]["scores"] == {"relevance": 4}
    assert body["delivery_signals"]["face_visible_ratio"] is None


def test_grading_down_keeps_speech_and_face_results(monkeypatch, tmp_path):
    failing(monkeypatch, tmp_path, {"rag"})
    body = upload(session_id="abc", question_text="Tell me about a migration.").json()
    assert body["status"] == "partial" and [u["service"] for u in body["unavailable"]] == ["rag"]
    assert body["audio"] == AUDIO and body["visual"] == VISUAL and body["evaluation"] is None


def test_all_services_up_is_complete(calls):
    body = upload(question_text="Tell me about a migration.").json()
    assert body["status"] == "complete" and body["unavailable"] == []


def test_health_reports_each_service(monkeypatch):
    async def status(url):
        return "down" if url == main.VISUAL_URL else "ok"

    monkeypatch.setattr(main, "service_status", status)
    assert TestClient(main.app).get("/health").json() == {
        "ok": True, "services": {"audio": "ok", "visual": "down", "rag": "ok"}}


def test_company_context_reaches_evaluation(calls):
    response = upload(session_id="company-answer", question_id="q1", company_specific="true", company="amazon")
    assert response.status_code == 200
    rag = calls[2][1]
    assert rag["company_specific"] is True and rag["company"] == "amazon"
    assert rag["session_id"] == "company-answer"


def test_questions_forwards_company_and_request_id(monkeypatch):
    seen = []
    real_client = httpx.AsyncClient
    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"questions": []})
    monkeypatch.setattr(main.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    payload = {"job_description": "APIs", "resume_text": "Python", "company_specific": True, "company": "microsoft"}
    response = TestClient(main.app).post("/questions", json=payload, headers={"X-Request-ID": "company-request"})
    assert response.status_code == 200
    assert json.loads(seen[0].content) == payload
    assert seen[0].headers["X-Request-ID"] == response.headers["X-Request-ID"] == "company-request"


def test_company_catalog_proxy(monkeypatch):
    async def catalog():
        return {"companies": [{"id": "amazon", "name": "Amazon"}]}
    monkeypatch.setattr(main, "company_catalog", catalog)
    assert TestClient(main.app).get("/companies").json()["companies"][0]["id"] == "amazon"


def test_questions_unavailable_returns_502(monkeypatch):
    real_client = httpx.AsyncClient
    def fail(request):
        raise httpx.ConnectError("offline")
    monkeypatch.setattr(main.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(fail), **kw))
    assert TestClient(main.app).post("/questions", json={}).status_code == 502
    assert TestClient(main.app).post("/questions", content="invalid").status_code == 400


@pytest.mark.anyio
async def test_private_cloud_run_uses_cached_audience_token(monkeypatch):
    import google.oauth2.id_token
    main._tokens.clear()
    seen = []
    def fetch(request, audience):
        seen.append(audience)
        return "test-token"
    monkeypatch.setattr(google.oauth2.id_token, "fetch_id_token", fetch)
    for path in ("/v1/questions/select", "/health"):
        headers = await main.auth_headers("https://rag.example.run.app" + path, "session-1")
        assert headers["Authorization"] == "Bearer test-token"
        assert headers["X-Session-ID"] == "session-1"
    assert seen == ["https://rag.example.run.app"]
    assert "Authorization" not in await main.auth_headers("http://interview-rag:8080/health")
    main._tokens.clear()
