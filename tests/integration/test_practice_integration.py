"""Real gateway HTTP and persistence; downstream services run with MOCK=1 in CI."""
import uuid

import pytest

pytestmark = pytest.mark.integration


def test_tracked_answer_and_memory_contract(api):
    api.cookies.clear()
    api.get("/me", headers={"X-GRC-Page": "1"})   # a new browser opening the page
    r = api.post("/practice-rounds", json={"resume_text": "Built reliable Python APIs.",
                                         "job_description": "Backend engineer for distributed systems."})
    assert r.status_code == 200, r.text
    selected = r.json()
    assert len(selected["questions"]) == 4 and selected["data_persisted"] is True
    pid, question = selected["practice_id"], selected["questions"][0]
    answer = api.post(f"/practice-rounds/{pid}/answers", json={"question_id": question["question_id"],
        "answer_text": "I built the API and monitored its rollout.", "attempt_id": uuid.uuid4().hex})
    assert answer.status_code == 200, answer.text
    assert answer.json()["progress"] == {"answered": 1, "total": 4}
    memory = api.get("/learner/memory").json()
    assert memory["profile"]["resume_text"] == "Built reliable Python APIs."
    assert memory["coaching_memory"]["attempt_count"] == 1
    assert api.post(f"/practice-rounds/{pid}/followup").status_code == 409
    assert api.delete("/learner/memory").status_code == 200
