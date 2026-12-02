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
    media = str(tmp_path / "abc" / "abc.webm")
    assert calls[0][1] == calls[1][1] == {"session_id": "abc", "media_uri": media, "media_path": media}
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
    assert body["grading"] == {"status": "skipped", "reason": "no_question"}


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
    assert body["grading"] == {"status": "skipped", "reason": "audio_unavailable"}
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
    assert body["grading"] == {"status": "unavailable", "reason": "rag_unavailable"}


def test_all_services_up_is_complete(calls):
    body = upload(question_text="Tell me about a migration.").json()
    assert body["status"] == "complete" and body["unavailable"] == []
    assert body["grading"] == {"status": "done", "reason": None}


def test_health_reports_each_service(monkeypatch):
    async def status(url):
        return "down" if url == main.VISUAL_URL else "ok"

    monkeypatch.setattr(main, "service_status", status)
    body = TestClient(main.app).get("/health").json()
    assert body["ok"] is True and body["mock"] is False
    assert body["services"] == {"audio": "ok", "visual": "down", "rag": "ok"}


# ---- Milestone 3: Cloud Storage, identity tokens, mock mode, stage logs ----

class FakeBucket:
    """Stands in for the sessions bucket: remembers what was written."""
    def __init__(self):
        self.objects = {}

    def write(self, name, data):
        self.objects[name] = data


@pytest.fixture
def bucket(monkeypatch, calls):
    fake = FakeBucket()
    monkeypatch.setattr(main, "SESSIONS_BUCKET", "my-bucket")
    monkeypatch.setattr(main, "bucket_write", fake.write)
    return fake


def test_cloud_mode_uploads_to_bucket_and_passes_gs_uri(calls, bucket, tmp_path):
    r = upload(session_id="abc")
    assert r.status_code == 200
    assert bucket.objects["sessions/abc/raw.webm"] == b"fake video"
    assert not (tmp_path / "abc").exists()  # nothing kept on local disk
    job = calls[0][1]
    assert job["media_uri"] == "gs://my-bucket/sessions/abc/raw.webm"
    assert job["media_path"] == job["media_uri"]  # MS2 services still read media_path
    assert json.loads(bucket.objects["sessions/abc/result.json"])["session_id"] == "abc"


def test_local_mode_passes_media_uri_too(calls, tmp_path):
    upload(session_id="abc")
    assert calls[0][1]["media_uri"] == str(tmp_path / "abc" / "abc.webm")


@pytest.mark.anyio
async def test_private_https_services_get_identity_token(monkeypatch):
    monkeypatch.setattr(main, "fetch_id_token", lambda audience: f"token-for-{audience}")
    main._tokens.clear()
    headers = await main.auth_headers("https://audio-xyz.a.run.app/analyze")
    assert headers["Authorization"] == "Bearer token-for-https://audio-xyz.a.run.app"
    main._tokens.clear()
    assert "Authorization" not in await main.auth_headers("http://audio:8000/analyze")


def test_mock_mode_answers_without_calling_services(monkeypatch, calls, tmp_path):
    monkeypatch.setattr(main, "MOCK", True)
    body = upload(session_id="abc", question_text="Tell me about a migration.").json()
    assert calls == []
    assert body["mock"] is True
    assert body["session_id"] == "abc"
    assert body["audio"]["transcript"] and body["visual"]["windows"] and body["evaluation"]


def test_stage_logs_are_json_lines(calls, capsys):
    upload(session_id="abc")
    lines = [json.loads(l) for l in capsys.readouterr().out.splitlines() if l.startswith("{")]
    stages = {l["stage"]: l for l in lines}
    assert {"upload", "audio", "visual", "total"} <= set(stages)
    assert stages["audio"] == {**stages["audio"], "session_id": "abc", "service": "api-service", "status": "ok", "error": None}
    assert isinstance(stages["total"]["duration_ms"], int)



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


# ---- Consented gaze training data: consent, calibration task, withdrawal (docs/gaze_training_data.md) ----

TASK = {"schema_version": 1, "completed": True, "app_version": "test", "screen": {"width_px": 1512, "height_px": 982},
        "steps": [{"target": "camera", "start_s": 2.1, "end_s": 12.1},
                  {"target": "screen_script", "start_s": 12.9, "end_s": 27.9},
                  {"target": "top_left", "start_s": 28.7, "end_s": 33.7},
                  {"target": "camera", "start_s": 34.5, "end_s": 44.5}]}


@pytest.fixture
def gaze(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "SESSIONS_DIR", tmp_path)
    monkeypatch.setattr(main, "GAZE_USER_HASH_SALT", "test-salt")
    seen = []

    async def fake_post(service, url, payload):
        seen.append((service, payload))
        return VISUAL

    monkeypatch.setattr(main, "post_json", fake_post)
    return seen


def consent(sid, client_id="browser-1", agree=True):
    return TestClient(main.app).post(f"/sessions/{sid}/consent",
        json={"training_consent": agree, "consent_version": "2026-11-v1", "client_id": client_id})


