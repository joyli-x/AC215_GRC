"""Exercise public HTTP contracts, durable memory, retry behavior and ownership."""
import hashlib
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

import main
import practice
from learner_memory import DIMENSIONS
from learner_store import Conflict, LearnerStore


def assessment(score, phrase="I shipped the service."):
    scores = dict.fromkeys(DIMENSIONS, score)
    scores["specificity"] = max(1, score - 1)
    return {"evaluation": {"scores": scores, "strengths": ["Explained the action."],
                           "content_feedback": ["Give a concrete result."], "evidence": [
                               {"dimension": "specificity", "quote": phrase},
                               {"dimension": "evidence", "quote": "fabricated quotation"}]}}


@pytest.fixture
def setup(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "SESSIONS_DIR", tmp_path)
    monkeypatch.setattr(main, "SESSIONS_BUCKET", "")
    monkeypatch.setattr(main, "MOCK", False)
    seen = []
    scores = {"q1": 4, "q2": 2, "q3": 3, "q4": 5, "q5": 4}

    async def service(name, url, payload):
        seen.append((url, payload))
        if url.endswith("/select"):
            excluded = payload.get("exclude_question_ids", [])
            ids = [i for i in range(1, 40) if f"q{i}" not in excluded][:payload.get("num_questions", 4)]
            return {"questions": [{"question_id": f"q{i}", "question_text": f"Question {i}",
                                   "source_url": "https://example.org/questions"} for i in ids],
                    "candidate_profile": {"role_families": ["backend_engineer"], "resume_anchors": []},
                    "bank_version": {"version": "test"}}
        if url.endswith("/similar"):
            return {"question": {"question_id": "q5", "question_text": "Another related event?",
                                  "source_url": "https://example.org/questions"},
                    "instruction": "Describe one concrete event.", "warnings": []}
        if url.endswith("/evaluate"):
            return assessment(scores[payload["question_id"]], payload["answer_text"])
        if name == "audio":
            return {"transcript": "I shipped the service.", "metrics": {}}
        return {"windows": []}

    monkeypatch.setattr(main, "post_json", service)
    return TestClient(main.app), seen


def create(client):
    r = client.post("/practice-rounds", json={"resume_text": "Built an API", "job_description": "Backend engineer"})
    assert r.status_code == 200, r.text
    return r.json()["practice_id"]


def answer(client, pid, qid, attempt_id=None, text="I shipped the service."):
    return client.post(f"/practice-rounds/{pid}/answers", json={"question_id": qid, "answer_text": text,
                       "attempt_id": attempt_id or qid})


def complete(client, pid):
    for i in range(1, 5):
        response = answer(client, pid, f"q{i}")
        assert response.status_code == 200, response.text


def test_four_answers_followup_retry_and_durable_memory(setup):
    client, seen = setup
    pid = create(client)
    cookie = client.cookies[practice.COOKIE]
    complete(client, pid)
    response = client.post(f"/practice-rounds/{pid}/followup")
    assert response.status_code == 200, response.text
    exercise = response.json()
    assert exercise["source_question_id"] == "q2"
    assert exercise["exercise"] == {"kind": "content", "area": "specificity",
        "instruction": "Describe one concrete event.", "goal": {"metric": "content.scores.specificity", "op": ">=", "target": 2}, "baseline": 1}
    assert client.post(f"/practice-rounds/{pid}/followup").json() == exercise
    assert sum(url.endswith("/similar") for url, _ in seen) == 1
    retry = answer(client, pid, "q5", "retry").json()
    assert retry["comparison"]["delta"] == 2
    assert retry["progress"] == {"answered": 4, "total": 4}
    reopened = TestClient(main.app)
    reopened.cookies.set(practice.COOKIE, cookie)
    memory = reopened.get("/learner/memory").json()
    assert memory["profile"]["resume_text"] == "Built an API"
    assert memory["candidate_profile"]["role_families"] == ["backend_engineer"]
    assert memory["coaching_memory"]["attempt_count"] == 5
    assert memory["coaching_memory"]["recurring_weaknesses"][0]["dimension"] == "specificity"
    assert all(len(x["evidence"]) == 1 for x in memory["coaching_memory"]["recent_observations"])
    assert reopened.get(f"/practice-rounds/{pid}").json()["followup"] == exercise


def test_idempotency_and_original_baseline(setup):
    client, seen = setup
    pid = create(client)
    assert client.post(f"/practice-rounds/{pid}/followup").status_code == 409
    first = answer(client, pid, "q1")
    assert first.status_code == 200
    calls = len(seen)
    assert answer(client, pid, "q1").json()["evaluation"] == first.json()["evaluation"]
    assert len(seen) == calls
    assert client.get("/learner/memory").json()["coaching_memory"]["attempt_count"] == 1
    assert answer(client, pid, "q1", text="Different answer").status_code == 409
    assert answer(client, pid, "q2", "q1").status_code == 409
    assert answer(client, pid, "outside").status_code == 422


