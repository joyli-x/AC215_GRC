"""The front desk saves the upload, calls each service with the same path, and merges the answers."""
import json

import pytest
from fastapi.testclient import TestClient

import main

AUDIO = {"transcript": "I led the migration.", "metrics": {"speaking_rate_wpm": 140, "filler_count": 2}}
VISUAL = {"session_id": "x", "fps_analyzed": 10, "quality_flags": ["ok"], "windows": [
    {"face_visible": True, "gaze_on_camera_ratio": 0.8},
    {"face_visible": False, "gaze_on_camera_ratio": None},
]}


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


def test_service_failure_is_502(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "SESSIONS_DIR", tmp_path)

    async def broken(service, url, payload):
        raise main.ServiceError(service, "unreachable")

    monkeypatch.setattr(main, "post_json", broken)
    r = upload(session_id="abc")
    assert r.status_code == 502 and "service failed" in r.json()["detail"]


def test_health_reports_each_service(monkeypatch):
    async def status(url):
        return "down" if url == main.VISUAL_URL else "ok"

    monkeypatch.setattr(main, "service_status", status)
    assert TestClient(main.app).get("/health").json() == {
        "ok": True, "services": {"audio": "ok", "visual": "down", "rag": "ok"}}