def calibration(sid, task=TASK):
    return TestClient(main.app).post(f"/sessions/{sid}/calibration",
        files={"video": ("calibration.webm", b"cal video")}, data={"gaze_task": json.dumps(task)})


def test_consent_is_written_with_a_pseudonymous_hash(gaze, tmp_path, capsys):
    r = consent("s1")
    assert r.status_code == 200
    c = json.loads((tmp_path / "s1" / "consent.json").read_text())
    assert c["schema_version"] == 1 and c["session_id"] == "s1" and c["training_consent"] is True
    assert c["consent_version"] == "2026-11-v1" and c["withdrawn_at"] is None
    assert len(c["user_hash"]) == 64 and "browser-1" not in json.dumps(c)
    assert "browser-1" not in capsys.readouterr().out            # client_id never logged
    # same browser -> same hash; another browser -> different; another salt -> different
    consent("s2")
    assert json.loads((tmp_path / "s2" / "consent.json").read_text())["user_hash"] == c["user_hash"]
    consent("s3", client_id="browser-2")
    assert json.loads((tmp_path / "s3" / "consent.json").read_text())["user_hash"] != c["user_hash"]


def test_consent_rejects_bad_input(gaze):
    assert TestClient(main.app).post("/sessions/s1/consent", json={"training_consent": "yes"}).status_code == 422
    assert consent("bad id!").status_code == 422


def test_calibration_with_consent_keeps_features(gaze, tmp_path):
    consent("s1")
    r = calibration("s1")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["keep_features"] is True and body["completed"] is True
    assert (tmp_path / "s1" / "calibration.webm").read_bytes() == b"cal video"
    assert json.loads((tmp_path / "s1" / "gaze_task.json").read_text())["steps"] == TASK["steps"]
    assert gaze == [("visual", {"session_id": "s1", "media_uri": str(tmp_path / "s1" / "calibration.webm"),
                                "media_path": str(tmp_path / "s1" / "calibration.webm"), "keep_features": True})]


def test_calibration_without_consent_keeps_nothing(gaze):
    consent("s1", agree=False)
    assert calibration("s1").json()["keep_features"] is False
    assert gaze[0][1]["keep_features"] is False
    # no consent.json at all is the same as no consent
    assert calibration("s9").json()["keep_features"] is False


def test_calibration_validates_the_task(gaze):
    consent("s1")
    bad_target = {**TASK, "steps": [{"target": "ceiling", "start_s": 0, "end_s": 5}, TASK["steps"][0]]}
    assert calibration("s1", bad_target).status_code == 422
    backwards = {**TASK, "steps": [{"target": "camera", "start_s": 5, "end_s": 2}]}
    assert calibration("s1", backwards).status_code == 422
    no_camera = {**TASK, "steps": [{"target": "top_left", "start_s": 0, "end_s": 5}]}
    assert calibration("s1", no_camera).status_code == 422
    wrong_schema = {**TASK, "schema_version": 2}
    assert calibration("s1", wrong_schema).status_code == 422
    r = TestClient(main.app).post("/sessions/s1/calibration",
        files={"video": ("calibration.webm", b"x")}, data={"gaze_task": "not json"})
    assert r.status_code == 422
    assert gaze == []


def test_calibration_survives_visual_outage(monkeypatch, gaze):
    async def broken(service, url, payload):
        raise main.ServiceError(service, "unreachable")
    monkeypatch.setattr(main, "post_json", broken)
    consent("s1")
    body = calibration("s1").json()
    assert body["status"] == "partial" and body["keep_features"] is True


def test_withdraw_marks_every_session_of_that_user_and_deletes_features(gaze, tmp_path):
    consent("s1"); consent("s2"); consent("s3", client_id="browser-2")
    for s in ("s1", "s2", "s3"):
        (tmp_path / s / "calibration_evaluate.parquet").write_bytes(b"features")
    r = TestClient(main.app).post("/consent/withdraw", json={"client_id": "browser-1"})
    assert r.status_code == 200 and r.json()["withdrawn_sessions"] == 2
    for s in ("s1", "s2"):
        c = json.loads((tmp_path / s / "consent.json").read_text())
        assert c["withdrawn_at"] and c["training_consent"] is True
        assert not (tmp_path / s / "calibration_evaluate.parquet").exists()
    assert json.loads((tmp_path / "s3" / "consent.json").read_text())["withdrawn_at"] is None
    assert (tmp_path / "s3" / "calibration_evaluate.parquet").exists()
    # after withdrawal a new calibration for an old session keeps nothing
    assert calibration("s1").json()["keep_features"] is False


def test_withdraw_with_the_code_needs_no_browser(gaze, tmp_path):
    """MS3 Q&A fix: consent can be withdrawn without the page (cleared storage, other device)."""
    code = consent("s1").json()["withdraw_code"]
    consent("s2", client_id="browser-2")
    (tmp_path / "s1" / "calibration_evaluate.parquet").write_bytes(b"features")
    assert code == json.loads((tmp_path / "s1" / "consent.json").read_text())["user_hash"]
    r = TestClient(main.app).post("/consent/withdraw", json={"withdraw_code": code.upper()})
    assert r.status_code == 200 and r.json()["withdrawn_sessions"] == 1
    assert json.loads((tmp_path / "s1" / "consent.json").read_text())["withdrawn_at"]
    assert not (tmp_path / "s1" / "calibration_evaluate.parquet").exists()
    assert json.loads((tmp_path / "s2" / "consent.json").read_text())["withdrawn_at"] is None


