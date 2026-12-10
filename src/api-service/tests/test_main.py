"""The front desk saves the upload, calls each service with the same path, and merges the answers."""
import asyncio
import time
import json
import types
from pathlib import Path
import re
import httpx

import pytest
from fastapi.testclient import TestClient

import identity
import main
from conftest import page_client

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


_browsers = {}


@pytest.fixture(autouse=True)
def fresh_browsers():
    _browsers.clear()
    yield
    _browsers.clear()


def browser(name="browser-1"):
    """One TestClient per simulated browser: each keeps its own identity cookie."""
    if name not in _browsers:
        _browsers[name] = page_client()
    return _browsers[name]


def upload(who="browser-1", **form):
    return browser(who).post("/analyze", files={"video": ("clip.webm", b"fake video")}, data=form)


def test_analyze_merges_services(calls, tmp_path, monkeypatch):
    seen_video = []
    real_post = main.post_json

    async def peek(service, url, payload):
        if service == "audio":
            seen_video.append(open(payload["media_uri"], "rb").read())
        return await real_post(service, url, payload)
    monkeypatch.setattr(main, "post_json", peek)
    r = upload(session_id="abc", question_id="q1", question_text="Tell me about a migration.")
    assert r.status_code == 200
    body = r.json()
    assert seen_video == [b"fake video"]                       # audio and visual read the saved upload...
    media = calls[0][1]["media_uri"]
    assert not Path(media).exists()                            # ...and it is deleted afterwards
    assert [s for s, _ in calls] == ["audio", "visual", "rag"]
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
    assert not (tmp_path / "abc" / "owner.json").exists()         # claimed by this answer, nothing saved: free again
    assert upload().status_code == 502
    assert sorted(x.name for x in tmp_path.iterdir()) == ["abc"]  # a generated id leaves no empty folder behind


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
    body = page_client().get("/health").json()
    assert body["ok"] is True and body["mock"] is False
    assert body["services"] == {"audio": "ok", "visual": "down", "rag": "ok"}


# ---- Milestone 3: Cloud Storage, identity tokens, mock mode, stage logs ----

class FakeBucket:
    """Stands in for the sessions bucket: remembers what was written (and every upload ever seen)."""
    def __init__(self):
        self.objects = {}
        self.uploaded = {}
        self.staged_missing = False              # True: /analyze looks the staged upload up for real

    def write(self, name, data):
        self.objects[name] = data

    def upload(self, name, fileobj):
        fileobj.seek(0)
        self.objects[name] = self.uploaded[name] = fileobj.read()

    def create(self, name, data):
        if name in self.objects:
            return False
        self.objects[name] = data
        return True

    def read(self, name):
        return self.objects.get(name)

    def delete(self, name):
        self.objects.pop(name, None)

    def list(self, prefix, match_glob=None):
        names = [n for n in self.objects if n.startswith(prefix)]
        if match_glob:                                   # GCS globs: * stays inside one path segment
            pattern = re.compile("".join("[^/]*" if c == "*" else re.escape(c) for c in match_glob))
            names = [n for n in names if pattern.fullmatch(n)]
        return names


def use_fake_bucket(monkeypatch):
    fake = FakeBucket()
    monkeypatch.setattr(main, "SESSIONS_BUCKET", "my-bucket")
    for fn in ("write", "upload", "create", "read", "delete", "list"):
        monkeypatch.setattr(main, f"bucket_{fn}", getattr(fake, fn))
    real = main.staged_upload

    def staged(user, upload_id):                 # a direct upload is in place unless a test says otherwise
        if fake.staged_missing:
            return real(user, upload_id)
        if main.upload_taken(user, upload_id) or not fake.create(main.staged_key(user, upload_id) + ".taken", b"n"):
            raise main.HTTPException(409, main.ALREADY_ANALYZED)
        return types.SimpleNamespace(md5_hash="fake-md5")         # found: its ticket is spent, as staged_upload does
    monkeypatch.setattr(main, "staged_upload", staged)
    return fake


@pytest.fixture
def bucket(monkeypatch, calls):
    return use_fake_bucket(monkeypatch)


def test_cloud_mode_uploads_to_bucket_and_passes_gs_uri(calls, bucket, tmp_path):
    r = upload(session_id="abc")
    assert r.status_code == 200
    [(raw, data)] = bucket.uploaded.items()
    # A name of its own per request: two requests for one session can't delete each other's video.
    assert re.fullmatch(r"sessions/abc/raw-[0-9a-f]{8}\.webm", raw) and data == b"fake video"
    assert raw not in bucket.objects                           # the video is deleted after analysis
    assert not (tmp_path / "abc").exists()  # nothing kept on local disk
    job = calls[0][1]
    assert job["media_uri"] == f"gs://my-bucket/{raw}"
    assert job["media_path"] == job["media_uri"]  # MS2 services still read media_path
    assert json.loads(bucket.objects["sessions/abc/result.json"])["session_id"] == "abc"


def test_local_mode_passes_media_uri_too(calls, tmp_path):
    """The local copy has a name of its own per request, as in the bucket: two runs never share a file."""
    upload(session_id="abc")
    upload(session_id="abc")
    first, second = calls[0][1]["media_uri"], calls[3][1]["media_uri"]
    assert re.fullmatch(re.escape(str(tmp_path / "abc")) + r"/raw-[0-9a-f]{8}\.webm", first) and first != second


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
    response = page_client().post("/questions", json=payload, headers={"X-Request-ID": "company-request"})
    assert response.status_code == 200
    assert json.loads(seen[0].content) == payload
    assert seen[0].headers["X-Request-ID"] == response.headers["X-Request-ID"] == "company-request"


def test_no_api_reply_is_kept_in_the_browsers_cache():
    """Audit: replies carrying a résumé or a transcript had no Cache-Control, so the browser's disk cache kept
    them after "Delete my history" / "Delete practice memory" removed the server copies."""
    client = page_client()
    for path in ("/me", "/sessions", "/sessions/none", "/progress", "/learner/memory", "/health"):
        assert client.get(path).headers.get("Cache-Control") == "no-store", path
    assert TestClient(main.app).get("/", headers={"Accept": "text/html"}).headers["Cache-Control"] == "no-cache"


def test_company_catalog_proxy(monkeypatch):
    async def catalog():
        return {"companies": [{"id": "amazon", "name": "Amazon"}]}
    monkeypatch.setattr(main, "company_catalog", catalog)
    assert page_client().get("/companies").json()["companies"][0]["id"] == "amazon"


def test_questions_unavailable_returns_502(monkeypatch):
    real_client = httpx.AsyncClient
    def fail(request):
        raise httpx.ConnectError("offline")
    monkeypatch.setattr(main.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(fail), **kw))
    assert page_client().post("/questions", json={}).status_code == 502
    assert page_client().post("/questions", content="invalid").status_code == 400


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
    return browser(client_id).post(f"/sessions/{sid}/consent",
        json={"training_consent": agree, "consent_version": "2026-11-v1"})


def calibration(sid, task=TASK, client_id="browser-1"):
    return browser(client_id).post(f"/sessions/{sid}/calibration",
        files={"video": ("calibration.webm", b"cal video")}, data={"gaze_task": json.dumps(task)})


def test_a_declined_calibration_keeps_nothing(gaze, tmp_path):
    """Without consent the step times aren't stored and shadow-mode output is removed; a withdrawal
    removes all of them for a consented one."""
    consent("s1", agree=False)
    (tmp_path / "s1" / "visual_shadow.json").write_text("{}")      # what visual writes in shadow mode
    assert calibration("s1").json()["keep_features"] is False
    assert sorted(x.name for x in (tmp_path / "s1").iterdir()) == ["consent.json", "owner.json"]
    consent("s2")
    assert calibration("s2").json()["keep_features"] is True
    assert (tmp_path / "s2" / "gaze_task.json").exists()
    (tmp_path / "s2" / "visual_shadow.json").write_text("{}")
    assert browser().post("/consent/withdraw", json={}).json()["withdrawn_sessions"] == 1
    assert sorted(x.name for x in (tmp_path / "s2").iterdir()) == ["consent.json", "owner.json"]


def test_consent_is_written_with_a_pseudonymous_hash(gaze, tmp_path, capsys):
    r = consent("s1")
    assert r.status_code == 200
    token = browser().cookies[identity.COOKIE]
    c = json.loads((tmp_path / "s1" / "consent.json").read_text())
    assert c["schema_version"] == 1 and c["session_id"] == "s1" and c["training_consent"] is True
    assert c["consent_version"] == "2026-11-v1" and c["withdrawn_at"] is None
    assert len(c["user_hash"]) == 64 and token not in json.dumps(c)
    assert token not in capsys.readouterr().out                 # the browser token is never logged
    # same browser -> same hash; another browser -> different
    consent("s2")
    assert json.loads((tmp_path / "s2" / "consent.json").read_text())["user_hash"] == c["user_hash"]
    consent("s3", client_id="browser-2")
    assert json.loads((tmp_path / "s3" / "consent.json").read_text())["user_hash"] != c["user_hash"]


def test_another_browser_cannot_take_over_a_consent_or_calibration(gaze, tmp_path):
    """Audit: anyone who knew a session id could rewrite its consent.json and defeat the withdrawal."""
    code = consent("s1").json()["withdraw_code"]
    assert consent("s1", client_id="intruder", agree=False).status_code == 409
    assert calibration("s1", client_id="intruder").status_code == 409
    assert json.loads((tmp_path / "s1" / "consent.json").read_text())["user_hash"] == code
    assert gaze == []
    r = browser().post("/consent/withdraw", json={})
    assert r.json()["withdrawn_sessions"] == 1


def test_consent_rejects_bad_input(gaze):
    assert page_client().post("/sessions/s1/consent", json={"training_consent": "yes"}).status_code == 422
    assert consent("bad id!").status_code == 422


def test_calibration_with_consent_keeps_features(gaze, tmp_path):
    consent("s1")
    r = calibration("s1")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["keep_features"] is True and body["completed"] is True
    assert not (tmp_path / "s1" / "calibration.webm").exists()     # measured, then deleted: "not the video itself"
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
    r = page_client().post("/sessions/s1/calibration",
        files={"video": ("calibration.webm", b"x")}, data={"gaze_task": "not json"})
    assert r.status_code == 422
    assert gaze == []


