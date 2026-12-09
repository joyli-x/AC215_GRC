"""Backend system flow over HTTP. No browser/UI changes are needed for this contract.

CI runs the real gateway and stores real learner documents, with deterministic
audio/visual/RAG downstream fixtures. Real-bank retrieval is tested in interview-rag.
"""
import os
import uuid

import httpx
import pytest

pytestmark = pytest.mark.system


def test_four_recordings_weakest_question_retry_and_cross_session_memory():
    base = os.environ.get("API_URL", "http://localhost:8000")
    with httpx.Client(base_url=base, timeout=120) as user:
        user.get("/me", headers={"X-GRC-Page": "1"})   # the page's first call: gets this browser's cookie
        selection = user.post("/practice-rounds", json={"resume_text": "Built a Python backend.",
            "job_description": "Backend engineer building reliable APIs."})
        assert selection.status_code == 200, selection.text
        body = selection.json()
        pid = body["practice_id"]
        assert len(body["questions"]) == 4
        assert user.post(f"/practice-rounds/{pid}/followup").status_code == 409
        for question in body["questions"]:
            response = user.post("/analyze", data={"practice_id": pid, "question_id": question["question_id"],
                "attempt_id": uuid.uuid4().hex}, files={"video": ("clip.webm", b"mock-recording", "video/webm")})
            assert response.status_code == 200, response.text
            assert response.json()["grading"]["status"] == "done"
            assert response.json()["practice"]["memory_updated"] is True
        followup = user.post(f"/practice-rounds/{pid}/followup")
        assert followup.status_code == 200, followup.text
        followup = followup.json()
        assert followup["source_question_id"] == "mock-2"
        assert followup["question"]["question_id"] not in {q["question_id"] for q in body["questions"]}
        assert followup["exercise"]["kind"] == "content"
        assert followup["exercise"]["area"] == "specificity"
        assert user.post(f"/practice-rounds/{pid}/followup").json() == followup
        response = user.post(f"/practice-rounds/{pid}/answers", json={
            "question_id": followup["question"]["question_id"], "answer_text": "I owned the API and verified the rollout.",
            "attempt_id": "followup"})
        assert response.status_code == 200, response.text
        assert response.json()["comparison"]["delta"] == 2
        with httpx.Client(base_url=base, cookies=user.cookies, timeout=120) as returning:
            memory = returning.get("/learner/memory").json()
            assert memory["coaching_memory"]["attempt_count"] == 5
            new_round = returning.post("/practice-rounds", json={})
            assert new_round.status_code == 200, new_round.text
            assert new_round.json()["practice_id"] != pid
            assert returning.get("/learner/memory").json()["profile"]["resume_text"] == "Built a Python backend."
        with httpx.Client(base_url=base, timeout=120) as stranger:
            # a new browser gets its own cookie: it has no memory, so not this round either
            stranger.get("/me", headers={"X-GRC-Page": "1"})
            assert stranger.get("/learner/memory").status_code == 204
            assert stranger.get(f"/practice-rounds/{pid}").status_code == 404
            assert "grc_learner" in stranger.cookies and stranger.cookies["grc_learner"] != user.cookies["grc_learner"]
        assert user.delete("/learner/memory").status_code == 200
        assert user.get("/learner/memory").status_code == 204          # nothing saved any more
        assert user.get(f"/practice-rounds/{pid}").status_code == 404
