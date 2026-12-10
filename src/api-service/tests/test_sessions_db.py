"""Saved sessions and progress: rows written by /analyze, read back per browser (its identity
cookie, the same one practice memory uses), retries chained, deleted with their stored results."""
import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

import identity
import main
from conftest import page_client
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


def test_a_time_read_back_in_another_zone_is_still_sent_as_utc():
    """Audit: psycopg returns timestamptz in the connection's time zone; _row printed its wall time with a 'Z'."""
    from datetime import datetime, timedelta, timezone
    noon = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    row = {c.name: None for c in sessions_db.practice_sessions.columns}
    row.update(session_id="s", user_hash="u", created_at=noon.astimezone(timezone(timedelta(hours=-5))))
    from types import SimpleNamespace
    assert sessions_db._row(SimpleNamespace(_mapping=row))["created_at"] == "2026-12-10T12:00:00Z"


def test_summarize_tolerates_missing_parts():
    row = sessions_db.summarize({"session_id": "x", "status": "partial", "audio": None, "evaluation": None})
    assert row["score_mean"] is None and row["fillers_per_min"] is None and row["gaze_on_camera"] is None


def test_rows_are_private_to_each_user():
    sessions_db.record(result("a1"), "user-a")
    sessions_db.record(result("b1"), "user-b")
    assert [r["session_id"] for r in sessions_db.list_for("user-a")] == ["a1"]
    assert sessions_db.get("b1", "user-a") is None
    assert "user_hash" not in sessions_db.list_for("user-a")[0]


def test_progress_reads_a_bounded_number_of_rows_and_keeps_its_totals_exact(monkeypatch):
    """Audit: /progress loaded and returned every saved row; 50,000 of them took ~115 MiB per request, and ten at
    once ran an instance out of memory. It now plots the newest PROGRESS_POINTS, with first, latest and counts
    taken over every row."""
    monkeypatch.setattr(sessions_db, "PROGRESS_POINTS", 3)
    for i, fillers in enumerate([10, 8, 6, 4, 2]):
        sessions_db.record(result(f"r{i}", fillers=fillers), "u")
        time.sleep(0.002)                                   # distinct created_at, oldest first
    p = sessions_db.progress("u")
    m = p["metrics"]["fillers_per_min"]
    assert p["session_count"] == 5 and m["count"] == 5
    assert [x["session_id"] for x in m["series"]] == ["r2", "r3", "r4"]
    assert m["first"] == 10.0 and m["latest"] == 2.0 and m["change"] == -8.0
    seen = []
    real = sessions_db.list_for
    monkeypatch.setattr(sessions_db, "list_for", lambda user, limit=sessions_db.PAGE_SIZE, offset=0, conn=None:
                        seen.append(limit) or real(user, limit, offset, conn))
    sessions_db.progress("u")
    assert seen and all(limit == 3 for limit in seen)        # never every row


def test_progress_survives_a_history_delete_landing_between_its_reads():
    """Audit: count, first and latest are separate reads; a "Delete my history" committing between them left count > 1
    with first and latest None, and the subtraction made GET /progress a bare 500."""
    from sqlalchemy import event
    for i in range(3):
        sessions_db.record(result(f"d{i}"), "u")
    eng, fired = sessions_db.engine(), {"done": False}

    def other_tab_deletes(conn, cursor, statement, params, context, executemany):
        if not fired["done"] and "ORDER BY" in statement and "LIMIT" in statement and "IS NOT NULL" in statement:
            fired["done"] = True
            with eng.begin() as other:
                other.execute(sessions_db.practice_sessions.delete())
    event.listen(eng, "before_cursor_execute", other_tab_deletes)
    try:
        p = sessions_db.progress("u")
    finally:
        event.remove(eng, "before_cursor_execute", other_tab_deletes)
    assert fired["done"]
    for m in p["metrics"].values():                         # each summary is whole: values to compare, or none
        assert (m["first"] is None) == (m["latest"] is None)
        assert m["change"] is None or (m["first"] is not None and m["count"] > 1)


def test_retries_of_one_answer_are_capped(monkeypatch):
    monkeypatch.setattr(sessions_db, "RETRIES_SHOWN", 2)
    sessions_db.record(result("base"), "u")
    for i in range(3):
        sessions_db.record(result(f"try{i}"), "u", parent_session_id="base")
        time.sleep(0.002)
    assert [r["session_id"] for r in sessions_db.retries_of("base", "u")] == ["try1", "try2"]   # newest, oldest first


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