def test_calibration_survives_visual_outage(monkeypatch, gaze, tmp_path):
    """Visual measured nothing: the reply doesn't claim measurements were kept, and step times alone aren't."""
    async def broken(service, url, payload):
        raise main.ServiceError(service, "unreachable")
    monkeypatch.setattr(main, "post_json", broken)
    consent("s1")
    body = calibration("s1").json()
    assert body["status"] == "partial" and body["keep_features"] is False
    assert not (tmp_path / "s1" / "gaze_task.json").exists() and (tmp_path / "s1" / "consent.json").exists()


def test_withdraw_marks_every_session_of_that_user_and_deletes_features(gaze, tmp_path):
    consent("s1"); consent("s2"); consent("s3", client_id="browser-2")
    for s in ("s1", "s2", "s3"):
        (tmp_path / s / "calibration_evaluate.parquet").write_bytes(b"features")
    (tmp_path / "s1" / "calibration.webm").write_bytes(b"a clip left from before")
    r = browser().post("/consent/withdraw", json={})
    assert r.status_code == 200 and r.json()["withdrawn_sessions"] == 2
    for s in ("s1", "s2"):
        c = json.loads((tmp_path / s / "consent.json").read_text())
        assert c["withdrawn_at"] and c["training_consent"] is True
        assert not (tmp_path / s / "calibration_evaluate.parquet").exists()
    assert not (tmp_path / "s1" / "calibration.webm").exists()
    assert json.loads((tmp_path / "s3" / "consent.json").read_text())["withdrawn_at"] is None
    assert (tmp_path / "s3" / "calibration_evaluate.parquet").exists()
    # after withdrawal a new calibration for an old session keeps nothing
    assert calibration("s1").json()["keep_features"] is False
    # nothing left to withdraw: the page must not claim it deleted something again
    assert browser().post("/consent/withdraw", json={}).json()["withdrawn_sessions"] == 0


def test_withdraw_with_the_code_needs_no_browser(gaze, tmp_path):
    """MS3 Q&A fix: consent can be withdrawn without the page (cleared storage, other device)."""
    code = consent("s1").json()["withdraw_code"]
    consent("s2", client_id="browser-2")
    (tmp_path / "s1" / "calibration_evaluate.parquet").write_bytes(b"features")
    assert code == json.loads((tmp_path / "s1" / "consent.json").read_text())["user_hash"]
    r = TestClient(main.app).post("/consent/withdraw", json={"withdraw_code": code.upper()})   # no cookie
    assert r.status_code == 200 and r.json()["withdrawn_sessions"] == 1
    assert json.loads((tmp_path / "s1" / "consent.json").read_text())["withdrawn_at"]
    assert not (tmp_path / "s1" / "calibration_evaluate.parquet").exists()
    assert json.loads((tmp_path / "s2" / "consent.json").read_text())["withdrawn_at"] is None


def test_withdraw_rejects_a_malformed_code(gaze):
    for body in ({"withdraw_code": "abc"}, {"withdraw_code": 5}):
        assert page_client().post("/consent/withdraw", json=body).status_code == 422
    # an empty body means "this browser"
    assert page_client().post("/consent/withdraw", json={}).json()["withdrawn_sessions"] == 0


def test_consent_flow_in_cloud_mode(gaze, monkeypatch):
    fake = use_fake_bucket(monkeypatch)
    consent("s1")
    assert json.loads(fake.objects["sessions/s1/consent.json"])["training_consent"] is True
    assert json.loads(fake.objects["sessions/s1/owner.json"])["user_hash"] == \
        json.loads(fake.objects["sessions/s1/consent.json"])["user_hash"]
    body = calibration("s1").json()
    assert body["keep_features"] is True
    assert "sessions/s1/calibration.webm" not in fake.objects       # deleted once visual measured it
    assert gaze[0][1]["media_uri"] == "gs://my-bucket/sessions/s1/calibration.webm"
    fake.objects["sessions/s1/calibration_evaluate.parquet"] = b"features"
    r = browser().post("/consent/withdraw", json={})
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


# ---- audit fixes: direct uploads, ownership, health probe, rate limit, unreadable files ----

def test_direct_upload_is_off_without_a_bucket(calls):
    r = browser().post("/uploads", json={"filename": "a.webm", "content_type": "video/webm", "size": 10})
    assert r.status_code == 404                                  # the page falls back to multipart


def test_direct_upload_flow(calls, bucket, monkeypatch):
    """Big answers skip Cloud Run's 32 MiB body limit: signed PUT, then /analyze names the upload."""
    signed = []
    monkeypatch.setattr(main, "signed_put_url", lambda key, ct: signed.append((key, ct)) or f"https://signed/{key}")
    r = browser().post("/uploads", json={"filename": "answer.webm", "content_type": "video/webm", "size": 40 << 20})
    assert r.status_code == 200, r.text
    up = r.json()
    assert up["method"] == "PUT" and up["headers"] == {"Content-Type": "video/webm", "x-goog-content-length-range": main.UPLOAD_SIZE_RANGE} and up["url"].startswith("https://signed/")
    user = main.user_hash(browser().cookies[identity.COOKIE])
    assert signed == [(f"uploads/{user[:32]}/{up['upload_id']}", "video/webm")]

    moved = []
    def take(u, upload_id, session_id):
        moved.append((u, upload_id, session_id))
        bucket.objects[f"sessions/{session_id}/raw.webm"] = b"big video"
        return f"gs://my-bucket/sessions/{session_id}/raw.webm", "md5", 9
    monkeypatch.setattr(main, "take_staged_upload", take)
    body = browser().post("/analyze", data={"upload_id": up["upload_id"], "question_text": "Q?"}).json()
    assert moved == [(user, up["upload_id"], body["session_id"])]
    assert calls[0][1]["media_uri"] == f"gs://my-bucket/sessions/{body['session_id']}/raw.webm"
    assert f"sessions/{body['session_id']}/raw.webm" not in bucket.objects      # deleted after analysis
    assert body["history"]["saved"] is True


def test_a_refused_analysis_drops_its_direct_upload(calls, bucket, monkeypatch):
    """The page says videos are deleted: one /analyze refuses (here a session id another browser owns)
    must not leave the uploaded video waiting in the bucket for the lifecycle rule."""
    monkeypatch.setattr(main, "signed_put_url", lambda key, ct: "https://signed")
    assert upload(who="browser-2", session_id="taken").status_code == 200
    up = browser().post("/uploads", json={"filename": "a.webm", "size": 5}).json()
    user = main.user_hash(browser().cookies[identity.COOKIE])
    staged = f"uploads/{user[:32]}/{up['upload_id']}"
    bucket.objects[staged] = b"video"                              # the browser's PUT
    r = browser().post("/analyze", data={"upload_id": up["upload_id"], "session_id": "taken"})
    assert r.status_code == 409
    assert staged not in bucket.objects


def test_one_upload_ticket_is_spent_by_its_first_analyze_whatever_it_answers(calls, bucket, monkeypatch):
    """Audit: an /analyze refused after its upload was found (a round that isn't there, a compressed upload) left
    the ticket unspent; the signed URL can put the video back for 30 minutes, so one ticket bought any number of
    uncharged learner-memory loads (and writes, for a new attempt) through practice /analyze."""
    import practice
    from datetime import datetime, timezone

    class Staged:
        def __init__(self, name):
            self.name = name

        def reload(self):
            if self.name not in bucket.objects:
                raise main.NotFound(self.name)
            self.time_created, self.md5_hash = datetime.now(timezone.utc), "m"
            self.size, self.content_encoding = len(bucket.objects[self.name]), "gzip"

        def delete(self, **kw):
            bucket.objects.pop(self.name, None)
    monkeypatch.setattr(main, "_bucket", lambda: types.SimpleNamespace(blob=Staged))
    monkeypatch.setattr(main, "signed_put_url", lambda key, ct: "https://signed")
    bucket.staged_missing = True                                   # the real staged_upload
    reads = []
    monkeypatch.setattr(practice, "store", lambda gw: types.SimpleNamespace(read=lambda token: reads.append(1)))
    up = browser().post("/uploads", json={"filename": "a.webm", "size": 5}).json()
    staged = f"uploads/{main.user_hash(browser().cookies[identity.COOKIE])[:32]}/{up['upload_id']}"
    for form in ({"practice_id": "r" + "0" * 32, "question_id": "q1"}, {"question_text": "Q?"}):
        bucket.objects[staged] = b"video"                          # a PUT through the same signed URL
        first = browser().post("/analyze", data={"upload_id": up["upload_id"], **form})
        assert first.status_code in (404, 422, 409) and staged not in bucket.objects
        bucket.objects[staged] = b"video"                          # and again
        again = browser().post("/analyze", data={"upload_id": up["upload_id"], **form})
        assert again.status_code == 409 and again.json()["detail"] == main.ALREADY_ANALYZED
    assert len(reads) <= 1                                         # the round was looked up once, at most
    assert main._hits.get("memory-read:*")                         # and charged as a learner-memory read


def test_session_ids_cannot_name_the_learner_memory_folder(calls):
    """Locally SESSIONS_DIR/_learners holds every browser's practice memory."""
    assert upload(session_id="_learners").status_code == 422
    assert browser().post("/sessions/_learners/consent",
                          json={"training_consent": True, "consent_version": "v"}).status_code == 422


def test_multipart_digest_matches_the_md5_gcs_reports():
    """A practice retry that switches between direct and multipart upload is the same answer."""
    import base64
    import hashlib
    import io
    data = b"the same video" * 1000
    expected = "md5:" + base64.b64encode(hashlib.md5(data).digest()).decode()
    f = io.BytesIO(data)
    assert main._upload_digest(f) == expected and f.tell() == 0


def test_upload_requests_are_validated(calls, bucket, monkeypatch):
    monkeypatch.setattr(main, "signed_put_url", lambda key, ct: "https://signed")
    post = lambda body: browser().post("/uploads", json=body)
    assert post({"filename": "a.exe", "size": 5}).status_code == 422
    assert post({"filename": "a.webm", "size": 0}).status_code == 422
    assert post({"filename": "a.webm", "size": main.UPLOAD_MAX_BYTES + 1}).status_code == 413
    ok = post({"filename": "a.mkv", "content_type": "", "size": 5}).json()
    assert ok["headers"]["Content-Type"] == "application/octet-stream" and ok["upload_id"].endswith(".mkv")
    assert browser().post("/analyze", data={"upload_id": "../../etc.webm"}).status_code == 422
    assert browser().post("/analyze", data={}).status_code == 422


