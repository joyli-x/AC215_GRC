import pytest

pytestmark = pytest.mark.integration


def test_health_is_real_not_sample_mode(api):
    body = api.get("/health").json()
    assert body["ok"] is True
    assert body["mock"] is False          # api-service itself must be running the real merge path


def test_questions_come_from_interview_rag(api):
    r = api.post("/questions", json={"job_description": "Backend engineer", "resume_text": "Built APIs in Python"})
    assert r.status_code == 200, r.text
    assert len(r.json()["questions"]) >= 1


def test_analyze_merges_audio_visual_and_rag(analyze):
    r = analyze("it-full")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "complete"
    assert body["unavailable"] == []
    assert body["audio"]["transcript"]            # from audio
    assert body["visual"]                         # from visual
    assert body["evaluation"]                     # from interview-rag (graded the audio transcript)
    assert body["delivery_signals"]               # computed from audio + visual


def test_stopping_visual_gives_partial_result(analyze, stopped):
    with stopped("visual"):
        r = analyze("it-no-visual")
    assert r.status_code == 200, r.text           # degraded, not a 500
    body = r.json()
    assert body["status"] == "partial"
    assert [u["service"] for u in body["unavailable"]] == ["visual"]
    assert body["visual"] is None
    assert body["audio"] and body["evaluation"]


def test_stopping_audio_skips_grading(analyze, stopped):
    with stopped("audio"):
        r = analyze("it-no-audio")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "partial"
    assert [u["service"] for u in body["unavailable"]] == ["audio"]
    assert body["audio"] is None and body["visual"]
    assert body["evaluation"] is None             # grading needs the transcript
    assert body["grading"] == {"status": "skipped", "reason": "audio_unavailable"}


def test_session_saved_in_postgres(analyze, compose):
    r = analyze("it-db")
    assert r.status_code == 200, r.text
    sid = r.json()["session_id"]
    out = compose("exec", "-T", "postgres", "psql", "-U", "mlops_user", "-d", "mlops_db",
                  "-tAc", f"select count(*) from practice_sessions where session_id='{sid}'")
    assert int(out.stdout.strip()) == 1