def test_a_retry_cannot_be_its_own_parent():
    """Audit: a reused session id once stored parent == itself, a one-row 'retry' with no first attempt."""
    row = sessions_db.record(result("s1"), "u", parent_session_id="s1")
    assert row["parent_session_id"] is None
    assert [r["session_id"] for r in sessions_db.attempt_chain("s1", "u")] == ["s1"]


def test_progress_uses_every_saved_answer(monkeypatch):
    for i in range(205):
        sessions_db.record(result(f"s{i}"), "u")
    assert sessions_db.progress("u")["session_count"] == 205
    assert len(sessions_db.list_for("u")) == 200          # the history list stays capped


def test_ping_reaches_the_database():
    sessions_db.ping()


def test_saving_twice_replaces_the_row():
    sessions_db.record(result("s1", fillers=6), "u")
    sessions_db.record(result("s1", fillers=2), "u")
    rows = sessions_db.list_for("u")
    assert len(rows) == 1 and rows[0]["filler_count"] == 2


def test_forget_deletes_only_that_user():
    sessions_db.record(result("a1"), "user-a")
    sessions_db.record(result("b1"), "user-b")
    assert sessions_db.forget("user-a") == ["a1"]
    assert sessions_db.list_for("user-a") == [] and len(sessions_db.list_for("user-b")) == 1
    sessions_db.record(result("a2"), "user-a")
    sessions_db.record(result("a3"), "user-a")
    assert sessions_db.forget("user-a", ["a3", "b1"]) == ["a3"]        # only its own, only those named
    assert sessions_db.forget("user-a", []) == []
    assert [r["session_id"] for r in sessions_db.list_for("user-a")] == ["a2"]


def test_no_database_url_falls_back_to_sqlite_in_sessions_dir(monkeypatch, tmp_path):
    monkeypatch.delenv("DATABASE_URL")
    monkeypatch.setenv("SESSIONS_DIR", str(tmp_path / "sess"))
    sessions_db.reset()
    assert sessions_db.backend_name() == "sqlite"
    sessions_db.record(result("s1"), "u")
    assert (tmp_path / "sess" / "sessions.db").exists()


# ---- through the HTTP API: one identity cookie per browser ----

@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "SESSIONS_DIR", tmp_path)
    monkeypatch.setattr(main, "SESSIONS_BUCKET", "")

    async def fake_post(service, url, payload):
        return {"audio": AUDIO, "visual": VISUAL, "rag": RAG}[service]

    monkeypatch.setattr(main, "post_json", fake_post)
    return page_client()


def analyze(client, **form):
    form.setdefault("question_text", "Tell me about a migration.")
    return client.post("/analyze", files={"video": ("clip.webm", b"fake video")}, data=form)


def test_every_answer_is_saved_to_this_browsers_history(client):
    body = analyze(client, session_id="h1").json()
    assert body["history"] == {"saved": True, "parent_session_id": None}
    listed = client.get("/sessions").json()["sessions"]
    assert [s["session_id"] for s in listed] == ["h1"]
    assert listed[0]["score_mean"] == 3.0 and listed[0]["fillers_per_min"] == 6.0


def test_first_request_sets_one_httponly_identity_cookie(client):
    client = TestClient(main.app)                                  # a browser opening the page
    r = client.get("/me", headers={"X-GRC-Page": "1"})
    assert r.status_code == 200 and client.get("/sessions").json() == {"sessions": [], "total": 0}
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(main.identity.COOKIE + "=") and "HttpOnly" in cookie and "SameSite=strict" in cookie
    assert "Secure" not in cookie                                  # plain http (docker compose)
    assert "Max-Age=31536000" in cookie
    # sent back: the same token again, with a fresh Max-Age, so a browser in use never expires
    assert client.get("/sessions").headers["set-cookie"].split(";")[0] == cookie.split(";")[0]
    assert client.get("/me").json() == client.get("/me").json()


def test_identity_cookie_is_secure_over_https(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "SESSIONS_DIR", tmp_path)
    r = TestClient(main.app, base_url="https://testserver").get("/me", headers={"X-GRC-Page": "1"})
    assert "Secure" in r.headers["set-cookie"]


def test_the_old_client_id_header_identifies_nobody(client):
    """X-Client-ID (the page's old localStorage id) no longer splits one browser into two users."""
    analyze(client, session_id="h1", client_id="legacy-id")
    assert [s["session_id"] for s in client.get("/sessions", headers={"X-Client-ID": "x"}).json()["sessions"]] == ["h1"]
    stranger = page_client()
    assert stranger.get("/sessions", headers={"X-Client-ID": "legacy-id"}).json() == {"sessions": [], "total": 0}