def test_take_staged_upload_moves_the_callers_own_upload(monkeypatch):
    class Blob:
        def __init__(self, store, name):
            self.store, self.name = store, name
            self.size, self.md5_hash = (len(store[name]), "abc==") if name in store else (None, None)
            self.generation, self.content_encoding, self.time_created = 7, None, None

        def reload(self):
            if self.name not in self.store:
                raise main.NotFound("missing")

        def delete(self, if_generation_match=None):
            if self.name not in self.store:
                raise main.NotFound("missing")
            self.store.pop(self.name)

    class Bucket:
        def __init__(self):
            self.store = {"uploads/u1/f.webm": b"video"}
            self.taken_meanwhile = self.first_try_lost = False

        def blob(self, name):
            return Blob(self.store, name)

        def get_blob(self, name):
            return Blob(self.store, name) if name in self.store else None

        def copy_blob(self, blob, bucket, new_name, if_generation_match=None, if_source_generation_match=None):
            if if_generation_match == 0 and new_name in self.store:
                raise main.PreconditionFailed("the target exists")
            if if_source_generation_match != self.generation:
                raise main.PreconditionFailed("replaced since it was checked")
            self.store[new_name] = self.store[blob.name]
            if self.taken_meanwhile:         # the same upload_id, sent twice: the other request won
                self.store.pop(blob.name)
            if self.first_try_lost:          # the copy landed but its reply was lost: the client retries
                self.first_try_lost = False  # (google-cloud-storage retries a copy only with if_generation_match)
                if if_generation_match is None:
                    raise ConnectionError("reply lost, not retried")
                self.copy_blob(blob, bucket, new_name, if_generation_match, if_source_generation_match)

    gcs = Bucket()
    gcs.generation = 7
    markers = set()
    monkeypatch.setattr(main, "SESSIONS_BUCKET", "b")
    monkeypatch.setattr(main, "_bucket", lambda: gcs)
    monkeypatch.setattr(main, "bucket_create", lambda name, data: name not in markers and not markers.add(name))
    monkeypatch.setattr(main, "staged_key", lambda user, upload_id: f"uploads/{user}/{upload_id}")
    uri, md5, size = main.take_staged_upload("u1", "f.webm", "s1")
    assert re.fullmatch(r"gs://b/sessions/s1/raw-[0-9a-f]{8}\.webm", uri) and (md5, size) == ("abc==", 5)
    assert gcs.store == {uri[len("gs://b/"):]: b"video"}
    # the object was replaced (new generation) between the size check and the copy: refused
    gcs.store["uploads/u1/g.webm"] = b"video"
    gcs.generation = 8
    with pytest.raises(main.HTTPException) as e:
        main.take_staged_upload("u1", "g.webm", "s3")
    assert e.value.status_code == 409
    with pytest.raises(main.HTTPException) as e:
        main.take_staged_upload("someone-else", "f.webm", "s2")
    assert e.value.status_code == 422
    # one upload_id, one analysis: finding it spends the ticket (staged_upload, before take_staged_upload), so
    # putting the video there again through the same signed URL buys nothing
    monkeypatch.setattr(main, "upload_taken", lambda user, upload_id: f"uploads/{user}/{upload_id}.taken" in markers)
    gcs.store = {"uploads/u1/f.webm": b"video again"}
    gcs.generation = 7
    assert main.staged_upload("u1", "f.webm").name == "uploads/u1/f.webm"
    for _ in range(2):
        with pytest.raises(main.HTTPException) as e:
            main.staged_upload("u1", "f.webm")
        assert e.value.status_code == 409 and gcs.store == {"uploads/u1/f.webm": b"video again"}   # no copy made
    # our own delete, retried after it went through, is not a conflict
    gcs.store = {"uploads/u1/h.webm": b"video"}
    gcs.taken_meanwhile = True
    uri, _, _ = main.take_staged_upload("u1", "h.webm", "s4")
    assert gcs.store == {uri[len("gs://b/"):]: b"video"}
    # a copy retried after its first try landed meets its own copy: that is ours, not a conflict
    gcs.store = {"uploads/u1/k.webm": b"video"}
    gcs.taken_meanwhile, gcs.first_try_lost = False, True
    uri, _, _ = main.take_staged_upload("u1", "k.webm", "s6")
    assert gcs.store == {uri[len("gs://b/"):]: b"video"}


def test_unreadable_video_is_422_not_an_outage(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "SESSIONS_DIR", tmp_path)

    async def reject(service, url, payload):
        raise main.ServiceError(service, "HTTP 422", 422, {"detail": {"error": "no audio stream"}})
    monkeypatch.setattr(main, "post_json", reject)
    r = upload()
    assert r.status_code == 422 and "couldn't read" in r.json()["detail"] and "no audio stream" in r.json()["detail"]


def test_session_ids_with_a_trailing_newline_are_rejected(gaze):
    assert consent("abc%0A").status_code == 422                  # the path decodes to "abc\n"
    assert browser().get("/sessions/abc%0A").status_code == 422


def test_root_is_the_api_not_a_stale_page():
    body = page_client().get("/").json()
    assert body["service"] == "api-service" and "frontend" in body["page"]


def test_me_is_a_short_stable_pseudonym():
    a, b = browser("a"), browser("b")
    assert a.get("/me").json() == a.get("/me").json() != b.get("/me").json()
    assert len(a.get("/me").json()["id"]) == 8


def test_rate_limit_per_browser(calls, monkeypatch):
    monkeypatch.setattr(main, "RATE_PER_BROWSER", 2)
    browser().get("/me")                                          # the page gets its cookie first
    assert upload().status_code == 200 and upload().status_code == 200
    r = upload()
    assert r.status_code == 429
    browser("browser-2").get("/me")
    assert upload(who="browser-2").status_code == 200            # another browser isn't blocked


def test_the_instance_budget_running_out_is_not_blamed_on_this_browser(calls, monkeypatch):
    """Audit: once other clients used up the instance's budget, a user's first request was told "Too many requests
    from this browser"."""
    monkeypatch.setattr(main, "RATE_PER_BROWSER", 2)
    monkeypatch.setattr(main, "RATE_PER_INSTANCE", 3)
    browser().get("/me")
    assert upload().status_code == 200 and upload().status_code == 200
    mine = upload()                                              # this browser's own budget is spent
    assert mine.status_code == 429 and "this browser" in mine.json()["detail"]
    browser("browser-2").get("/me")
    assert upload(who="browser-2").status_code == 200            # the instance's third
    browser("browser-3").get("/me")
    theirs = upload(who="browser-3")                             # a first request, but the instance is full
    assert theirs.status_code == 429 and "this browser" not in theirs.json()["detail"]
    assert "server" in theirs.json()["detail"]


def test_requests_without_a_cookie_share_one_budget(calls, monkeypatch):
    """A script that never keeps the cookie is a "new browser" every time; it must not get a fresh
    budget per request (and so use up the instance's budget alone)."""
    monkeypatch.setattr(main, "RATE_PER_BROWSER", 2)
    cookieless = [TestClient(main.app) for _ in range(3)]
    codes = [c.post("/analyze", files={"video": ("clip.webm", b"fake video")}).status_code for c in cookieless]
    assert codes == [200, 200, 429]
    browser().get("/me")
    assert upload().status_code == 200                           # a real browser has its own budget


def test_withdrawal_has_its_own_budget(gaze, monkeypatch):
    """Answering many questions never blocks withdrawing consent, and withdrawals are limited per code."""
    monkeypatch.setattr(main, "RATE_PER_BROWSER", 1)
    browser().get("/me")
    for _ in range(10):
        assert browser().post("/consent/withdraw", json={}).status_code == 200
    assert browser().post("/consent/withdraw", json={}).status_code == 429
    assert browser("browser-2").post("/consent/withdraw", json={}).status_code == 200


def test_a_withdrawn_session_leaves_the_index_so_withdrawing_again_costs_nothing(gaze, monkeypatch, tmp_path):
    """Audit: withdrawn sessions stayed indexed for good, so every later withdrawal read each consent.json and
    listed each folder again: a code with hundreds of declined sessions could hold request slots for minutes."""
    user = main.user_hash(browser().cookies[identity.COOKIE])
    for sid in ("s1", "s2", "s3"):
        consent(sid, agree=sid != "s3")
    assert browser().post("/consent/withdraw", json={}).json()["withdrawn_sessions"] == 2
    assert main.indexed_consents(user) == []
    assert all(json.loads((tmp_path / sid / "consent.json").read_text())["withdrawn_at"] for sid in ("s1", "s2", "s3"))
    work, listing = [], main.store_files
    monkeypatch.setattr(main, "store_files", lambda sid: work.append(sid) or [])
    assert browser().post("/consent/withdraw", json={}).json()["withdrawn_sessions"] == 0 and work == []
    monkeypatch.setattr(main, "store_files", listing)
    consent("s1")                                     # a new "yes" on a withdrawn session is found again
    assert main.indexed_consents(user) == ["s1"]
    assert browser().post("/consent/withdraw", json={}).json()["withdrawn_sessions"] == 1


def test_a_session_still_being_measured_stays_indexed_so_late_features_are_withdrawn_too(gaze, tmp_path):
    """Audit: a calibration whose api-service process died leaves its lock while visual may still write the
    features; a withdrawal meanwhile dropped the index entry, so withdrawing again never reached them."""
    consent("s1")
    user = main.user_hash(browser().cookies[identity.COOKIE])
    (tmp_path / "s1" / "calibrating.json").write_text("{}")           # a run still measuring (or one that crashed)
    assert browser().post("/consent/withdraw", json={}).json()["withdrawn_sessions"] == 1
    assert main.indexed_consents(user) == ["s1"]
    (tmp_path / "s1" / "calibration_evaluate.parquet").write_bytes(b"features")   # visual writes late
    (tmp_path / "s1" / "calibrating.json").unlink()
    assert browser().post("/consent/withdraw", json={}).json()["withdrawn_sessions"] == 1
    assert not (tmp_path / "s1" / "calibration_evaluate.parquet").exists() and main.indexed_consents(user) == []


def test_a_consent_given_again_while_its_entry_is_dropped_stays_indexed(gaze, monkeypatch, tmp_path):
    """The entry goes only while consent.json still holds the withdrawal: a new consent written meanwhile (its own
    index write may have come before the drop) keeps it, or its withdrawal would never find it."""
    consent("s1")
    user = main.user_hash(browser().cookies[identity.COOKIE])
    real = main.unindex_consent

    def consent_again_first(h, sid):
        record = json.loads((tmp_path / sid / "consent.json").read_text())
        (tmp_path / sid / "consent.json").write_text(json.dumps({**record, "withdrawn_at": None}))
        real(h, sid)
    monkeypatch.setattr(main, "unindex_consent", consent_again_first)
    main.withdraw_consents(user)
    assert main.indexed_consents(user) == ["s1"]


