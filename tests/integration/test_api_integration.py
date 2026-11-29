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


def test_stopping_visual_gives_partial_result(analyze, compose):
    compose("stop", "visual")
    try:
        r = analyze("it-no-visual")
        assert r.status_code == 200, r.text       # degraded, not a 500
        body = r.json()
        assert body["status"] == "partial"
        assert [u["service"] for u in body["unavailable"]] == ["visual"]
        assert body["visual"] is None
        assert body["audio"] and body["evaluation"]
    finally:
        compose("start", "visual")


def test_stopping_audio_skips_grading(analyze, compose):
    compose("stop", "audio")
    try:
        r = analyze("it-no-audio")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "partial"
        assert body["audio"] is None and body["visual"]
        assert body["evaluation"] is None         # grading needs the transcript
    finally:
        compose("start", "audio")


def test_session_saved_in_postgres(analyze, compose):
    # Yide's sessions table. Skipped until it exists, so this can merge before his work.
    has = compose("exec", "-T", "postgres", "psql", "-U", "mlops_user", "-d", "mlops_db",
                  "-tAc", "select to_regclass('public.sessions') is not null", check=False)
    if has.stdout.strip() != "t":
        pytest.skip("sessions table not created yet (Yide's DB work)")
    analyze("it-db")
    out = compose("exec", "-T", "postgres", "psql", "-U", "mlops_user", "-d", "mlops_db",
                  "-tAc", "select count(*) from sessions where session_id='it-db'")
    assert int(out.stdout.strip()) >= 1