def test_session_detail_returns_full_result_and_retries(client):
    analyze(client, session_id="first")
    retry = analyze(client, session_id="again", parent_session_id="first").json()
    assert retry["history"]["parent_session_id"] == "first"
    detail = client.get("/sessions/first").json()
    assert detail["result"]["session_id"] == "first"
    assert [r["session_id"] for r in detail["retries"]] == ["again"]
    again = client.get("/sessions/again").json()
    assert [a["session_id"] for a in again["attempts"]] == ["first", "again"]


def test_other_browsers_cannot_read_or_reuse_a_session(client):
    analyze(client, session_id="mine")
    stranger = page_client()
    assert stranger.get("/sessions/mine").status_code == 404
    # a typed session id that another browser owns is refused before anything is written
    r = analyze(stranger, session_id="mine")
    assert r.status_code == 409 and "another browser" in r.json()["detail"]
    assert client.get("/sessions/mine").json()["result"]["question"]["question_text"] == "Tell me about a migration."
    # the owner may reuse its own id (it replaces its own answer)
    assert analyze(client, session_id="mine").status_code == 200


def test_followup_question_is_answerable_and_retry_gets_fresh_scores(client, monkeypatch):
    monkeypatch.setitem(RAG, "evaluation", {**RAG["evaluation"],
        "recommended_follow_up": "What would you do differently next time?"})
    first = analyze(client).json()
    response = client.post(f"/sessions/{first['session_id']}/followups", json={})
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
    again = analyze(client, parent_session_id=first["session_id"], **followup).json()
    assert again["grading"]["status"] == "done"
    assert calls[0]["question"] == followup["question_text"] and "question_id" not in calls[0]
    chain = client.get(f"/sessions/{again['session_id']}").json()["attempts"]
    assert [attempt["scores"]["structure"] for attempt in chain] == [2, 4]


def test_followups_enforce_ownership_and_missing_results(client):
    analyze(client, session_id="mine")
    url = "/sessions/mine/followups"
    assert page_client().post(url).status_code == 404            # another browser
    main.store_delete("mine", "result.json")
    assert client.post(url).status_code == 404


def test_ungraded_followups_do_not_invent_content_scores(client, monkeypatch):
    async def no_speech(service, url, payload):
        return {"audio": {"transcript": "", "metrics": {}}, "visual": {"windows": []}}[service]

    monkeypatch.setattr(main, "post_json", no_speech)
    first = analyze(client).json()
    response = client.post(f"/sessions/{first['session_id']}/followups")
    assert response.status_code == 200 and response.json() == {"followups": []}


def test_progress_and_delete_endpoints_remove_the_stored_results(client, tmp_path):
    analyze(client, session_id="p1")
    analyze(client, session_id="p2")
    assert (tmp_path / "p1" / "result.json").exists()
    p = client.get("/progress").json()
    assert p["session_count"] == 2 and len(p["metrics"]["gaze_on_camera"]["series"]) == 2
    assert client.delete("/sessions").json() == {"deleted": 2}
    assert client.get("/progress").json()["session_count"] == 0
    assert not (tmp_path / "p1").exists() and not (tmp_path / "p2").exists()


def test_history_reads_are_rate_limited(client, monkeypatch):
    monkeypatch.setattr(sessions_db, "HISTORY_PER_BROWSER", 2)
    analyze(client, session_id="h1")
    assert client.get("/progress").status_code == 200 and client.get("/sessions/h1").status_code == 200
    assert client.get("/progress").status_code == 429


def test_delete_history_keeps_consented_training_data(client, tmp_path):
    analyze(client, session_id="c1")
    for name in ("consent.json", "calibration_evaluate.parquet"):
        (tmp_path / "c1" / name).write_bytes(b"{}")
    assert client.delete("/sessions").json() == {"deleted": 1}
    assert sorted(p.name for p in (tmp_path / "c1").iterdir()) == ["calibration_evaluate.parquet", "consent.json",
                                                                    "owner.json"]


def test_a_row_stays_until_its_files_are_deleted(client, monkeypatch):
    """The row is the only way back to an answer's stored files: if deleting them fails, keep it."""
    analyze(client, session_id="f1")
    analyze(client, session_id="f2")

    def flaky(session_id):
        if session_id == "f1":
            raise OSError("storage unavailable")
    monkeypatch.setattr(main, "delete_session_files", flaky)
    assert client.delete("/sessions").json() == {"deleted": 1, "not_deleted": 1}
    assert [s["session_id"] for s in client.get("/sessions").json()["sessions"]] == ["f1"]
    monkeypatch.setattr(main, "delete_session_files", lambda session_id: None)
    assert client.delete("/sessions").json() == {"deleted": 1}