def test_withdrawals_running_at_once_are_capped_per_instance(gaze, monkeypatch):
    """A withdrawal can take a while (one read and one listing per session): a few at once mustn't hold every request
    slot. Refused before its per-code budget is charged, so trying again later works."""
    monkeypatch.setattr(main, "_withdrawing", main.WITHDRAWALS_AT_ONCE)
    r = browser().post("/consent/withdraw", json={})
    assert r.status_code == 429 and r.headers["Retry-After"] and not [k for k in main._hits if k.startswith("withdraw:")]
    monkeypatch.setattr(main, "_withdrawing", 0)
    assert browser().post("/consent/withdraw", json={}).status_code == 200 and main._withdrawing == 0

    def broken(h):
        raise OSError("storage down")
    monkeypatch.setattr(main, "withdraw_consents", broken)
    with pytest.raises(OSError):
        browser().post("/consent/withdraw", json={})
    assert main._withdrawing == 0                                  # a failed one gives its place back


def test_health_probe_is_cached_and_skipped_while_analyzing(monkeypatch):
    probes = []

    async def status(url):
        probes.append(url)
        return "ok"
    monkeypatch.setattr(main, "service_status", status)
    client = page_client()
    assert client.get("/health").json()["services"] == {"audio": "ok", "visual": "ok", "rag": "ok"}
    client.get("/health")
    assert len(probes) == 3                                       # one probe of each service, then cached
    main._health["at"] = -1e9                                     # expired...
    main._busy["n"] = 1                                           # ...but an analysis is running
    client.get("/health")
    assert len(probes) == 3
    main._busy["n"] = 0
    client.get("/health")
    assert len(probes) == 6


def test_a_down_service_is_rechecked_sooner_than_a_healthy_one(monkeypatch):
    """After a restart the pill shouldn't say "audio down" for two minutes: only "ok" is kept 120 s."""
    probes = []

    async def status(url):
        probes.append(url)
        return "down" if len(probes) == 1 else "ok"
    monkeypatch.setattr(main, "service_status", status)
    client = page_client()
    assert client.get("/health").json()["services"]["audio"] == "down"
    main._health["at"] -= main.HEALTH_RETRY_S + 1                 # 16 s later: re-checked, not cached for 120 s
    assert client.get("/health").json()["services"]["audio"] == "ok" and len(probes) == 6
    main._health["at"] -= main.HEALTH_RETRY_S + 1                 # all ok now: kept, no new probe
    assert client.get("/health").json()["services"]["audio"] == "ok" and len(probes) == 6


@pytest.mark.anyio
async def test_a_slow_cold_start_is_starting_not_down(monkeypatch):
    real_client = httpx.AsyncClient

    def slow(request):
        raise httpx.ReadTimeout("cold start")
    monkeypatch.setattr(main.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(slow), **kw))
    assert await main.service_status("http://audio.test") == "starting"


def test_cloud_run_refuses_to_start_with_the_public_dev_salt(tmp_path):
    import os
    import subprocess
    import sys
    env = {k: v for k, v in os.environ.items() if k != "GAZE_USER_HASH_SALT"} | {"K_SERVICE": "api-service"}
    r = subprocess.run([sys.executable, "-c", "import main"], cwd=os.path.dirname(main.__file__), env=env,
                       capture_output=True, text=True)
    assert r.returncode != 0 and "GAZE_USER_HASH_SALT" in r.stderr


def test_request_log_severity_follows_the_status(capsys):
    """Cloud Logging alerts on ERROR: a refused request (4xx) is logged as WARNING, not ERROR."""
    client = page_client()
    client.get("/sessions/does-not-exist")
    client.get("/me")
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if '"stage": "request"' in line]
    by_endpoint = {line["endpoint"]: line["severity"] for line in lines}
    assert by_endpoint["/sessions/does-not-exist"] == "WARNING"
    assert by_endpoint["/me"] == "INFO"


def test_a_direct_upload_is_charged_once(calls, bucket, monkeypatch):
    """POST /uploads spends the budget: /analyze for that upload can't refuse it after the video was sent."""
    monkeypatch.setattr(main, "RATE_PER_BROWSER", 1)
    monkeypatch.setattr(main, "signed_put_url", lambda key, ct: "https://signed/" + key)
    monkeypatch.setattr(main, "take_staged_upload", lambda u, i, s: (f"gs://my-bucket/sessions/{s}/raw.webm", "md5", 10))
    up = browser().post("/uploads", json={"filename": "a.webm", "content_type": "video/webm", "size": 10}).json()
    assert browser().post("/analyze", data={"upload_id": up["upload_id"]}).status_code == 200
    assert upload().status_code == 429                           # a video sent to /analyze itself is charged


def test_refused_requests_add_no_rate_limit_entries(calls, monkeypatch):
    monkeypatch.setattr(main, "RATE_PER_INSTANCE", 1)
    assert upload().status_code == 200
    keys = set(main._hits)
    for i in range(5):                                           # new browsers, all over the instance's budget
        assert upload(who=f"b{i}").status_code == 429
    assert set(main._hits) == keys


def test_videos_the_services_find_too_long_are_refused(calls, monkeypatch, tmp_path):
    """The page can't always read a video's length; audio and visual measure it and refuse."""
    async def too_long(service, url, payload):
        raise main.ServiceError(service, "HTTP 422", 422, {"detail": {"error": "video_too_long", "limit_s": 600}})
    monkeypatch.setattr(main, "post_json", too_long)
    r = upload()
    assert r.status_code == 422 and r.json()["detail"] == main.TOO_LONG_TEXT
    assert list(tmp_path.iterdir()) == []                        # nothing left behind


def test_consent_and_calibration_need_cookies(gaze, tmp_path):
    r = TestClient(main.app).post("/sessions/s1/consent", json={"training_consent": True, "consent_version": "v1"})
    assert r.status_code == 403 and "Cookies are off" in r.json()["detail"]
    r = TestClient(main.app).post("/sessions/s1/calibration", files={"video": ("calibration.webm", b"cal video")},
                                  data={"gaze_task": json.dumps(TASK)})
    assert r.status_code == 403
    assert not (tmp_path / "s1").exists() and gaze == []


def test_practice_ids_cannot_be_claimed_through_consent(gaze):
    practice_id = "p" + "a" * 24 + "_x"
    assert consent(practice_id).status_code == 422
    assert calibration(practice_id).status_code == 422


def test_a_refused_calibration_claims_no_session_id(gaze, monkeypatch, tmp_path):
    monkeypatch.setattr(main, "RATE_PER_BROWSER", 1)
    assert calibration("s1").status_code == 200
    assert calibration("s2").status_code == 429
    assert not (tmp_path / "s2").exists()                        # another browser can still use "s2"


def test_a_withdrawal_during_calibration_keeps_nothing(gaze, monkeypatch, tmp_path):
    consent("s1")
    user = main.user_hash(browser().cookies[identity.COOKIE])

    async def withdrawn_while_measuring(service, url, payload):
        main.withdraw_consents(user)                             # the user withdraws (other tab, or by code)
        (tmp_path / "s1" / "calibration_evaluate.parquet").write_bytes(b"features")   # then visual writes
        return VISUAL
    monkeypatch.setattr(main, "post_json", withdrawn_while_measuring)
    assert calibration("s1").json()["keep_features"] is False
    assert sorted(p.name for p in (tmp_path / "s1").iterdir()) == ["consent.json", "owner.json"]


def test_a_withdrawal_reads_only_its_own_consents(gaze, monkeypatch, tmp_path):
    consent("s1")
    consent("s2", client_id="browser-2")
    user = main.user_hash(browser().cookies[identity.COOKIE])
    (tmp_path / "old").mkdir()                                   # written before the index existed
    (tmp_path / "old" / "consent.json").write_text(json.dumps(
        {"session_id": "old", "user_hash": user, "training_consent": True, "withdrawn_at": None}))
    assert browser().post("/consent/withdraw", json={}).json()["withdrawn_sessions"] == 2   # s1 and old
    assert json.loads((tmp_path / "old" / "consent.json").read_text())["withdrawn_at"]
    consent("s3")
    read, real = [], main.store_read_json
    monkeypatch.setattr(main, "store_read_json", lambda sid, name: read.append(sid) or real(sid, name))
    browser().post("/consent/withdraw", json={})
    assert sorted(set(read)) == ["s3"]               # not browser-2's, not every folder, not those withdrawn before


def test_withdraw_in_cloud_mode_uses_the_index(gaze, monkeypatch):
    fake = use_fake_bucket(monkeypatch)
    consent("s1")
    user = main.user_hash(browser().cookies[identity.COOKIE])
    assert f"consents/{user}/s1" in fake.objects
    fake.objects["sessions/s1/calibration_evaluate.parquet"] = b"features"
    assert browser().post("/consent/withdraw", json={}).json()["withdrawn_sessions"] == 1
    assert "sessions/s1/calibration_evaluate.parquet" not in fake.objects
    assert f"consents/{user}/s1" not in fake.objects and "consents/.built" in fake.objects   # withdrawn: off the index


def test_answer_fields_are_bounded(calls):
    """Each answer's row stores them: one request must not write megabytes into the database."""
    assert upload(question_text="x" * (main.MAX_QUESTION_CHARS + 1)).status_code == 422
    assert upload(question_id="q" * 129).status_code == 422
    assert upload(parent_session_id="../not an id").status_code == 422
    assert upload(question_text="x" * main.MAX_QUESTION_CHARS).status_code == 200
    r = browser().post("/sessions/s1/consent", json={"training_consent": True, "consent_version": "v" * 65})
    assert r.status_code == 422


def test_an_upload_that_cant_be_taken_leaves_no_folder(calls, bucket, monkeypatch):
    def expired(user, upload_id, session_id):
        raise main.HTTPException(422, "That upload wasn't found (it may have expired). Upload the video again.")
    monkeypatch.setattr(main, "take_staged_upload", expired)
    r = browser().post("/analyze", data={"upload_id": "0" * 32 + ".webm"})
    assert r.status_code == 422 and not [k for k in bucket.objects if k.startswith("sessions/")]


