"""Saved sessions across real containers: api-service writes to the compose Postgres, reads back."""
import uuid

import pytest

pytestmark = pytest.mark.integration

CLIP = {"video": ("clip.webm", b"\x1a\x45\xdf\xa3" + b"0" * 2048, "video/webm")}


def answer(api, client_id, session_id, parent=""):
    r = api.post("/analyze", files=CLIP, data={
        "session_id": session_id, "client_id": client_id, "parent_session_id": parent,
        "question_text": "Tell me about a time you led a team."})
    assert r.status_code == 200, r.text
    return r.json()


def test_health_says_history_is_postgres(api):
    assert api.get("/health").json()["history"] == "postgres"


def test_answers_are_saved_and_retries_chain(api):
    me = f"it-{uuid.uuid4().hex}"
    first = answer(api, me, f"it-hist-{me[-8:]}-1")
    assert first["history"]["saved"] is True
    retry = answer(api, me, f"it-hist-{me[-8:]}-2", parent=first["session_id"])
    assert retry["history"]["parent_session_id"] == first["session_id"]

    listed = api.get("/sessions", headers={"X-Client-ID": me}).json()["sessions"]
    assert [s["session_id"] for s in listed] == [retry["session_id"], first["session_id"]]

    detail = api.get(f"/sessions/{retry['session_id']}", headers={"X-Client-ID": me}).json()
    assert [a["session_id"] for a in detail["attempts"]] == [first["session_id"], retry["session_id"]]
    assert detail["result"]["session_id"] == retry["session_id"]

    progress = api.get("/progress", headers={"X-Client-ID": me}).json()
    assert progress["session_count"] == 2
    assert set(progress["metrics"]) >= {"score_mean", "fillers_per_min", "gaze_on_camera"}

    # another browser sees none of it
    assert api.get("/sessions", headers={"X-Client-ID": f"it-{uuid.uuid4().hex}"}).json() == {"sessions": []}
    assert api.delete("/sessions", headers={"X-Client-ID": me}).json() == {"deleted": 2}