def test_database_down_does_not_fail_the_analysis(client, monkeypatch):
    def broken(*a, **k):
        raise OperationalError("insert", {}, Exception("connection refused"))

    monkeypatch.setattr(sessions_db, "record", broken)
    r = analyze(client, session_id="h1")
    assert r.status_code == 200
    assert r.json()["history"] == {"saved": False, "reason": "history_unavailable"}


def test_an_answer_history_couldnt_save_keeps_no_result(client, monkeypatch, tmp_path):
    """"Delete my history" finds files through rows: a result.json without a row could never be deleted."""
    def broken(*a, **k):
        raise OperationalError("insert", {}, Exception("connection refused"))
    monkeypatch.setattr(sessions_db, "record", broken)
    body = analyze(client).json()                                  # a generated id: nothing is left
    assert body["history"]["saved"] is False and not (tmp_path / body["session_id"]).exists()
    analyze(client, session_id="t1")                               # a typed id it claimed: free again, no result
    assert not (tmp_path / "t1").exists() or not list((tmp_path / "t1").iterdir())


def test_without_a_cookie_nothing_is_kept(client, tmp_path):
    """Cookies off: every request is a new browser, so anything saved would belong to nobody."""
    stranger = TestClient(main.app)
    r = analyze(stranger)
    body = r.json()
    assert body["history"] == {"saved": False, "reason": "no_cookie"} and "set-cookie" not in r.headers
    assert body["audio"] and not (tmp_path / body["session_id"]).exists()
    assert analyze(stranger, session_id="typed").status_code == 403   # an id claimed for nobody


def test_a_row_never_reaches_files_another_browser_now_owns(client, tmp_path):
    """A's files were deleted but its row stayed (a DB error); B then claimed the same typed id."""
    analyze(client, session_id="demo")
    main.delete_session_files("demo")
    other = page_client()
    assert analyze(other, session_id="demo").status_code == 200    # B's answer under the id (its row can't be saved)
    (tmp_path / "demo" / "owner.json").write_text(json.dumps({"user_hash": "browser-b"}))   # B owns the folder now
    (tmp_path / "demo" / "result.json").write_text('{"session_id": "demo", "by": "B"}')
    assert client.get("/sessions/demo").json()["result"] is None   # A's row, B's folder: not shown
    assert client.delete("/sessions").json() == {"deleted": 1}     # A's row goes, B's files stay
    assert sorted(p.name for p in (tmp_path / "demo").iterdir()) == ["owner.json", "result.json"]


def test_history_read_outage_is_a_clear_503(client, monkeypatch):
    def broken(*a, **k):
        raise OperationalError("select", {}, Exception("connection refused"))

    monkeypatch.setattr(sessions_db, "list_for", broken)
    r = client.get("/sessions")
    assert r.status_code == 503 and "unavailable" in r.json()["detail"]


def test_mock_mode_saves_history_too(client, monkeypatch):
    monkeypatch.setattr(main, "MOCK", True)
    body = analyze(client, session_id="m1").json()
    assert body["mock"] is True and body["history"]["saved"] is True
    detail = client.get("/sessions/m1").json()
    assert detail["result"]["mock"] is True


def test_health_reports_history_backend(client):
    assert client.get("/health").json()["history"] == sessions_db.backend_name()


def test_health_says_down_when_the_database_stops_answering(client, monkeypatch):
    assert client.get("/health").json()["history"] == sessions_db.backend_name()

    def broken():
        raise OperationalError("select 1", {}, Exception("gone"))
    monkeypatch.setattr(sessions_db, "ping", broken)
    assert client.get("/health").json()["history"] == sessions_db.backend_name()   # checked < 30 s ago
    main._history_check["at"] -= main.HISTORY_CHECK_S
    assert client.get("/health").json()["history"] == "down"


def test_a_result_that_cant_be_stored_still_comes_back_and_keeps_its_row(client, monkeypatch):
    """The analysis is done: a storage error on result.json must not turn it into a 500. The row stays,
    so "Delete my history" can still reach the answer's folder."""
    def broken(session_id, result):
        raise OSError("disk full")
    monkeypatch.setattr(main, "save_result", broken)
    r = analyze(client, session_id="r1")
    assert r.status_code == 200
    assert r.json()["history"] == {"saved": True, "parent_session_id": None, "result_stored": False}
    assert [s["session_id"] for s in client.get("/sessions").json()["sessions"]] == ["r1"]