def test_user_isolation_and_memory_deletion(setup):
    client, _ = setup
    pid = create(client)
    stolen = client.cookies[practice.COOKIE]
    other = TestClient(main.app)
    assert other.get("/learner/memory").status_code == 401
    create(other)
    assert other.get(f"/practice-rounds/{pid}").status_code == 404
    assert answer(other, pid, "q1").status_code == 404
    assert other.post(f"/practice-rounds/{pid}/followup").status_code == 404
    assert client.delete("/learner/memory").status_code == 200
    assert client.get("/learner/memory").status_code == 401
    client.cookies.set(practice.COOKIE, stolen)
    assert client.get("/learner/memory").status_code == 404
    assert client.post("/practice-rounds", json={}).status_code == 409


def test_revision_profile_edit_and_selection_memory(setup):
    client, seen = setup
    pid = create(client)
    complete(client, pid)
    memory = client.get("/learner/memory").json()
    assert client.put("/learner/memory", json={"job_description": "New job"}).status_code == 409
    response = client.put("/learner/memory", json={"job_description": "New job", "revision": memory["revision"]})
    assert response.status_code == 200 and response.json()["candidate_profile"] is None
    assert client.put("/learner/memory", json={"resume_text": "Stale update", "revision": memory["revision"]}).status_code == 409
    assert client.post("/practice-rounds", json={}).status_code == 200
    sent = next(body for url, body in reversed(seen) if url.endswith("/select"))
    assert sent["job_description"] == "New job"
    assert set(sent["exclude_question_ids"]) == {"q1", "q2", "q3", "q4"}
    assert sent["memory_context"]["recurring_weaknesses"] == ["specificity"]


@pytest.mark.parametrize("body", [{"resume_text": " "}, {"company_specific": True}, {"unknown": "x"},
                                  {"revision": True}, {"resume_text": 123}])
def test_profile_validation(setup, body):
    client, _ = setup
    assert client.put("/learner/memory", json=body).status_code == 422


def test_cookie_and_saved_profile_reuse(setup):
    client, _ = setup
    r = client.put("/learner/memory", json={"resume_text": "API", "job_description": "Backend"})
    assert r.status_code == 200 and "HttpOnly" in r.headers["set-cookie"]
    assert client.post("/practice-rounds", json={}).status_code == 200
    assert client.post("/practice-rounds", json={"num_questions": True}).status_code == 422


def test_invalid_or_unavailable_grading_cannot_complete_round(setup, monkeypatch):
    client, _ = setup
    pid = create(client)

    async def invalid(*args):
        return {"evaluation": {"scores": {"relevance": True}}}
    monkeypatch.setattr(main, "post_json", invalid)
    assert answer(client, pid, "q1").status_code == 502
    assert client.get(f"/practice-rounds/{pid}").json()["progress"]["answered"] == 0

    async def offline(*args):
        raise main.ServiceError("rag", "offline")
    monkeypatch.setattr(main, "post_json", offline)
    assert answer(client, pid, "q1").status_code == 502
    assert client.get("/learner/memory").json()["coaching_memory"]["attempt_count"] == 0


def test_no_matching_question_is_explicit_422(setup, monkeypatch):
    client, _ = setup
    pid = create(client)
    complete(client, pid)

    async def exhausted(*args):
        raise main.ServiceError("rag", "HTTP 422", 422, {"reason": "no_related_question"})
    monkeypatch.setattr(main, "post_json", exhausted)
    assert client.post(f"/practice-rounds/{pid}/followup").status_code == 422


def test_tracked_video_uses_canonical_question_and_updates_memory(setup):
    client, seen = setup
    pid = create(client)
    data = {"practice_id": pid, "question_id": "q2", "question_text": "Client tampering", "attempt_id": "video"}
    files = {"video": ("answer.webm", b"recording")}
    response = client.post("/analyze", data=data, files=files)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["question"]["question_text"] == "Question 2"
    assert body["practice"]["memory_updated"] is True
    sent = next(payload for url, payload in seen if url.endswith("/evaluate"))
    assert "memory_context" in sent
    calls = len(seen)
    assert client.post("/analyze", data=data, files=files).json() == body
    assert len(seen) == calls
    assert client.post("/analyze", data=data, files={"video": ("answer.webm", b"changed")}).status_code == 409


def test_silent_video_is_not_a_zero_score(setup, monkeypatch):
    client, seen = setup
    pid = create(client)
    original = main.post_json

    async def silent(service, url, payload):
        return {"transcript": "", "metrics": {}} if service == "audio" else await original(service, url, payload)
    monkeypatch.setattr(main, "post_json", silent)
    r = client.post("/analyze", data={"practice_id": pid, "question_id": "q1", "attempt_id": "silence"},
                    files={"video": ("answer.webm", b"recording")})
    assert r.status_code == 200 and r.json()["grading"]["reason"] == "no_speech"
    assert r.json()["practice"]["memory_updated"] is False
    assert not any(url.endswith("/evaluate") for url, _ in seen)
    assert client.get(f"/practice-rounds/{pid}").json()["progress"]["answered"] == 0


