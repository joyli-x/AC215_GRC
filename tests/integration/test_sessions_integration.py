"""Saved sessions across real containers: api-service writes to the compose Postgres, reads back.

Identity is the grc_learner cookie, so each simulated browser is its own httpx client."""
import uuid

import pytest

pytestmark = pytest.mark.integration

CLIP = {"video": ("clip.webm", b"\x1a\x45\xdf\xa3" + b"0" * 2048, "video/webm")}


def answer(client, session_id, parent=""):
    r = client.post("/analyze", files=CLIP, data={
        "session_id": session_id, "parent_session_id": parent,
        "question_text": "Tell me about a time you led a team."})
    assert r.status_code == 200, r.text
    return r.json()


def test_health_says_history_is_postgres(api):
    assert api.get("/health").json()["history"] == "postgres"


def test_answers_are_saved_and_retries_chain(browser):
    me, other = browser(), browser()
    tag = uuid.uuid4().hex[:8]
    first = answer(me, f"it-hist-{tag}-1")
    assert first["history"]["saved"] is True
    retry = answer(me, f"it-hist-{tag}-2", parent=first["session_id"])
    assert retry["history"]["parent_session_id"] == first["session_id"]

    listed = me.get("/sessions").json()["sessions"]
    assert [s["session_id"] for s in listed] == [retry["session_id"], first["session_id"]]

    detail = me.get(f"/sessions/{retry['session_id']}").json()
    assert [a["session_id"] for a in detail["attempts"]] == [first["session_id"], retry["session_id"]]
    assert detail["result"]["session_id"] == retry["session_id"]

    progress = me.get("/progress").json()
    assert progress["session_count"] == 2
    assert set(progress["metrics"]) >= {"score_mean", "fillers_per_min", "gaze_on_camera"}

    # another browser sees none of it, and cannot take the session id over
    assert other.get("/sessions").json() == {"sessions": [], "total": 0}
    assert other.get(f"/sessions/{first['session_id']}").status_code == 404
    taken = other.post("/analyze", files=CLIP, data={"session_id": first["session_id"], "question_text": "x"})
    assert taken.status_code == 409, taken.text
    # a header naming someone else identifies nobody
    assert other.get("/sessions", headers={"X-Client-ID": "anything"}).json() == {"sessions": [], "total": 0}

    assert me.delete("/sessions").json() == {"deleted": 2}
    assert me.get("/sessions").json() == {"sessions": [], "total": 0}
    assert me.get(f"/sessions/{first['session_id']}").status_code == 404
    assert me.delete("/sessions").json() == {"deleted": 0}