def test_a_reused_session_id_whose_result_cant_be_stored_never_shows_the_earlier_result(client, monkeypatch, tmp_path):
    """Audit: the second answer under a typed id replaced the row but its result.json failed to save; the first
    answer's result.json stayed, and GET /sessions/{id} paired it with the new row (another answer's feedback)."""
    first = analyze(client, session_id="X")
    assert first.status_code == 200 and (tmp_path / "X" / "result.json").exists()
    real = main.save_result

    def broken(session_id, result):
        raise OSError("disk full")
    monkeypatch.setattr(main, "save_result", broken)
    second = analyze(client, session_id="X")
    assert second.json()["history"]["result_stored"] is False
    assert client.get("/sessions/X").json()["result"] is None        # the row, without another answer's result
    assert client.post("/sessions/X/followups").status_code == 404

    monkeypatch.setattr(main, "save_result", real)
    analyze(client, session_id="X")
    monkeypatch.setattr(main, "save_result", broken)
    gone = main.store_delete

    def undeletable(session_id, name):
        raise OSError("read-only")
    monkeypatch.setattr(main, "store_delete", undeletable)
    kept = analyze(client, session_id="X").json()                    # can't clear it: the old row keeps its result
    assert kept["history"] == {"saved": False, "reason": "history_unavailable"}
    monkeypatch.setattr(main, "store_delete", gone)
    saved = client.get("/sessions/X").json()
    assert saved["result"]["session_id"] == "X" and saved["session"]["created_at"]


def test_a_first_answer_under_a_typed_id_whose_result_cant_be_stored_still_gets_its_row(client, monkeypatch, tmp_path):
    """Audit: a typed id this answer just claimed has no earlier result to clear, yet a failed save took the
    clear-the-earlier-result path; when that delete failed too, no row went in, so "Delete my history" could
    never reach what the save had left in the folder, and the id stayed claimed."""
    def wrote_then_failed(session_id, result):
        (tmp_path / session_id / "result.json").write_text(json.dumps(result, indent=1))
        raise OSError("reply lost")

    def undeletable(session_id, name):
        raise OSError("read-only")
    saving, deleting = main.save_result, main.store_delete
    monkeypatch.setattr(main, "save_result", wrote_then_failed)
    monkeypatch.setattr(main, "store_delete", undeletable)
    first = analyze(client, session_id="Fresh1").json()
    assert first["history"]["saved"] is True and first["history"]["result_stored"] is False
    assert [r["session_id"] for r in client.get("/sessions").json()["sessions"]] == ["Fresh1"]
    monkeypatch.setattr(main, "save_result", saving)
    monkeypatch.setattr(main, "store_delete", deleting)
    assert client.delete("/sessions").json()["deleted"] == 1
    assert not (tmp_path / "Fresh1").exists() or not any((tmp_path / "Fresh1").iterdir())