def test_only_the_page_gets_a_new_cookie():
    """A link or form from another site carries no SameSite=Strict cookie: a new one would replace the
    browser's own and cut it off from its history. Only the page's GET /me (a custom header) gets one."""
    page = {"X-GRC-Page": "1"}
    assert "set-cookie" in TestClient(main.app).get("/me", headers=page).headers
    assert "set-cookie" not in TestClient(main.app).get("/me").headers                 # a link to /api/me
    assert "set-cookie" not in TestClient(main.app).get("/sessions", headers=page).headers
    assert "set-cookie" not in TestClient(main.app).post("/consent/withdraw", json={}).headers   # a form
    client = page_client()                                        # a browser that has its cookie: refreshed
    assert "set-cookie" in client.get("/sessions").headers


def test_health_never_probes_while_busy(monkeypatch):
    probes = []

    async def status(url):
        probes.append(url)
        return "ok"
    monkeypatch.setattr(main, "service_status", status)
    main._busy["n"] = 1                                           # an analysis is running, nothing cached yet
    assert page_client().get("/health").json()["services"] == {"audio": "busy", "visual": "busy", "rag": "busy"}
    assert probes == []


def test_a_calibration_whose_task_cant_be_saved_still_deletes_the_clip(gaze, monkeypatch, tmp_path):
    consent("s1")
    real = main.store_write

    def failing(session_id, name, data):
        if name == "gaze_task.json":
            raise OSError("disk full")
        return real(session_id, name, data)
    monkeypatch.setattr(main, "store_write", failing)
    with pytest.raises(OSError):
        calibration("s1")
    assert not (tmp_path / "s1" / "calibration.webm").exists()


