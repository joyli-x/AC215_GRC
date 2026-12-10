"""Saved sessions and progress: rows written by /analyze, read back per browser, retries chained."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

import main
import sessions_db

AUDIO = {"duration_s": 60.0, "transcript": "I led the migration.",
         "metrics": {"speaking_rate_wpm": 140, "filler_count": 6, "pause_count": 4,
                     "long_pause_count": 2, "speaking_duration_s": 60.0}}
VISUAL = {"quality_flags": [], "windows": [{"face_visible": True, "gaze_on_camera_ratio": 0.6}]}
RAG = {"evaluation": {"scores": {"structure": 2, "relevance": 4}, "highest_priority_weakness": "structure"}}


def result(session_id="s1", fillers=6, structure=2):
    audio = {**AUDIO, "metrics": {**AUDIO["metrics"], "filler_count": fillers}}
    return {"session_id": session_id, "status": "complete", "grading": {"status": "done"},
            "question": {"question_id": "q1", "question_text": "Tell me about a migration."},
            "audio": audio, "delivery_signals": main.delivery_signals(audio, VISUAL),
            "evaluation": {"evaluation": {"scores": {"structure": structure, "relevance": 4},
                                          "highest_priority_weakness": "structure"}}}


# ---- the module on its own ----

def test_summarize_pulls_the_tracked_numbers():
    row = sessions_db.summarize(result())
    assert row["scores"] == {"structure": 2, "relevance": 4} and row["score_mean"] == 3.0
    assert row["weakest_dimension"] == "structure"
    assert row["fillers_per_min"] == 6.0 and row["long_pause_count"] == 2
    assert row["gaze_on_camera"] == 0.6 and row["face_visible"] == 1.0


def test_summarize_tolerates_missing_parts():
    row = sessions_db.summarize({"session_id": "x", "status": "partial", "audio": None, "evaluation": None})
    assert row["score_mean"] is None and row["fillers_per_min"] is None and row["gaze_on_camera"] is None


def test_rows_are_private_to_each_user():
    sessions_db.record(result("a1"), "user-a")
    sessions_db.record(result("b1"), "user-b")
    assert [r["session_id"] for r in sessions_db.list_for("user-a")] == ["a1"]
    assert sessions_db.get("b1", "user-a") is None
    assert "user_hash" not in sessions_db.list_for("user-a")[0]


def test_retry_chain_and_foreign_parent_dropped():
    sessions_db.record(result("first"), "u")
    sessions_db.record(result("second"), "u", parent_session_id="first")
    sessions_db.record(result("third"), "u", parent_session_id="second")
    assert [r["session_id"] for r in sessions_db.attempt_chain("third", "u")] == ["first", "second", "third"]
    assert sessions_db.first_attempt("third", "u")["session_id"] == "first"
    assert [r["session_id"] for r in sessions_db.retries_of("first", "u")] == ["second"]
    # someone else's session id can't be claimed as a parent
    row = sessions_db.record(result("other"), "intruder", parent_session_id="first")
    assert row["parent_session_id"] is None


def test_progress_first_vs_latest():
    sessions_db.record(result("s1", fillers=6, structure=2), "u")
    sessions_db.record(result("s2", fillers=3, structure=4), "u")
    p = sessions_db.progress("u")
    assert p["session_count"] == 2
    fillers = p["metrics"]["fillers_per_min"]
    assert [pt["value"] for pt in fillers["series"]] == [6.0, 3.0]
    assert fillers["first"] == 6.0 and fillers["latest"] == 3.0 and fillers["change"] == -3.0
    assert fillers["better"] == "lower"
    assert p["metrics"]["score_mean"]["change"] == 1.0


def test_saving_twice_replaces_the_row():
    sessions_db.record(result("s1", fillers=6), "u")
    sessions_db.record(result("s1", fillers=2), "u")
    rows = sessions_db.list_for("u")
    assert len(rows) == 1 and rows[0]["filler_count"] == 2


def test_forget_deletes_only_that_user():
    sessions_db.record(result("a1"), "user-a")
    sessions_db.record(result("b1"), "user-b")
    assert sessions_db.forget("user-a") == 1
    assert sessions_db.list_for("user-a") == [] and len(sessions_db.list_for("user-b")) == 1


def test_no_database_url_falls_back_to_sqlite_in_sessions_dir(monkeypatch, tmp_path):
    monkeypatch.delenv("DATABASE_URL")
    monkeypatch.setenv("SESSIONS_DIR", str(tmp_path / "sess"))
    sessions_db.reset()
    assert sessions_db.backend_name() == "sqlite"
    sessions_db.record(result("s1"), "u")
    assert (tmp_path / "sess" / "sessions.db").exists()


# ---- through the HTTP API ----

@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "SESSIONS_DIR", tmp_path)

    async def fake_post(service, url, payload):
        return {"audio": AUDIO, "visual": VISUAL, "rag": RAG}[service]

    monkeypatch.setattr(main, "post_json", fake_post)
    return TestClient(main.app)


def analyze(client, **form):
    form.setdefault("question_text", "Tell me about a migration.")
    return client.post("/analyze", files={"video": ("clip.webm", b"fake video")}, data=form)


def test_analyze_with_client_id_saves_history(client):
    body = analyze(client, session_id="h1", client_id="browser-1").json()
    assert body["history"] == {"saved": True, "parent_session_id": None}
    listed = client.get("/sessions", headers={"X-Client-ID": "browser-1"}).json()["sessions"]
    assert [s["session_id"] for s in listed] == ["h1"]
    assert listed[0]["score_mean"] == 3.0 and listed[0]["fillers_per_min"] == 6.0


def test_analyze_without_client_id_saves_nothing(client):
    body = analyze(client, session_id="h1").json()
    assert body["history"] == {"saved": False, "reason": "no_client_id"}
    assert sessions_db.list_for(main.user_hash("browser-1")) == []


def test_session_detail_returns_full_result_and_retries(client):
    analyze(client, session_id="first", client_id="b")
    retry = analyze(client, session_id="again", client_id="b", parent_session_id="first").json()
    assert retry["history"]["parent_session_id"] == "first"
    detail = client.get("/sessions/first?client_id=b").json()
    assert detail["result"]["session_id"] == "first"
    assert [r["session_id"] for r in detail["retries"]] == ["again"]
    again = client.get("/sessions/again", headers={"X-Client-ID": "b"}).json()
    assert [a["session_id"] for a in again["attempts"]] == ["first", "again"]


def test_other_browsers_cannot_read_a_session(client):
    analyze(client, session_id="mine", client_id="b")
    assert client.get("/sessions/mine", headers={"X-Client-ID": "someone-else"}).status_code == 404


def test_followup_question_is_answerable_and_retry_gets_fresh_scores(client, monkeypatch):
    monkeypatch.setitem(RAG, "evaluation", {**RAG["evaluation"],
        "recommended_follow_up": "What would you do differently next time?"})
    first = analyze(client, client_id="b").json()
    headers = {"X-Client-ID": "b"}
    response = client.post(f"/sessions/{first['session_id']}/followups", headers=headers, json={})
    assert response.status_code == 200
    items = response.json()["followups"]
    assert items[0]["goal"] == {"metric": "content.scores.structure", "op": ">=", "target": 3}
    followup = items[-1]["question"]
    assert followup == {"question_id": "", "question_text": "What would you do differently next time?"}

    # Resubmitting the question returned by the actual endpoint calls the grader again with free text.
    calls = []

    async def improved(service, url, payload):
        if service == "rag":
            calls.append(payload)
            return {"evaluation": {"scores": {"structure": 4, "relevance": 4}}}
        return {"audio": AUDIO, "visual": VISUAL}[service]

    monkeypatch.setattr(main, "post_json", improved)
    again = analyze(client, client_id="b", parent_session_id=first["session_id"], **followup).json()
    assert again["grading"]["status"] == "done"
    assert calls[0]["question"] == followup["question_text"] and "question_id" not in calls[0]
    chain = client.get(f"/sessions/{again['session_id']}", headers=headers).json()["attempts"]
    assert [attempt["scores"]["structure"] for attempt in chain] == [2, 4]


def test_followups_enforce_ownership_and_missing_results(client):
    analyze(client, session_id="mine", client_id="b")
    url = "/sessions/mine/followups"
    assert client.post(url).status_code == 422
    assert client.post(url, headers={"X-Client-ID": "someone-else"}).status_code == 404
    main.store_delete("mine", "result.json")
    assert client.post(url, headers={"X-Client-ID": "b"}).status_code == 404


def test_ungraded_followups_do_not_invent_content_scores(client, monkeypatch):
    async def no_speech(service, url, payload):
        return {"audio": {"transcript": "", "metrics": {}}, "visual": {"windows": []}}[service]

    monkeypatch.setattr(main, "post_json", no_speech)
    first = analyze(client, client_id="b").json()
    response = client.post(f"/sessions/{first['session_id']}/followups", headers={"X-Client-ID": "b"})
    assert response.status_code == 200 and response.json() == {"followups": []}


def test_history_endpoints_need_a_client_id(client):
    assert client.get("/sessions").status_code == 422
    assert client.get("/progress").status_code == 422


def test_progress_and_delete_endpoints(client):
    analyze(client, session_id="p1", client_id="b")
    analyze(client, session_id="p2", client_id="b")
    p = client.get("/progress", headers={"X-Client-ID": "b"}).json()
    assert p["session_count"] == 2 and len(p["metrics"]["gaze_on_camera"]["series"]) == 2
    assert client.delete("/sessions", headers={"X-Client-ID": "b"}).json() == {"deleted": 2}
    assert client.get("/progress", headers={"X-Client-ID": "b"}).json()["session_count"] == 0


def test_database_down_does_not_fail_the_analysis(client, monkeypatch):
    def broken(*a, **k):
        raise OperationalError("insert", {}, Exception("connection refused"))

    monkeypatch.setattr(sessions_db, "record", broken)
    r = analyze(client, session_id="h1", client_id="b")
    assert r.status_code == 200
    assert r.json()["history"] == {"saved": False, "reason": "history_unavailable"}


def test_history_read_outage_is_a_clear_503(client, monkeypatch):
    def broken(*a, **k):
        raise OperationalError("select", {}, Exception("connection refused"))

    monkeypatch.setattr(sessions_db, "list_for", broken)
    r = client.get("/sessions", headers={"X-Client-ID": "b"})
    assert r.status_code == 503 and "unavailable" in r.json()["detail"]


def test_mock_mode_saves_history_too(client, monkeypatch):
    monkeypatch.setattr(main, "MOCK", True)
    body = analyze(client, session_id="m1", client_id="b").json()
    assert body["mock"] is True and body["history"]["saved"] is True
    detail = client.get("/sessions/m1", headers={"X-Client-ID": "b"}).json()
    assert detail["result"]["mock"] is True


def test_health_reports_history_backend(client):
    assert client.get("/health").json()["history"] == sessions_db.backend_name()