def test_an_unreachable_database_is_tried_once_then_fails_fast(monkeypatch):
    """A database that stops answering must not hold every caller for minutes: a short connect timeout,
    and for RETRY_AFTER_S after a failure, callers fail at once."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:1/db")
    sessions_db.reset()
    made = []
    real = sessions_db.create_engine
    monkeypatch.setattr(sessions_db, "create_engine", lambda *a, **k: made.append(k) or real(*a, **k))
    try:
        for _ in range(3):
            with pytest.raises(OperationalError):
                sessions_db.engine()
        assert len(made) == 1
        assert made[0]["connect_args"]["connect_timeout"] == sessions_db.CONNECT_TIMEOUT_S
        assert "statement_timeout" in made[0]["connect_args"]["options"]
        assert made[0]["pool_timeout"] == sessions_db.CONNECT_TIMEOUT_S
    finally:
        sessions_db.reset()


def test_delete_keeps_a_row_an_answer_replaced_after_it_was_listed():
    """"Delete my history" deletes files, then rows. A row replaced in between (an answer under the same
    session id finishing in another tab) has new files the delete never saw: that row must stay."""
    sessions_db.record(result("same"), "user-a")
    listed = sessions_db.listed_rows("user-a")
    time.sleep(0.01)
    sessions_db.record(result("same"), "user-a")              # replaced meanwhile
    assert sessions_db.forget("user-a", rows=listed) == []
    assert [r["session_id"] for r in sessions_db.list_for("user-a")] == ["same"]
    assert sessions_db.forget("user-a", rows=sessions_db.listed_rows("user-a")) == ["same"]


def test_an_answer_under_a_typed_id_puts_back_an_owner_json_a_delete_removed(client, tmp_path):
    body = analyze(client, session_id="t1").json()
    (tmp_path / "t1" / "owner.json").unlink()                 # a "Delete my history" in another tab, meanwhile
    user = main.user_hash(client.cookies[identity.COOKIE])
    asyncio.run(main.keep_answer(body, user, "", False, False))
    assert json.loads((tmp_path / "t1" / "owner.json").read_text())["user_hash"] == user


def test_a_database_that_stops_answering_doesnt_hold_health_or_the_answer(client, monkeypatch):
    monkeypatch.setattr(main, "DB_WAIT_S", 0.05)
    monkeypatch.setattr(main, "HEALTH_WAIT_S", 0.1)
    monkeypatch.setattr(main, "history_status", lambda: time.sleep(0.5) or "postgres")
    assert client.get("/health").json()["history"] == "down"
    monkeypatch.setattr(sessions_db, "record", lambda *a: time.sleep(0.5))
    r = analyze(client, session_id="slow")
    assert r.status_code == 200 and r.json()["history"] == {"saved": False, "reason": "history_unavailable"}


def test_a_first_history_check_still_running_reads_checking(client, monkeypatch):
    """A cold instance's first connection can take a few seconds: that isn't "down" yet."""
    monkeypatch.setattr(main, "HEALTH_WAIT_S", 0.05)
    monkeypatch.setattr(main, "history_status", lambda: time.sleep(0.5) or "postgres")
    assert client.get("/health").json()["history"] == "checking"


def test_an_answer_under_a_typed_id_another_browser_claimed_meanwhile_keeps_nothing(client, tmp_path):
    """This browser's own "Delete my history" emptied the folder while the answer ran, and another browser
    then claimed the id: nothing of the answer may go into that folder or into history."""
    body = analyze(client, session_id="t1").json()
    body["session_id"] = "t2"
    (tmp_path / "t2").mkdir()
    (tmp_path / "t2" / "owner.json").write_text(json.dumps({"user_hash": "someone-else"}))
    asyncio.run(main.keep_answer(body, "me", "", False, False))
    assert body["history"] == {"saved": False, "reason": "session_id_taken"}
    assert not (tmp_path / "t2" / "result.json").exists() and sessions_db.list_for("me") == []
    assert json.loads((tmp_path / "t2" / "owner.json").read_text())["user_hash"] == "someone-else"


def test_a_typed_id_answer_kept_without_a_row_leaves_no_shadow_output(client, tmp_path, monkeypatch):
    """No row means "Delete my history" can never reach the folder: what visual wrote there goes now."""
    def broken(*a, **k):
        raise OperationalError("insert", {}, Exception("connection refused"))
    monkeypatch.setattr(sessions_db, "record", broken)
    plain = main.post_json

    async def with_shadow(service, url, payload):
        if service == "visual":
            (tmp_path / "t3" / "visual_shadow.json").write_text("{}")
        return await plain(service, url, payload)
    monkeypatch.setattr(main, "post_json", with_shadow)
    assert analyze(client, session_id="t3").json()["history"]["reason"] == "history_unavailable"
    assert not (tmp_path / "t3" / "visual_shadow.json").exists() and not (tmp_path / "t3" / "owner.json").exists()


def test_delete_racing_an_answer_under_the_same_id_keeps_that_answer_reachable(client, tmp_path, monkeypatch):
    """Another tab's answer under the same typed id lands after this delete removed the folder's files: its
    row stays, and the folder is still this browser's (so the next delete, and the next answer, work)."""
    analyze(client, session_id="abc")
    user = main.user_hash(client.cookies[identity.COOKIE])
    real = main.delete_session_files

    def racing(sid):
        real(sid)                                   # files gone, owner.json last ...
        time.sleep(0.01)
        sessions_db.record(result(sid), user)       # ... then the other tab's answer lands
        (tmp_path / sid).mkdir(exist_ok=True)
        (tmp_path / sid / "result.json").write_text("{}")
    monkeypatch.setattr(main, "delete_session_files", racing)
    assert client.delete("/sessions").json() == {"deleted": 0}
    assert main.session_owner("abc") == user
    assert [s["session_id"] for s in client.get("/sessions").json()["sessions"]] == ["abc"]