def test_json_bodies_are_bounded(calls):
    """Only /analyze and calibration take big bodies; JSON is parsed in memory."""
    big = {"filename": "a.webm", "content_type": "video/webm", "size": 1, "pad": "x" * (main.MAX_JSON_BODY + 1)}
    assert browser().post("/uploads", json=big).status_code == 413
    chunks = (b"x" * 65536 for _ in range(main.MAX_JSON_BODY // 65536 + 2))   # no Content-Length
    assert browser().post("/consent/withdraw", content=chunks).status_code == 413
    assert browser().post("/consent/withdraw", json={}).status_code == 200


def test_a_chunked_body_too_large_for_a_model_route_is_413_and_logged_as_one(calls, capsys):
    """FastAPI turns an error raised while it reads a model's body into a 400: the limit reads the body itself,
    inside the request log, so the refusal arrives and is logged as a 413 (a WARNING, not a server error)."""
    chunks = (b"x" * 65536 for _ in range(main.MAX_JSON_BODY // 65536 + 2))   # no Content-Length
    client = browser()
    capsys.readouterr()
    r = client.put("/learner/memory", content=chunks, headers={"Content-Type": "application/json"})
    assert r.status_code == 413 and r.headers.get("X-Request-ID")
    logged = [json.loads(line) for line in capsys.readouterr().out.splitlines() if '"stage": "request"' in line]
    assert [(e["http_status"], e["severity"]) for e in logged] == [(413, "WARNING")]


def test_video_route_bodies_are_bounded_where_big_videos_go_by_signed_url(calls, monkeypatch, capsys):
    """Audit: /analyze and calibration were never limited, and FastAPI parses every form field (up to 1 MiB each,
    1000 of them) into memory before the route runs: a few cookieless 450 MiB bodies of text fields ran a 1 GiB
    pod out of memory. With a bucket the page sends anything over 30 MiB by signed URL, so these routes take
    33 MiB at most; without one (local compose) the 500 MiB upload limit stays."""
    assert main.video_body_max() == main.UPLOAD_MAX_BYTES + main.MULTIPART_SLACK
    monkeypatch.setattr(main, "SESSIONS_BUCKET", "a-bucket")
    assert main.video_body_max() == 33 * 1024 * 1024
    monkeypatch.setattr(main, "video_body_max", lambda: 256 * 1024)
    client = browser()
    junk = {f"f{i}": "x" * 60000 for i in range(8)}                        # ~480 KB of text fields, Content-Length set
    assert client.post("/analyze", files={"video": ("clip.webm", b"v")}, data=junk).status_code == 413
    chunks = (b"x" * 65536 for _ in range(8))                               # no Content-Length: counted as it comes
    capsys.readouterr()
    r = client.post("/sessions/s1/calibration", content=chunks,
                    headers={"Content-Type": "multipart/form-data; boundary=zzz"})
    assert r.status_code == 413
    logged = [json.loads(line) for line in capsys.readouterr().out.splitlines() if '"stage": "request"' in line]
    assert [(e["http_status"], e["severity"]) for e in logged] == [(413, "WARNING")]
    monkeypatch.setattr(main, "SESSIONS_BUCKET", "")
    assert upload().status_code == 200                                     # an ordinary answer still goes through


def test_owner_json_goes_last_so_a_partial_delete_keeps_the_folder_ours(calls, monkeypatch, tmp_path):
    folder = tmp_path / "mine"
    folder.mkdir()
    (folder / "owner.json").write_text('{"user_hash": "u"}')
    (folder / "result.json").write_text("{}")
    real = main.store_delete

    def flaky(session_id, name):
        if name == "result.json":
            raise OSError("503")
        real(session_id, name)
    monkeypatch.setattr(main, "store_delete", flaky)
    with pytest.raises(OSError):
        main.delete_session_files("mine")
    assert main.session_owner("mine") == "u"


def test_a_marker_write_whose_response_was_lost_is_still_ours(monkeypatch):
    stored = {}

    class Blob:
        def __init__(self, name):
            self.name = name

        def upload_from_string(self, data, if_generation_match=None):
            stored[self.name] = data                     # it went through, the response didn't
            raise main.PreconditionFailed("the client's retry finds its own object")

    class Bucket:
        def blob(self, name):
            return Blob(name)
    monkeypatch.setattr(main, "_bucket", lambda: Bucket())
    monkeypatch.setattr(main, "bucket_read", lambda name: stored.get(name))
    assert main.bucket_create("m", b"ours") is True
    stored["n"] = b"theirs"
    monkeypatch.setattr(Blob, "upload_from_string", lambda self, data, if_generation_match=None:
                        (_ for _ in ()).throw(main.PreconditionFailed("exists")))
    assert main.bucket_create("n", b"ours") is False


def test_a_withdrawal_during_consent_keeps_the_index_entry(gaze, monkeypatch, tmp_path):
    user = main.user_hash(browser().cookies[identity.COOKIE])
    real = main.store_write

    def withdraw_first(session_id, name, data):
        if name == "consent.json":
            main.withdraw_consents(user)                 # runs between the index entry and consent.json
        return real(session_id, name, data)
    monkeypatch.setattr(main, "store_write", withdraw_first)
    assert consent("s1").status_code == 200
    assert main.indexed_consents(user) == ["s1"]


def test_a_cookieless_request_gets_no_upload_url(calls, bucket, monkeypatch):
    """Without the cookie, /analyze would run as another identity and never find the upload: 403 before
    anything is signed (the page then sends small files to /analyze itself)."""
    signed = []
    monkeypatch.setattr(main, "signed_put_url", lambda key, ct: signed.append(key) or "https://signed/x")
    r = TestClient(main.app).post("/uploads", json={"filename": "a.webm", "content_type": "video/webm", "size": 40 << 20})
    assert r.status_code == 403 and r.json()["detail"].startswith("Cookies are off") and signed == []


def test_a_gaze_task_target_that_isnt_a_string_is_422_not_500(gaze):
    consent("s1")
    task = {**TASK, "steps": [{**TASK["steps"][0], "target": ["camera"]}]}
    r = calibration("s1", task=task)
    assert r.status_code == 422 and "target must be one of" in r.text


def test_health_answers_at_once_while_a_cold_service_is_still_probed(monkeypatch):
    """The page gives up on /health after 10 s; a cold service can take 40 s to answer the probe."""
    monkeypatch.setattr(main, "HEALTH_WAIT_S", 0.05)

    async def slow(url):
        await asyncio.sleep(1)
        return "ok"
    monkeypatch.setattr(main, "service_status", slow)
    assert page_client().get("/health").json()["services"] == {"audio": "starting", "visual": "starting", "rag": "starting"}


def test_while_analyzing_an_old_problem_reads_busy_not_down():
    """This instance's own calls are going through: a stale non-ok probe result shouldn't scare users off."""
    main._health.update(at=-1e9, states=("ok", "HTTP 429", "starting"))
    main._busy["n"] = 1
    assert page_client().get("/health").json()["services"] == {"audio": "ok", "visual": "busy", "rag": "busy"}


def test_deleting_or_reading_an_object_that_is_already_gone_is_fine(monkeypatch):
    """Two deletes of one history, or a delete whose first response was lost and retried, meet a 404."""
    from google.api_core.exceptions import NotFound

    class Gone:
        def delete(self):
            raise NotFound("gone")

        def download_as_bytes(self):
            raise NotFound("gone")

    class Bucket:
        def blob(self, name):
            return Gone()
    monkeypatch.setattr(main, "_bucket", lambda: Bucket())
    main.bucket_delete("sessions/x/result.json")
    assert main.bucket_read("sessions/x/result.json") is None


@pytest.mark.anyio
async def test_a_client_that_leaves_mid_body_gets_a_4xx_not_a_500():
    messages = [{"type": "http.request", "body": b'{"resume_text": ', "more_body": True}, {"type": "http.disconnect"}]
    sent = []

    async def receive():
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    async def route(scope, receive, send):
        raise AssertionError("the route must not run without its body")
    await main.LimitBodies(route)({"type": "http", "path": "/learner/memory", "method": "PUT", "headers": []}, receive, send)
    assert sent[0]["type"] == "http.response.start" and sent[0]["status"] == 400


def test_odd_numbers_in_a_gaze_task_are_refused_not_a_500(gaze):
    consent("odd1")
    for start, end in ((0, int("1" + "0" * 400)), (0, float("inf")), (-5, 3)):
        task = {"schema_version": 1, "steps": [{"target": "camera", "start_s": start, "end_s": end}]}
        r = browser().post("/sessions/odd1/calibration", files={"video": ("c.webm", b"v")},
                           data={"gaze_task": json.dumps(task)})
        assert r.status_code == 422, (start, end, r.text)


def test_an_odd_earlier_page_id_is_refused_not_a_500(gaze):
    r = TestClient(main.app).post("/consent/withdraw", content=b'{"client_id": "\\ud800"}',
                                  headers={"content-type": "application/json"})
    assert r.status_code == 422


def test_json_nested_too_deep_is_a_bad_request_not_a_500(calls):
    deep = "[" * 100000 + "]" * 100000
    headers = {"content-type": "application/json"}
    assert browser().post("/questions", content=deep, headers=headers).status_code == 400
    assert browser().post("/sessions/deep1/consent", content=deep, headers=headers).status_code == 400
    assert browser().post("/uploads", content=deep, headers=headers).status_code in (400, 404)
    assert browser().post("/consent/withdraw", content=deep, headers=headers).status_code == 400
    r = browser().post("/sessions/deep2/calibration", files={"video": ("c.webm", b"v")}, data={"gaze_task": deep})
    assert r.status_code == 422


def test_consent_from_the_earlier_page_can_still_be_withdrawn(gaze, tmp_path):
    """The page once served at "/" filed consents under its localStorage id and showed no withdraw code."""
    folder = tmp_path / "legacy1"
    folder.mkdir()
    (folder / "consent.json").write_text(json.dumps({
        "schema_version": 1, "session_id": "legacy1", "user_hash": main.user_hash("old-page-uuid"),
        "training_consent": True, "consent_version": "2026-11-v1", "consented_at": "2026-11-15T02:01:00Z",
        "withdrawn_at": None}))
    (folder / "calibration_evaluate.parquet").write_bytes(b"features")
    assert browser().post("/consent/withdraw", json={}).json()["withdrawn_sessions"] == 0   # not this cookie's
    r = TestClient(main.app).post("/consent/withdraw", json={"client_id": "old-page-uuid"})
    assert r.status_code == 200 and r.json()["withdrawn_sessions"] == 1
    assert not (folder / "calibration_evaluate.parquet").exists()
    assert json.loads((folder / "consent.json").read_text())["withdrawn_at"]
    assert TestClient(main.app).post("/consent/withdraw", json={"client_id": ""}).status_code == 422
    page = TestClient(main.app).get("/", headers={"accept": "text/html,*/*"})
    assert page.headers["content-type"].startswith("text/html") and "grc_client_id" in page.text
    assert "connect-src 'self'" in page.headers["content-security-policy"]


def test_a_made_up_upload_id_claims_nothing(calls, bucket, monkeypatch):
    """/analyze doesn't charge a direct upload (POST /uploads did): an upload_id that isn't this browser's
    live upload must be refused before any write, or it could claim typed Session IDs for free."""
    class Missing:
        def reload(self):
            raise main.NotFound("no such upload")
    monkeypatch.setattr(main, "_bucket", lambda: types.SimpleNamespace(blob=lambda name: Missing()))
    bucket.staged_missing = True
    for i in range(5):
        r = browser().post("/analyze", data={"upload_id": f"{i:032x}.webm", "session_id": f"interview{i}"})
        assert r.status_code == 422
    assert not [k for k in bucket.objects if k.startswith("sessions/")]
    assert upload(who="browser-2", session_id="interview3").status_code == 200


def test_a_typed_id_whose_upload_cant_be_taken_stays_free(calls, bucket, monkeypatch):
    def expired(user, upload_id, session_id):
        raise main.HTTPException(422, "That upload wasn't found (it may have expired). Upload the video again.")
    monkeypatch.setattr(main, "take_staged_upload", expired)
    r = browser().post("/analyze", data={"upload_id": "0" * 32 + ".webm", "session_id": "mine1"})
    assert r.status_code == 422 and "sessions/mine1/owner.json" not in bucket.objects
    assert upload(who="browser-2", session_id="mine1").status_code == 200


def test_a_question_the_bank_no_longer_has_is_graded_by_its_text(calls, monkeypatch):
    """The bank was rebuilt after the page got the id: grade against the question the user saw."""
    asked = []
    plain = main.post_json

    async def rag_without_that_id(service, url, payload):
        if service == "rag":
            asked.append(dict(payload))
            if "question_id" in payload:
                raise main.ServiceError("rag", "HTTP 404", 404, {"error": "Unknown question_id"})
        return await plain(service, url, payload)
    monkeypatch.setattr(main, "post_json", rag_without_that_id)
    r = upload(question_id="gone-123", question_text="Tell me about a conflict.").json()
    assert r["grading"] == {"status": "done", "reason": None} and r["status"] == "complete"
    assert [("question_id" in a, a.get("question")) for a in asked] == [(True, None),
                                                                      (False, "Tell me about a conflict.")]


def test_a_staged_copy_that_fails_late_leaves_no_video_behind(monkeypatch):
    """The copy can land on the server while the client sees an error: that copy is removed. A staged
    object that can't be deleted after a good copy doesn't fail the answer (analyze() drops it again)."""
    class Blob:
        def __init__(self, store, name):
            self.store, self.name, self.size, self.md5_hash, self.generation = store, name, 5, "abc==", 7
            self.content_encoding = self.time_created = None

        def reload(self):
            pass

        def delete(self, if_generation_match=None):
            if self.name.startswith("uploads/") and gcs.staged_delete_fails:
                raise main.GoogleCloudErrorForTest("503 backend error")
            self.store.pop(self.name, None)

    class Bucket:
        store, copy_fails, staged_delete_fails = {}, False, False

        def blob(self, name):
            return Blob(self.store, name)

        def copy_blob(self, blob, bucket, new_name, **preconditions):
            self.store[new_name] = self.store[blob.name]
            if self.copy_fails:
                raise main.GoogleCloudErrorForTest("reply lost after the copy")

    monkeypatch.setattr(main, "GoogleCloudErrorForTest", type("E", (Exception,), {}), raising=False)
    gcs = Bucket()
    monkeypatch.setattr(main, "SESSIONS_BUCKET", "b")
    monkeypatch.setattr(main, "_bucket", lambda: gcs)
    monkeypatch.setattr(main, "bucket_create", lambda name, data: True)
    monkeypatch.setattr(main, "staged_key", lambda user, upload_id: f"uploads/{user}/{upload_id}")
    gcs.store = {"uploads/u1/f.webm": b"video"}
    gcs.copy_fails = True
    with pytest.raises(main.GoogleCloudErrorForTest):
        main.take_staged_upload("u1", "f.webm", "s1")
    assert not [k for k in gcs.store if k.startswith("sessions/")]
    gcs.copy_fails, gcs.staged_delete_fails = False, True
    uri, _, _ = main.take_staged_upload("u1", "f.webm", "s2")
    assert uri[len("gs://b/"):] in gcs.store


def test_a_typed_id_claimed_by_a_failed_answer_is_left_empty(calls, bucket, monkeypatch):
    def failed(user, upload_id, session_id):                # (take_staged_upload removes a copy that landed)
        raise RuntimeError("storage error during the copy")
    monkeypatch.setattr(main, "take_staged_upload", failed)
    with pytest.raises(RuntimeError):                       # a 500 (the test client re-raises it)
        browser().post("/analyze", data={"upload_id": "0" * 32 + ".webm", "session_id": "mine2"})
    assert not [k for k in bucket.objects if k.startswith("sessions/mine2/")]
    assert upload(session_id="mine2").status_code == 200          # the same browser can use it again


def test_a_failed_claim_leaves_another_answer_in_that_folder_alone(calls, bucket, monkeypatch):
    """Two answers of one browser under a new typed id at once: the one that fails gives back the claim
    only if nothing else is in the folder, never the other answer's video."""
    def failed(user, upload_id, session_id):
        bucket.objects[f"sessions/{session_id}/raw-other000.webm"] = b"the other answer's video"
        raise RuntimeError("storage error during the copy")
    monkeypatch.setattr(main, "take_staged_upload", failed)
    with pytest.raises(RuntimeError):
        browser().post("/analyze", data={"upload_id": "0" * 32 + ".webm", "session_id": "mine3"})
    assert {"sessions/mine3/owner.json", "sessions/mine3/raw-other000.webm"} <= set(bucket.objects)


def test_two_claims_of_one_typed_id_have_one_claimer_on_gcs(monkeypatch, tmp_path):
    """GCS: a create that meets the same bytes reads as one's own write (bucket_create). A nonce in the claim
    makes exactly one of two concurrent claims from one browser the claimer."""
    stored = {}

    def gcs_create(name, data):
        if name in stored:
            return stored[name] == data
        stored[name] = data
        return True
    monkeypatch.setattr(main, "SESSIONS_BUCKET", "b")
    monkeypatch.setattr(main, "bucket_create", gcs_create)
    reads = iter([None, None])                                          # both read "no owner" first
    monkeypatch.setattr(main, "session_owner", lambda sid: next(reads, "u"))
    assert (main.claim_session("t1", "u"), main.claim_session("t1", "u")) == (True, False)


def test_a_mock_demo_on_cloud_run_still_takes_big_videos_directly(calls, bucket, monkeypatch):
    """Cloud Run refuses bodies over 32 MiB in demo mode too: the direct upload must stay on."""
    monkeypatch.setattr(main, "MOCK", True)
    monkeypatch.setattr(main, "signed_put_url", lambda key, ct: "https://signed/" + key)
    up = browser().post("/uploads", json={"filename": "big.mp4", "content_type": "video/mp4", "size": 50_000_000})
    assert up.status_code == 200, up.text
    r = browser().post("/analyze", data={"upload_id": up.json()["upload_id"]})
    assert r.status_code == 200 and r.json()["mock"] is True


def test_a_staged_upload_sent_compressed_is_refused(monkeypatch):
    """The signed URL can't forbid Content-Encoding: gzip; audio and visual would unpack it past 500 MB."""
    deleted = []

    class Blob:
        size, md5_hash, generation, content_encoding, time_created = 300_000, "abc==", 7, "gzip", None

        def reload(self):
            pass

        def delete(self, if_generation_match=None):
            deleted.append(1)
    monkeypatch.setattr(main, "_bucket", lambda: types.SimpleNamespace(blob=lambda name: Blob()))
    monkeypatch.setattr(main, "bucket_create", lambda name, data: pytest.fail("no marker for a refused upload"))
    with pytest.raises(main.HTTPException) as e:
        main.take_staged_upload("u1", "f.webm", "s1")
    assert e.value.status_code == 422 and "compressed" in e.value.detail and deleted


def test_a_typed_id_whose_video_is_too_long_is_free_again(calls, monkeypatch, tmp_path):
    async def too_long_everywhere(service, url, payload):
        raise main.ServiceError(service, "HTTP 422", 422, {"detail": {"error": "video_too_long"}})
    monkeypatch.setattr(main, "post_json", too_long_everywhere)
    assert upload(session_id="long1").status_code == 422
    assert not (tmp_path / "long1" / "owner.json").exists()


def test_a_staged_upload_old_enough_to_outlive_its_marker_is_refused(monkeypatch):
    """The uploads/ lifecycle drops the .taken marker after a day; the signed URL could have put the same upload
    back meanwhile. An upload that old is refused, so one ticket is analyzed once."""
    from datetime import datetime, timedelta, timezone
    deleted = []

    class Blob:
        size, md5_hash, generation, content_encoding = 5, "abc==", 7, None
        time_created = datetime.now(timezone.utc) - timedelta(hours=7)

        def reload(self):
            pass

        def delete(self, if_generation_match=None):
            deleted.append(1)
    monkeypatch.setattr(main, "_bucket", lambda: types.SimpleNamespace(blob=lambda name: Blob()))
    monkeypatch.setattr(main, "upload_taken", lambda u, i: False)
    monkeypatch.setattr(main, "bucket_create", lambda name, data: pytest.fail("no marker for a stale upload"))
    for step in (lambda: main.staged_upload("u1", "f.webm"), lambda: main.take_staged_upload("u1", "f.webm", "s1")):
        with pytest.raises(main.HTTPException) as e:
            step()
        assert e.value.status_code == 422 and "expired" in e.value.detail
    assert len(deleted) == 2
    Blob.time_created = datetime.now(timezone.utc) - timedelta(minutes=2)     # a real upload, just PUT
    markers = []
    monkeypatch.setattr(main, "bucket_create", lambda name, data: markers.append(name) or True)
    assert isinstance(main.staged_upload("u1", "f.webm"), Blob)
    assert markers == [main.staged_key("u1", "f.webm") + ".taken"]               # its ticket is spent


def test_an_answer_refused_for_no_cookie_uses_no_rate_limit(calls):
    """A browser whose cookie isn't kept shares one budget with every other: a refusal mustn't spend it."""
    r = TestClient(main.app).post("/analyze", files={"video": ("clip.webm", b"fake video")},
                                  data={"session_id": "typed1"}, headers={"X-GRC-Page": "1"})
    assert r.status_code == 403 and not main._hits


def test_signing_creates_and_refreshes_the_credentials_once_under_a_lock(monkeypatch):
    """Two first uploads on a new instance: neither may sign with an object the other made and hasn't refreshed."""
    import threading
    import google.auth
    made, signed, gate = [], [], threading.Barrier(2)

    class Creds:
        def __init__(self):
            self.valid, self.token, self.service_account_email = False, None, "default"
            made.append(self)

        def refresh(self, request):
            time.sleep(0.05)
            self.valid, self.token, self.service_account_email = True, "tok", "api@p.iam.gserviceaccount.com"

    def default(scopes=None):
        time.sleep(0.02)
        return Creds(), "p"

    class Blob:
        def generate_signed_url(self, **kw):
            signed.append((kw.get("service_account_email"), kw.get("access_token")))
            return "https://signed"
    monkeypatch.setattr(google.auth, "default", default)
    monkeypatch.setattr(main, "_signing_creds", None)
    monkeypatch.setattr(main, "_bucket", lambda: types.SimpleNamespace(blob=lambda key: Blob()))

    def go():
        gate.wait()
        main.signed_put_url("uploads/u/a.webm", "video/webm")
    threads = [threading.Thread(target=go) for _ in range(2)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert len(made) == 1 and signed == [("api@p.iam.gserviceaccount.com", "tok")] * 2


def test_mock_mode_is_charged_for_what_it_writes(monkeypatch, tmp_path):
    """MOCK saves the model cost, not the folder and history row each answer writes."""
    monkeypatch.setattr(main, "MOCK", True)
    monkeypatch.setattr(main, "SESSIONS_DIR", tmp_path)
    monkeypatch.setattr(main, "RATE_PER_BROWSER", 2)
    codes = [upload().status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    main._hits.clear()
    assert [calibration(f"cal-{i}").status_code for i in range(3)] == [200, 200, 429]


def test_a_withdrawal_body_that_isnt_understood_is_refused_not_read_as_this_browser(gaze, tmp_path):
    """A hand-typed curl with the JSON or the key wrong must be told so: "0 withdrawn" for whatever identity
    the request carried would read as "nothing to withdraw", and the consented features would stay."""
    code = consent("w1").json()["withdraw_code"]
    stranger = TestClient(main.app)                                 # another device, no cookie
    for content in ('{"withdraw_code": "%s"' % code, json.dumps(code), json.dumps([code]),
                    json.dumps({"withdrawal_code": code}), "withdraw_code=" + code):
        r = stranger.post("/consent/withdraw", content=content, headers={"content-type": "application/json"})
        assert r.status_code in (400, 422), (content, r.status_code)
    assert json.loads((tmp_path / "w1" / "consent.json").read_text())["withdrawn_at"] is None
    assert stranger.post("/consent/withdraw", json={"withdraw_code": code}).json()["withdrawn_sessions"] == 1
    assert browser().post("/consent/withdraw", json={}).status_code == 200       # the page's {}: this browser
    assert browser().post("/consent/withdraw", content=b"").status_code == 200   # an empty body too


def test_one_browser_cant_hold_every_request_slot_with_analyses(calls, monkeypatch):
    """Analyses hold a Cloud Run request slot for minutes: per browser and per instance only a few run at once,
    so short calls (GET /me, /health, history) always find a slot. A refusal costs no rate-limit token."""
    monkeypatch.setattr(main, "RUNNING_PER_BROWSER", 1)
    monkeypatch.setattr(main, "RUNNING_PER_INSTANCE", 2)
    one = browser("browser-1")
    mine = main.user_hash(one.cookies[identity.COOKIE])
    main._running.update({mine: 1, "*": 1})                        # browser-1 has one analysis running
    r = upload("browser-1")
    assert r.status_code == 429 and "already has 1" in r.json()["detail"] and not main._hits
    assert upload("browser-2").status_code == 200                   # another browser still can
    main._running.update({"*": 2})                                  # the instance's places are all taken
    r = upload("browser-2")
    assert r.status_code == 429 and "busy" in r.json()["detail"]
    assert browser("browser-2").get("/me").status_code == 200       # short calls aren't held up
    main._running.update({mine: 0, "*": 0})
    assert upload("browser-1").status_code == 200 and main._running == {}            # each place given back


def test_a_direct_upload_is_refused_before_the_put_when_its_analysis_would_be(monkeypatch):
    monkeypatch.setattr(main, "SESSIONS_BUCKET", "my-bucket")
    monkeypatch.setattr(main, "RUNNING_PER_BROWSER", 1)
    monkeypatch.setattr(main, "signed_put_url", lambda key, ct: "https://signed/" + key)
    one = browser("browser-1")
    main._running.update({main.user_hash(one.cookies[identity.COOKIE]): 1, "*": 1})
    r = one.post("/uploads", json={"filename": "a.webm", "content_type": "video/webm", "size": 10})
    assert r.status_code == 429 and not main._hits


def test_a_calibration_clip_is_streamed_to_storage_not_read_whole(gaze, tmp_path, monkeypatch):
    """Ten parallel 32 MiB clips each read whole into memory could exhaust a 1 GiB instance."""
    real = main.store_write

    def no_whole_clip(session_id, name, data):
        assert not name.startswith("calibration"), "the clip went through memory"
        return real(session_id, name, data)
    monkeypatch.setattr(main, "store_write", no_whole_clip)
    consent("c1")
    assert calibration("c1").status_code == 200


def test_uploads_to_the_bucket_read_small_chunks(monkeypatch):
    """A resumable upload reads one chunk into memory at a time (100 MiB unless set)."""
    import io
    seen = {}

    class Blob:
        chunk_size = None

        def upload_from_file(self, fileobj, rewind=False):
            seen["chunk"] = self.chunk_size
    monkeypatch.setattr(main, "_bucket", lambda: types.SimpleNamespace(blob=lambda name: Blob()))
    main.bucket_upload("sessions/s/raw.webm", io.BytesIO(b"video"))
    assert seen["chunk"] == 8 * 1024 * 1024


def test_a_calibration_that_would_be_refused_is_refused_before_the_task(gaze):
    """Consent is the page's last call before the one-minute task: a full browser or instance says so then."""
    main._running.update({"*": main.RUNNING_PER_INSTANCE})
    r = consent("full1")
    assert r.status_code == 429 and "busy" in r.json()["detail"]


def test_busy_refused_consents_cost_no_consent_budget(gaze):
    """Audit: the page retries a busy refusal by itself; each retry used a consent token, until the browser was
    locked out of consent, a "no" included, for the rest of the window."""
    main._running.update({"*": main.RUNNING_PER_INSTANCE})
    for _ in range(31):
        r = consent("full2")
        assert r.status_code == 429 and "busy" in r.json()["detail"]
    assert consent("full2", agree=False).status_code == 200


def test_a_clip_whose_store_fails_part_way_leaves_nothing(tmp_path, monkeypatch):
    import io
    monkeypatch.setattr(main, "SESSIONS_DIR", tmp_path)
    monkeypatch.setattr(main, "SESSIONS_BUCKET", "")

    def disk_full(src, dst):
        dst.write(b"part")
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(main.shutil, "copyfileobj", disk_full)
    with pytest.raises(OSError):
        main.store_stream("cal1", "calibration.webm", io.BytesIO(b"a face video"))
    assert not (tmp_path / "cal1" / "calibration.webm").exists()


def test_a_busy_audio_or_visual_is_waited_for_not_lost(monkeypatch):
    """Visual takes 3 videos at once; Cloud Run answers 429 to a 4th. That half of the answer waits its turn."""
    waits, answers = [], iter([429, 429, 200])

    async def no_wait(s):
        waits.append(s)

    async def busy_then_free(service, url, payload):
        status = next(answers)
        if status != 200:
            raise main.ServiceError(service, f"HTTP {status}", status)
        return {"ok": True}
    monkeypatch.setattr(main, "_sleep", no_wait)
    monkeypatch.setattr(main, "post_json", busy_then_free)
    assert asyncio.run(main.call("visual", "s1", "http://visual/analyze", {})) == {"ok": True}
    assert waits == [2.0, 4.0]

    async def always_busy(service, url, payload):
        raise main.ServiceError(service, "HTTP 429", 429)
    monkeypatch.setattr(main, "post_json", always_busy)
    monkeypatch.setattr(main, "BUSY_WAIT_S", 0)                     # no time left: reported unavailable
    with pytest.raises(main.ServiceError):
        asyncio.run(main.call("visual", "s1", "http://visual/analyze", {}))
    monkeypatch.setattr(main, "BUSY_WAIT_S", 600)
    waits.clear()
    with pytest.raises(main.ServiceError):                          # the question service's 429 isn't waited for
        asyncio.run(main.call("rag", "s1", "http://rag/v1/evaluate", {}))
    assert waits == []


def test_a_busy_service_reads_busy_on_health_not_down(monkeypatch):
    real = httpx.AsyncClient

    async def no_auth(*a, **k):
        return {}
    monkeypatch.setattr(main, "auth_headers", no_auth)
    monkeypatch.setattr(main.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(lambda req: httpx.Response(429)), **kw))
    assert asyncio.run(main.service_status("http://visual")) == "busy"


def test_a_calibration_is_measured_by_one_run_at_a_time_and_once(gaze, tmp_path):
    """'Upload again' after a lost reply sends the same session. Two runs would share calibration<ext>, and each
    run's cleanup would delete the other's clip and kept features."""
    consent("cal-r1")
    (tmp_path / "cal-r1" / "calibrating.json").write_text(json.dumps({"nonce": "other", "at": time.time()}))
    r = calibration("cal-r1")
    assert r.status_code == 409 and "still being measured" in r.json()["detail"] and not gaze
    (tmp_path / "cal-r1" / "calibrating.json").write_text(json.dumps({"nonce": "crashed", "at": 0}))
    assert calibration("cal-r1").status_code == 200 and len(gaze) == 1         # a crashed run's lock expires
    assert not (tmp_path / "cal-r1" / "calibrating.json").exists()               # and this run's is given back
    (tmp_path / "cal-r1" / "calibration_evaluate.parquet").write_bytes(b"kept features")
    again = calibration("cal-r1").json()
    assert again["keep_features"] is True and again["already_measured"] is True and len(gaze) == 1
    assert (tmp_path / "cal-r1" / "calibration_evaluate.parquet").read_bytes() == b"kept features"


def test_a_file_named_only_by_its_extension_is_read_like_the_page_reads_it(calls):
    assert [main.ext_of(n) for n in (".mp4", ".MOV", "a.b.webm", "noext", "", None, "dir.x/file")] == \
        [".mp4", ".mov", ".webm", "", "", "", ""]
    r = browser().post("/analyze", files={"video": (".mp4", b"fake video")}, data={})
    assert r.status_code == 200


def test_a_withdrawal_code_sent_as_null_is_refused_not_read_as_this_browser(gaze):
    stranger = TestClient(main.app)
    for body in ({"withdraw_code": None}, {"client_id": None}, {"withdraw_code": None, "client_id": None}):
        assert stranger.post("/consent/withdraw", json=body).status_code == 422


def test_a_no_deletes_calibration_features_already_kept(gaze, tmp_path):
    """A lost reply, then the box unticked before Upload again: the "no" deletes what was kept even if the
    upload after it never arrives."""
    consent("cal-no1")
    folder = tmp_path / "cal-no1"
    for name in ("calibration_evaluate.parquet", "gaze_task.json", "visual_shadow.json"):
        (folder / name).write_bytes(b"kept")
    assert consent("cal-no1", agree=False).status_code == 200
    assert sorted(p.name for p in folder.iterdir()) == ["consent.json", "owner.json"]


def test_a_no_is_never_refused_for_lack_of_room(gaze):
    """Only a "yes" (the call before the one-minute task) is refused when places are full: declining must not
    wait for one."""
    consent("full2")
    main._running.update({"*": main.RUNNING_PER_INSTANCE})
    assert consent("full2", agree=False).status_code == 200
    assert consent("full2").status_code == 429


def test_the_calibration_lock_is_only_taken_by_a_create(gaze, tmp_path, monkeypatch):
    """A lock released between a failed create and the read is created again, not overwritten; an expired one is
    deleted only while it is still that one; and a run that ended just before the lock was taken counts."""
    consent("cal-l1")
    lock = tmp_path / "cal-l1" / "calibrating.json"
    real_read = main._lock_held
    released = {"once": False}

    def released_meanwhile(session_id, name):          # the holder lets go between our create and our read
        if not released["once"]:
            released["once"] = True
            lock.unlink()
            return None
        return real_read(session_id, name)
    lock.write_text(json.dumps({"nonce": "holder", "at": time.time()}))
    monkeypatch.setattr(main, "_lock_held", released_meanwhile)
    nonce = main.take_calibration_lock("cal-l1")
    assert json.loads(lock.read_text())["nonce"] == nonce
    monkeypatch.setattr(main, "_lock_held", real_read)
    assert main.delete_lock_if("cal-l1", "calibrating.json", "someone-else") is False and lock.exists()
    main.release_calibration_lock("cal-l1", nonce)
    assert not lock.exists()

    # The run before this one kept the features after the first check and before the lock: measured once.
    real_take = main.take_calibration_lock

    def kept_meanwhile(session_id):
        (tmp_path / session_id / "calibration_evaluate.parquet").write_bytes(b"kept by the run before")
        return real_take(session_id)
    monkeypatch.setattr(main, "take_calibration_lock", kept_meanwhile)
    r = calibration("cal-l1").json()
    assert r["already_measured"] is True and not gaze and not lock.exists()


def test_kept_calibration_features_always_come_with_their_step_times(gaze, tmp_path, monkeypatch):
    """A "no" while a run measures deletes gaze_task.json; a "yes" before the run ends keeps the features. Training
    skips features without step times, so the run and the already-measured reply write them again."""
    consent("cal-st1")
    folder = tmp_path / "cal-st1"

    async def no_then_yes_meanwhile(service, url, payload):
        (folder / "gaze_task.json").unlink()                 # the "no" dropped it; the "yes" keeps the features
        (folder / "calibration_evaluate.parquet").write_bytes(b"features")
        return VISUAL
    monkeypatch.setattr(main, "post_json", no_then_yes_meanwhile)
    assert calibration("cal-st1").json()["keep_features"] is True
    assert json.loads((folder / "gaze_task.json").read_text()) == {**TASK, "session_id": "cal-st1"}

    (folder / "gaze_task.json").unlink()                     # features kept by an older run without step times
    again = calibration("cal-st1").json()
    assert again["already_measured"] is True and (folder / "gaze_task.json").exists()


def test_a_local_create_only_file_is_never_seen_half_written(tmp_path, monkeypatch):
    """open("xb") made the name visible empty until close: a lock reader took a held lock for a crashed run's."""
    monkeypatch.setattr(main, "SESSIONS_DIR", tmp_path)
    monkeypatch.setattr(main, "SESSIONS_BUCKET", "")
    seen = []
    real_link = main.os.link

    def link(src, dst):
        seen.append((main._lock_held("cal-h1", "calibrating.json"), json.loads(open(src, "rb").read())))
        real_link(src, dst)
    monkeypatch.setattr(main.os, "link", link)
    nonce = main.take_calibration_lock("cal-h1")
    assert seen == [(None, {"nonce": nonce, "at": seen[0][1]["at"]})]          # nothing there until whole
    assert main.store_files("cal-h1") == ["calibrating.json"]                  # and no staging file left
    assert main.store_create_json("cal-h1", "calibrating.json", {"nonce": "other"}) is False
    assert main.store_files("cal-h1") == ["calibrating.json"]


def test_the_history_database_is_connected_before_the_first_request(monkeypatch):
    """The request that starts a new instance must not find history down while the database connects."""
    warmed = []
    monkeypatch.setattr(main.sessions_db, "warm", lambda: warmed.append(1) or True)
    with TestClient(main.app) as c:
        assert warmed == [1]
        assert c.get("/health").status_code == 200


def test_a_withdrawal_after_the_last_consent_check_leaves_no_step_times(gaze, tmp_path, monkeypatch):
    """The step times are written before consent is read the last time, never after: a withdrawal landing right
    after that read deletes them (it writes consent first and deletes after)."""
    consent("cal-w1")
    folder = tmp_path / "cal-w1"

    async def visual_keeps(service, url, payload):
        (folder / "calibration_evaluate.parquet").write_bytes(b"features")
        return VISUAL
    monkeypatch.setattr(main, "post_json", visual_keeps)
    real_may_keep, calls = main.may_keep, []

    def may_keep_then_withdraw(sid, user):
        ok = real_may_keep(sid, user)
        calls.append(ok)
        if len(calls) == 2:                                   # the end-of-run check: the withdrawal lands now
            assert browser().post("/consent/withdraw", json={}).status_code == 200
        return ok
    monkeypatch.setattr(main, "may_keep", may_keep_then_withdraw)
    calibration("cal-w1")
    assert sorted(p.name for p in folder.iterdir()) == ["consent.json", "owner.json"]


def test_a_no_during_the_already_measured_check_gets_no_kept_reply(gaze, tmp_path, monkeypatch):
    consent("cal-w2")
    folder = tmp_path / "cal-w2"
    (folder / "calibration_evaluate.parquet").write_bytes(b"features")     # kept by a run whose reply was lost
    real_files, said_no = main.store_files, []

    def files_then_no(sid):
        out = real_files(sid)
        if sid == "cal-w2" and not said_no:                  # kept_with_steps listed the files; the "no" lands now
            said_no.append(None)                             # (the "no" lists the files too)
            said_no[0] = consent("cal-w2", agree=False).status_code
        return out
    monkeypatch.setattr(main, "store_files", files_then_no)
    r = calibration("cal-w2").json()
    assert said_no == [200] and r["keep_features"] is False and not r.get("already_measured")
    assert sorted(p.name for p in folder.iterdir()) == ["consent.json", "owner.json"]


def test_a_full_instance_starts_another_before_it_refuses_and_says_when_to_retry(gaze):
    """Audit: a cap of 6 equals Cloud Run's scale-out target (60% of concurrency 10): a full instance read as
    correctly sized, so the 7th analysis was refused while no second instance started."""
    assert main.RUNNING_PER_INSTANCE > 0.6 * 10 and main.RUNNING_PER_INSTANCE < 10
    main._running.update({"*": main.RUNNING_PER_INSTANCE})
    r = consent("full3")
    assert r.status_code == 429 and r.headers["Retry-After"] == str(main.BUSY_RETRY_AFTER_S)
    main._running.clear()
    main._running.update({main.user_hash(browser().cookies[identity.COOKIE]): main.RUNNING_PER_BROWSER})
    assert "Retry-After" not in consent("full4").headers                    # this browser's own cap: no retry