def test_withdraw_rejects_a_malformed_code(gaze):
    for body in ({"withdraw_code": "abc"}, {"withdraw_code": 5}, {}):
        assert TestClient(main.app).post("/consent/withdraw", json=body).status_code == 422


class FakeBucketFull(FakeBucket):
    def read(self, name):
        return self.objects.get(name)

    def delete(self, name):
        self.objects.pop(name, None)

    def list(self, prefix):
        return [n for n in self.objects if n.startswith(prefix)]


def test_consent_flow_in_cloud_mode(gaze, monkeypatch):
    fake = FakeBucketFull()
    monkeypatch.setattr(main, "SESSIONS_BUCKET", "my-bucket")
    for fn in ("write", "read", "delete", "list"):
        monkeypatch.setattr(main, f"bucket_{fn}", getattr(fake, fn))
    consent("s1")
    assert json.loads(fake.objects["sessions/s1/consent.json"])["training_consent"] is True
    body = calibration("s1").json()
    assert body["keep_features"] is True
    assert fake.objects["sessions/s1/calibration.webm"] == b"cal video"
    assert gaze[0][1]["media_uri"] == "gs://my-bucket/sessions/s1/calibration.webm"
    fake.objects["sessions/s1/calibration_evaluate.parquet"] = b"features"
    r = TestClient(main.app).post("/consent/withdraw", json={"client_id": "browser-1"})
    assert r.json()["withdrawn_sessions"] == 1
    assert "sessions/s1/calibration_evaluate.parquet" not in fake.objects
    assert json.loads(fake.objects["sessions/s1/consent.json"])["withdrawn_at"]


# ---- blank transcript vs audio failure (MS3 feedback): they look alike but are different ----

SILENT_AUDIO = {"transcript": "", "words": [], "metrics": {"speaking_rate_wpm": None, "filler_count": 0},
                "warnings": [{"code": "NO_SPEECH", "message": "No words were transcribed"}]}


def test_blank_transcript_is_a_complete_result_not_a_failure(monkeypatch, tmp_path):
    """Audio SUCCEEDED but heard nothing: nothing failed, so the result is complete; grading is skipped."""
    monkeypatch.setattr(main, "SESSIONS_DIR", tmp_path)
    seen = []

    async def fake_post(service, url, payload):
        seen.append(service)
        return {"audio": SILENT_AUDIO, "visual": VISUAL}[service]

    monkeypatch.setattr(main, "post_json", fake_post)
    body = upload(session_id="abc", question_text="Tell me about a migration.").json()
    assert body["status"] == "complete" and body["unavailable"] == []
    assert body["audio"]["warnings"][0]["code"] == "NO_SPEECH"
    assert body["grading"] == {"status": "skipped", "reason": "no_speech"}
    assert body["evaluation"] is None and "rag" not in seen          # never sent a blank answer to grade
    assert body["visual"] == VISUAL


def test_audio_http_failure_with_visual_is_partial_not_no_speech(monkeypatch, tmp_path):
    """Audio FAILED (a real HTTP 500 through post_json) while visual worked: partial, audio unavailable."""
    monkeypatch.setattr(main, "SESSIONS_DIR", tmp_path)
    monkeypatch.setattr(main, "AUDIO_URL", "http://audio.test")
    monkeypatch.setattr(main, "VISUAL_URL", "http://visual.test")
    hits = []

    def handler(request):
        hits.append(request.url.host)
        if request.url.host == "audio.test":
            return httpx.Response(500, json={"error": "transcription crashed", "stage": "s1_transcribe"})
        return httpx.Response(200, json=VISUAL)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(main.httpx, "AsyncClient",
                        lambda *a, **kw: real_client(*a, **{**kw, "transport": httpx.MockTransport(handler)}))
    body = upload(session_id="abc", question_text="Tell me about a migration.").json()
    assert body["status"] == "partial"
    assert [u["service"] for u in body["unavailable"]] == ["audio"]
    assert "HTTP 500" in body["unavailable"][0]["detail"]
    assert body["grading"] == {"status": "skipped", "reason": "audio_unavailable"}   # not "no_speech"
    assert body["audio"] is None and body["visual"] == VISUAL
    assert sorted(hits) == ["audio.test", "visual.test"]               # grading never called


def test_whitespace_only_transcript_counts_as_no_speech():
    assert main.grading_precondition("q", {"transcript": "  \n "}) == {"status": "skipped", "reason": "no_speech"}
    assert main.grading_precondition("q", {"transcript": None}) == {"status": "skipped", "reason": "no_speech"}
    assert main.grading_precondition("q", {"transcript": "I led it."}) is None
    assert main.grading_precondition("", {"transcript": "I led it."})["reason"] == "no_question"
    assert main.grading_precondition("q", None)["reason"] == "audio_unavailable"