def test_a_delete_racing_an_answer_never_leaves_its_result_behind(client, tmp_path, monkeypatch):
    """result.json is written before the row: a "Delete my history" that lists the row finds the file too,
    and one that runs before the row exists leaves the answer (row and file) whole."""
    body = analyze(client, session_id="seed").json()
    user = main.user_hash(client.cookies[identity.COOKIE])
    body["session_id"] = "race"
    real = sessions_db.record
    deleted = {}

    def record_then_delete(result, user_hash, parent=None):
        assert (tmp_path / "race" / "result.json").exists()     # the file is already there
        row = real(result, user_hash, parent)
        deleted.update(client.delete("/sessions").json())      # another tab's delete, right after the row
        return row
    monkeypatch.setattr(sessions_db, "record", record_then_delete)
    (tmp_path / "race").mkdir()
    (tmp_path / "race" / "owner.json").write_text(json.dumps({"user_hash": user}))
    asyncio.run(main.keep_answer(body, user, "", True, False))
    assert deleted == {"deleted": 2}
    assert not (tmp_path / "race").exists() and sessions_db.list_for(user) == []


def test_a_stalled_history_database_leaves_the_default_threads_free(client, monkeypatch):
    """Waiting on the database happens on the event loop: uploads, storage and service calls still get
    asyncio's default threads while several answers wait for a row."""
    import threading
    stuck = threading.Event()
    monkeypatch.setattr(main, "DB_WAIT_S", 0.5)
    monkeypatch.setattr(sessions_db, "record", lambda *a: stuck.wait(2))
    user = "u"

    async def scenario():
        loop = asyncio.get_running_loop()
        from concurrent.futures import ThreadPoolExecutor
        loop.set_default_executor(ThreadPoolExecutor(max_workers=2))
        answers = [dict(result(f"w{i}")) for i in range(4)]
        waiting = [asyncio.create_task(main.keep_answer(a, user, "", True, False)) for a in answers]
        await asyncio.sleep(0.05)
        start = time.monotonic()
        await asyncio.to_thread(lambda: None)
        free_after = time.monotonic() - start
        await asyncio.gather(*waiting)
        return free_after, answers
    try:
        free_after, answers = asyncio.run(scenario())
    finally:
        stuck.set()
    assert free_after < 0.2
    assert all(a["history"] == {"saved": False, "reason": "history_unavailable"} for a in answers)


def test_two_overlapping_deletes_dont_put_owner_json_back(client, tmp_path, monkeypatch):
    """Another tab's "Delete my history" removed the row meanwhile: that folder has no answer left to own."""
    analyze(client, session_id="gone")
    user = main.user_hash(client.cookies[identity.COOKIE])
    real = main.delete_session_files

    def other_tab_too(sid):
        real(sid)
        sessions_db.forget(user)                     # the other delete's rows go first
    monkeypatch.setattr(main, "delete_session_files", other_tab_too)
    assert client.delete("/sessions").json() == {"deleted": 0}
    assert not (tmp_path / "gone" / "owner.json").exists()


def test_a_history_check_that_ends_between_polls_still_counts(monkeypatch):
    """/health waits 4 s; a database that fails after 5 s must still read "down" at the next poll, not the
    state from before the outage, and that poll must not start another check."""
    checks = []
    monkeypatch.setattr(main, "history_status", lambda: checks.append(1) or time.sleep(0.2) or "down")
    main._history_check.update(at=time.monotonic() - main.HISTORY_CHECK_S - 1, state="postgres")

    async def two_polls():
        first = await main.cached_history_status(0.05)
        await asyncio.sleep(0.4)
        return first, await main.cached_history_status(0.05)
    assert asyncio.run(two_polls()) == ("postgres", "down")
    assert len(checks) == 1


def test_a_delete_whose_rows_stay_keeps_their_folders_claimed(client, tmp_path, monkeypatch):
    """Files deleted, then the database fails: the rows stay, so their folders must stay this browser's."""
    analyze(client, session_id="kept1")
    user = main.user_hash(client.cookies[identity.COOKIE])

    def broken(*a, **k):
        raise OperationalError("delete", {}, Exception("connection refused"))
    monkeypatch.setattr(sessions_db, "forget", broken)
    assert client.delete("/sessions").status_code == 503
    assert main.session_owner("kept1") == user


def test_an_answer_under_an_id_another_browsers_row_still_holds_says_so(client, monkeypatch):
    """Another browser's row for this id outlived its delete: the answer can't be saved, and that isn't an
    outage the user should wait out."""
    sessions_db.record(result("held"), "someone-else")
    r = analyze(client, session_id="held")
    assert r.status_code == 200 and r.json()["history"] == {"saved": False, "reason": "session_id_taken"}