def test_local_store_serializes_concurrent_updates_and_hides_token(tmp_path):
    token = "a" * 43
    storage = LearnerStore(tmp_path)
    storage.mutate(token, lambda doc: doc.update(counter=0), create=True)

    def increment(_):
        storage.mutate(token, lambda doc: doc.update(counter=doc["counter"] + 1))
    with ThreadPoolExecutor(max_workers=8) as workers:
        list(workers.map(increment, range(30)))
    assert storage.read(token)["counter"] == 30
    assert (tmp_path / (hashlib.sha256(token.encode()).hexdigest() + ".json")).exists()
    assert not (tmp_path / (token + ".json")).exists()
    with pytest.raises(ValueError):
        storage.read("../escape")


class FakeBlob:
    def __init__(self, bucket, key):
        self.bucket, self.key, self.generation = bucket, key, None

    def reload(self):
        from google.api_core.exceptions import NotFound
        if self.key not in self.bucket.rows:
            raise NotFound("missing")
        self.generation = self.bucket.rows[self.key][0]

    def download_as_bytes(self, if_generation_match=None):
        from google.api_core.exceptions import NotFound, PreconditionFailed
        if self.key not in self.bucket.rows:
            raise NotFound("missing")
        generation, raw = self.bucket.rows[self.key]
        if if_generation_match is not None and generation != if_generation_match:
            raise PreconditionFailed("changed")
        return raw

    def upload_from_string(self, text, content_type, if_generation_match):
        from google.api_core.exceptions import PreconditionFailed
        current = self.bucket.rows.get(self.key, (0, b""))[0]
        if self.bucket.conflicts:
            self.bucket.conflicts -= 1
            raise PreconditionFailed("race")
        if current != if_generation_match:
            raise PreconditionFailed("changed")
        self.bucket.rows[self.key] = (current + 1, text.encode())


class FakeBucket:
    def __init__(self):
        self.rows, self.conflicts = {}, 0

    def blob(self, key):
        return FakeBlob(self, key)


def test_gcs_generation_retry_and_tombstone(tmp_path):
    bucket = FakeBucket()
    storage = LearnerStore(tmp_path, bucket)
    token = "b" * 43
    assert storage.read(token) is None
    bucket.conflicts = 1
    document = storage.mutate(token, lambda doc: doc["profile"].update(resume_text="API"), create=True)
    assert document["revision"] == 1
    assert storage.read(token)["profile"]["resume_text"] == "API"
    storage.delete(token)
    assert storage.read(token)["deleted"] is True
    assert "profile" not in storage.read(token)
    bucket.conflicts = 9
    with pytest.raises(Conflict):
        storage.mutate(token, lambda doc: None)
    assert not list(tmp_path.iterdir())


def test_deleted_memory_is_not_resurrected_by_inflight_grading(setup, monkeypatch):
    client, _ = setup
    pid = create(client)
    token = client.cookies[practice.COOKIE]

    async def deleted_while_grading(*args):
        practice.store(main).delete(token)
        return assessment(3)
    monkeypatch.setattr(main, "post_json", deleted_while_grading)
    assert answer(client, pid, "q1").status_code == 409
    assert practice.store(main).read(token)["deleted"] is True


def test_legacy_upload_cannot_overwrite_a_tracked_session(setup):
    client, _ = setup
    pid = create(client)
    sid = answer(client, pid, "q1").json()["session_id"]
    stranger = TestClient(main.app)
    response = stranger.post("/analyze", data={"session_id": sid}, files={"video": ("clip.webm", b"overwrite")})
    assert response.status_code == 422


def test_equal_means_use_original_order_and_original_grades_stay_fixed(setup, monkeypatch):
    client, _ = setup
    pid = create(client)
    original = main.post_json

    async def tied(service, url, payload):
        if url.endswith("/evaluate"):
            return assessment(3 if payload["question_id"] in {"q1", "q2"} else 4, payload["answer_text"])
        return await original(service, url, payload)
    monkeypatch.setattr(main, "post_json", tied)
    # Completion order differs from original selection order.
    for qid in ("q2", "q4", "q3", "q1"):
        assert answer(client, pid, qid).status_code == 200

    async def poor_retry(service, url, payload):
        if url.endswith("/evaluate"):
            return assessment(1, payload["answer_text"])
        return await original(service, url, payload)
    monkeypatch.setattr(main, "post_json", poor_retry)
    assert answer(client, pid, "q4", "later-attempt").status_code == 200
    followup = client.post(f"/practice-rounds/{pid}/followup").json()
    assert followup["source_question_id"] == "q1"
    assert client.get("/learner/memory").json()["coaching_memory"]["attempt_count"] == 5


def test_profile_edit_during_selection_does_not_restore_old_extracted_profile(setup, monkeypatch):
    client, _ = setup
    create(client)
    token = client.cookies[practice.COOKIE]
    original = main.post_json

    async def edit_during_selection(service, url, payload):
        if url.endswith("/select"):
            practice.store(main).mutate(token, lambda doc: doc["profile"].update(resume_text="New resume"))
        return await original(service, url, payload)
    monkeypatch.setattr(main, "post_json", edit_during_selection)
    assert client.post("/practice-rounds", json={}).status_code == 409
    assert client.get("/learner/memory").json()["profile"]["resume_text"] == "New resume"