def test_two_answers_of_one_browser_under_one_id_at_once_both_count(monkeypatch):
    """Postgres: the second INSERT meets the first's row (unique key). This browser's own: replace it.
    Another browser's: refuse (session_id_taken)."""
    from sqlalchemy.exc import IntegrityError
    real, raced = sessions_db._record, []

    def first_one_loses(result_, user, parent):
        if not raced:
            raced.append(1)
            real(result_, user, parent)                       # the other answer's row goes in first
            raise IntegrityError("insert", {}, Exception("duplicate key value"))
        return real(result_, user, parent)
    monkeypatch.setattr(sessions_db, "_record", first_one_loses)
    sessions_db.record(result("both"), "me")
    assert [r["session_id"] for r in sessions_db.list_for("me")] == ["both"]
    raced.clear()
    monkeypatch.setattr(sessions_db, "_record", lambda r_, u, p: (real(r_, "someone-else", p), (_ for _ in ()).throw(
        IntegrityError("insert", {}, Exception("duplicate key value")))))
    with pytest.raises(IntegrityError):
        sessions_db.record(result("theirs"), "me")


def test_history_lists_every_answer_a_page_at_a_time(client):
    """Progress counts every answer: the list says how many there are and reaches the oldest."""
    from sqlalchemy import select
    analyze(client, session_id="first")
    with sessions_db.engine().connect() as conn:
        user = conn.execute(select(sessions_db.practice_sessions.c.user_hash)).scalar_one()
    for i in range(204):
        sessions_db.record(result(f"s{i:03}"), user)
    page1 = client.get("/sessions").json()
    page2 = client.get("/sessions", params={"offset": 200}).json()
    assert page1["total"] == page2["total"] == 205
    assert len(page1["sessions"]) == 200 and len(page2["sessions"]) == 5
    assert len({s["session_id"] for s in page1["sessions"] + page2["sessions"]}) == 205
    assert client.get("/sessions", params={"offset": -1}).status_code == 422
    for past in (2**31, 2**63, 10**30):                              # never reaches the database: no 500, no 503
        assert client.get("/sessions", params={"offset": past}).status_code == 422


def test_a_storage_error_while_cleaning_up_keeps_the_finished_answer(client, monkeypatch):
    """No history row: the folder this answer made (or the typed id it claimed) is given back, best effort.
    Storage failing then must not turn minutes of finished analysis into a 500."""
    down, real = [], main.store_files

    def broken(*a, **k):
        down.append(1)                                              # from here storage fails too
        raise OperationalError("insert", {}, Exception("connection refused"))
    monkeypatch.setattr(sessions_db, "record", broken)

    def no_listing(session_id):
        if down:
            raise RuntimeError("storage down")
        return real(session_id)
    monkeypatch.setattr(main, "store_files", no_listing)
    for form in ({"session_id": "demo"}, {}):                         # a typed id it claimed; a generated one
        down.clear()
        r = analyze(client, **form)
        assert down and r.status_code == 200 and r.json()["history"]["saved"] is False


def test_a_storage_error_checking_a_typed_ids_owner_keeps_the_finished_answer(client, monkeypatch):
    def down(*a, **k):
        raise RuntimeError("storage down")
    monkeypatch.setattr(main, "still_ours", down)
    r = analyze(client, session_id="demo2")
    assert r.status_code == 200 and r.json()["history"] == {"saved": False, "reason": "history_unavailable"}
    assert client.get("/sessions").json()["total"] == 0


def test_startup_waits_for_a_database_that_appears_late(monkeypatch):
    """A new Cloud Run instance's Cloud SQL socket can appear seconds after start: the first connections fail, and
    a failure made every caller fail fast for RETRY_AFTER_S. Startup retries at once until it connects."""
    calls = []

    def late(*a, **k):
        calls.append(1)
        if len(calls) < 3:
            sessions_db._failed_at = sessions_db.time.monotonic()
            raise RuntimeError("socket not there yet")
        return "engine"
    monkeypatch.setattr(sessions_db, "engine", late)
    assert sessions_db.warm(deadline_s=5, pause_s=0) is True and len(calls) == 3
    assert sessions_db._failed_at is None


def test_startup_gives_up_on_a_database_that_never_appears(monkeypatch, capsys):
    def never(*a, **k):
        raise RuntimeError("socket not there\nsecond line")
    monkeypatch.setattr(sessions_db, "engine", never)
    assert sessions_db.warm(deadline_s=0, pause_s=0) is False
    assert '"stage": "history_warm"' in capsys.readouterr().out
