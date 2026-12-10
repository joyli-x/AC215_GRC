"""Exercise public HTTP contracts, durable memory, retry behavior and ownership."""
import asyncio
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

import main
from conftest import page_client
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
    return page_client(), seen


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
    reopened = page_client()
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
    token = client.cookies[practice.COOKIE]
    other = page_client()
    assert other.get("/learner/memory").status_code == 204          # nothing saved for that browser
    create(other)
    assert other.get(f"/practice-rounds/{pid}").status_code == 404
    assert answer(other, pid, "q1").status_code == 404
    assert other.post(f"/practice-rounds/{pid}/followup").status_code == 404
    assert client.delete("/learner/memory").status_code == 200
    # the browser keeps its identity: memory is gone, the round with it, and it can start over
    assert client.cookies[practice.COOKIE] == token
    assert client.get("/learner/memory").status_code == 204
    assert client.get(f"/practice-rounds/{pid}").status_code == 404
    assert client.post("/practice-rounds", json={}).status_code == 422   # nothing saved to reuse
    fresh = create(client)
    assert fresh != pid and client.get("/learner/memory").json()["coaching_memory"]["attempt_count"] == 0


def test_one_identity_for_practice_memory_and_history(setup):
    """The TF's report: practice memory (cookie) and history (X-Client-ID) were two identities.
    Now a round answer sent through /analyze is in this browser's history, and deleting practice
    memory leaves that history alone."""
    client, _ = setup
    pid = create(client)
    r = client.post("/analyze", files={"video": ("a.webm", b"video")}, data={"practice_id": pid, "question_id": "q1",
                                                                              "attempt_id": "a1"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["practice"]["memory_updated"] is True and body["history"]["saved"] is True
    assert [s["session_id"] for s in client.get("/sessions").json()["sessions"]] == [body["session_id"]]
    assert main.session_owner(body["session_id"]) == main.user_hash(client.cookies[practice.COOKIE])   # owner.json
    assert client.get("/learner/memory").json()["coaching_memory"]["attempt_count"] == 1
    assert client.delete("/learner/memory").status_code == 200
    assert [s["session_id"] for s in client.get("/sessions").json()["sessions"]] == [body["session_id"]]
    assert page_client().get("/sessions").json() == {"sessions": [], "total": 0}


def test_graded_answer_without_a_stored_result_is_not_a_dead_end(setup):
    client, _ = setup
    pid = create(client)
    form = {"practice_id": pid, "question_id": "q1", "attempt_id": "a1"}
    first = client.post("/analyze", files={"video": ("a.webm", b"video")}, data=form).json()
    (main.SESSIONS_DIR / first["session_id"] / "result.json").unlink()     # e.g. the instance stopped
    again = client.post("/analyze", files={"video": ("a.webm", b"video")}, data=form)
    assert again.status_code == 200, again.text
    assert again.json()["evaluation"] == first["evaluation"] and again.json()["status"] == "partial"


def test_rag_error_reaches_the_page_as_a_sentence(setup, monkeypatch):
    client, _ = setup

    async def no_match(service, url, payload):
        raise main.ServiceError("rag", "HTTP 422", 422, {"error": "Not enough matching questions", "candidate_profile": {}})
    monkeypatch.setattr(main, "post_json", no_match)
    r = client.post("/practice-rounds", json={"resume_text": "x", "job_description": "y"})
    # a sentence the page can show, marked as the question service's, so the page falls back to /questions
    assert r.status_code == 422 and r.json()["detail"] == {"message": "Not enough matching questions", "rag": 422}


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

    def download_as_bytes(self, if_generation_match=None, end=None):
        from google.api_core.exceptions import NotFound, PreconditionFailed
        if self.key not in self.bucket.rows:
            raise NotFound("missing")
        generation, raw = self.bucket.rows[self.key]
        if if_generation_match is not None and generation != if_generation_match:
            raise PreconditionFailed("changed")
        if self.generation is not None:   # like GCS: a reloaded handle reads the generation it saw
            raw = self.bucket.history[(self.key, self.generation)]
        return raw if end is None else raw[:end + 1]

    def upload_from_string(self, text, content_type, if_generation_match):
        from google.api_core.exceptions import PreconditionFailed
        current = self.bucket.rows.get(self.key, (0, b""))[0]
        if self.bucket.conflicts:
            self.bucket.conflicts -= 1
            raise PreconditionFailed("race")
        if current != if_generation_match:
            raise PreconditionFailed("changed")
        self.bucket.rows[self.key] = (current + 1, text.encode())
        self.bucket.history[(self.key, current + 1)] = text.encode()
        if self.bucket.lost:              # committed, but the response was lost: the retry sees 412
            self.bucket.lost -= 1
            raise PreconditionFailed("committed by the first try")


class FakeBucket:
    def __init__(self):
        self.rows, self.conflicts, self.lost, self.history = {}, 0, 0, {}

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
    assert storage.read(token)["revision"] == 2               # tombstones keep counting up
    bucket.conflicts = 9
    with pytest.raises(Conflict):
        storage.mutate(token, lambda doc: None)
    assert not list(tmp_path.iterdir())


def test_gcs_write_that_committed_is_not_applied_twice(tmp_path):
    """Audit: a conditional write that committed but lost its response was re-applied (counter +2)."""
    bucket = FakeBucket()
    storage = LearnerStore(tmp_path, bucket)
    token = "c" * 43
    storage.mutate(token, lambda doc: doc.update(counter=0), create=True)
    bucket.lost = 1
    document = storage.mutate(token, lambda doc: doc.update(counter=doc["counter"] + 1))
    assert document["counter"] == 1 and storage.read(token)["counter"] == 1


def test_round_selection_in_flight_when_memory_is_deleted_is_refused(setup, monkeypatch):
    """A selection that started before "Delete practice memory" must not recreate the deleted résumé."""
    client, _ = setup
    create(client)
    token = client.cookies[practice.COOKIE]
    original = main.post_json

    async def delete_during_selection(service, url, payload):
        if url.endswith("/select"):
            practice.store(main).delete(token)
        return await original(service, url, payload)
    monkeypatch.setattr(main, "post_json", delete_during_selection)
    revision = client.get("/learner/memory").json()["revision"]
    r = client.post("/practice-rounds", json={"resume_text": "Built a queue", "job_description": "Backend",
                                              "revision": revision})
    assert r.status_code == 409, r.text
    assert practice.store(main).read(token)["deleted"] is True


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
    stranger = page_client()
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


def test_practice_memory_needs_cookies(setup, tmp_path):
    """Cookies off: a résumé or round would be saved for an identity nobody holds, so it is refused."""
    for method, path, body in (("put", "/learner/memory", {"resume_text": "Built an API"}),
                               ("post", "/practice-rounds", {"resume_text": "Built an API", "job_description": "Backend"})):
        r = getattr(TestClient(main.app), method)(path, json=body)
        assert r.status_code == 403 and "Cookies are off" in r.json()["detail"]
    assert not (tmp_path / "_learners").exists()


def test_a_round_answer_ignores_a_typed_session_id(setup, tmp_path):
    """The round makes the answer's id: it is owned (owner.json) and cleaned up like a generated one."""
    client, _ = setup
    pid = create(client)
    r = client.post("/analyze", files={"video": ("a.webm", b"video")},
                    data={"practice_id": pid, "question_id": "q1", "attempt_id": "a2", "session_id": "typed"})
    sid = r.json()["session_id"]
    assert r.status_code == 200 and sid != "typed" and not (tmp_path / "typed").exists()
    assert main.session_owner(sid) == main.user_hash(client.cookies[practice.COOKIE])


def test_a_failed_retry_keeps_the_first_runs_files(setup, tmp_path, monkeypatch):
    """A round answer re-sent under the same attempt_id (Cancel, then Analyze) reuses the folder: if the second
    run fails, it must not delete what the first run saved."""
    client, _ = setup
    pid = create(client)
    form = {"practice_id": pid, "question_id": "q1", "attempt_id": "same"}

    async def grading_down(service, url, payload):          # the grade never reaches memory: no "existing"
        if service == "rag":
            raise main.ServiceError("rag", "unreachable")
        return {"transcript": "I shipped the service.", "metrics": {}} if service == "audio" else {"windows": []}
    monkeypatch.setattr(main, "post_json", grading_down)
    first = client.post("/analyze", files={"video": ("a.webm", b"video")}, data=form).json()
    assert first["history"]["saved"] is True

    async def all_down(service, url, payload):
        raise main.ServiceError(service, "unreachable")
    monkeypatch.setattr(main, "post_json", all_down)
    assert client.post("/analyze", files={"video": ("a.webm", b"video")}, data=form).status_code == 502
    assert sorted(p.name for p in (tmp_path / first["session_id"]).iterdir()) == ["owner.json", "result.json"]
    assert client.get(f"/sessions/{first['session_id']}").json()["result"] is not None


def test_a_refused_text_answer_claims_nothing(setup, monkeypatch):
    client, _ = setup
    pid = create(client)
    monkeypatch.setattr(main, "RATE_PER_BROWSER", 1)
    main._hits.clear()
    assert answer(client, pid, "q1", attempt_id="a1").status_code == 200
    claims = lambda: practice.store(main).read(client.cookies[practice.COOKIE]).get("answer_claims", {})
    before = dict(claims())
    for i in range(3):
        assert answer(client, pid, "q2", attempt_id=f"x{i}").status_code == 429
    assert claims() == before


def test_memory_writes_are_rate_limited(setup, monkeypatch):
    client, _ = setup
    monkeypatch.setattr(main, "RATE_PER_BROWSER", 100)
    revision = None
    for i in range(30):
        r = client.put("/learner/memory", json={"resume_text": f"v{i}", "revision": revision})
        assert r.status_code == 200, r.text
        revision = r.json()["revision"]
    assert client.put("/learner/memory", json={"resume_text": "again", "revision": revision}).status_code == 429


def test_memory_reads_have_their_own_budget(setup, monkeypatch):
    """Audit: GET /learner/memory, GET /practice-rounds/{id} and a stored follow-up each load the whole
    document (up to 4 MiB) with no limit, while history reads had one: a script could loop on them forever."""
    client, _ = setup
    pid = create(client)
    monkeypatch.setattr(practice, "MEMORY_READS_PER_BROWSER", 3)
    main._hits.clear()
    assert client.get("/learner/memory").status_code == 200
    assert client.get(f"/practice-rounds/{pid}").status_code == 200
    assert client.post(f"/practice-rounds/{pid}/followup").status_code == 409     # not all answered yet
    for call in (lambda: client.get("/learner/memory"), lambda: client.get(f"/practice-rounds/{pid}"),
                 lambda: client.post(f"/practice-rounds/{pid}/followup")):
        assert call().status_code == 429
    assert client.get("/sessions").status_code == 200                              # history keeps its own
    assert client.put("/learner/memory", json={"resume_text": "v2", "revision": None}).status_code in (200, 409)


def test_refused_and_resent_practice_requests_spend_the_memory_read_budget(setup, monkeypatch):
    """Audit: text answers and new rounds load the whole document before any refusal (unknown question, reused
    attempt, stale revision) or a re-sent graded answer, none of which reached a rate limit: a script could loop
    on them instead of the budgeted reads."""
    client, _ = setup
    pid = create(client)
    assert answer(client, pid, "q1", attempt_id="a1").status_code == 200
    reads = []
    real = practice.LearnerStore.read
    monkeypatch.setattr(practice.LearnerStore, "read", lambda self, *a, **k: reads.append(1) or real(self, *a, **k))
    monkeypatch.setattr(practice, "MEMORY_READS_PER_BROWSER", 3)
    main._hits.clear()
    assert answer(client, pid, "nope", attempt_id="b1").status_code == 422
    assert answer(client, pid, "q1", attempt_id="a1").status_code == 200                  # re-sent: no model time
    assert client.post("/practice-rounds", json={"resume_text": "x", "revision": 999}).status_code == 409
    before = len(reads)
    assert answer(client, pid, "nope", attempt_id="b2").status_code == 429
    assert answer(client, pid, "q1", attempt_id="a1").status_code == 429
    assert client.post("/practice-rounds", json={"resume_text": "x", "revision": 999}).status_code == 429
    assert len(reads) == before                                     # refused before the document is loaded


def test_a_memory_store_retry_deadline_still_returns_the_result(setup, monkeypatch):
    """GCS's retry deadline (RetryError) is not a GoogleAPICallError: it must not turn a finished
    analysis into a 500."""
    from google.api_core.exceptions import RetryError
    client, _ = setup
    pid = create(client)

    def deadline(*a, **k):
        raise RetryError("deadline exceeded", None)
    monkeypatch.setattr(practice, "record_answer", deadline)
    r = client.post("/analyze", data={"practice_id": pid, "question_id": "q1", "attempt_id": "deadline"},
                    files={"video": ("answer.webm", b"recording")})
    assert r.status_code == 200, r.text
    assert r.json()["practice"]["memory_updated"] is False and r.json()["history"]["saved"] is True


def test_a_write_landing_between_reload_and_download_is_read_again(tmp_path):
    """GCS: the reloaded blob reads the generation reload() saw. Another write in between makes that read
    fail (404 or 412): the update must read again, not treat the memory as missing."""
    from google.api_core.exceptions import NotFound, PreconditionFailed
    import json

    class Bucket:
        def __init__(self):
            self.objects, self.interfere = {}, 0          # name -> (generation, bytes)

        def blob(self, name):
            return Blob(self, name)

    class Blob:
        def __init__(self, bucket, name):
            self.bucket, self.name, self.generation = bucket, name, None

        def reload(self):
            if self.name not in self.bucket.objects:
                raise NotFound("missing")
            self.generation = self.bucket.objects[self.name][0]

        def download_as_bytes(self, if_generation_match=None, end=None):
            if self.bucket.interfere:                     # another request's write lands right now
                self.bucket.interfere -= 1
                generation, body = self.bucket.objects[self.name]
                document = json.loads(body)
                document["revision"] += 1
                self.bucket.objects[self.name] = (generation + 1, json.dumps(document).encode())
            if self.name not in self.bucket.objects:
                raise NotFound("missing")
            generation, body = self.bucket.objects[self.name]
            if self.generation is not None and self.generation != generation:
                raise NotFound("that generation is gone")
            if if_generation_match is not None and if_generation_match != generation:
                raise PreconditionFailed("changed")
            return body

        def upload_from_string(self, body, content_type=None, if_generation_match=None):
            live = self.bucket.objects.get(self.name, (0, None))[0]
            if if_generation_match is not None and if_generation_match != live:
                raise PreconditionFailed("changed")
            self.bucket.objects[self.name] = (live + 1, body.encode())

    bucket = Bucket()
    store = LearnerStore(tmp_path, bucket=bucket)
    token = "a" * 43
    store.mutate(token, lambda d: d.update(note="first"), create=True)
    bucket.interfere = 1
    document = store.mutate(token, lambda d: d.update(note="second"))
    assert document["note"] == "second" and document["revision"] == 3
    bucket.interfere = 1
    store.delete(token)                                    # no KeyError, no 500
    assert store.read(token)["deleted"] is True


def test_reading_a_round_lists_the_servers_answered_questions(setup):
    """An answer the page stopped waiting for (Cancel once sent, a 504, a reload) still counts: the page reads
    the server's record back, baseline first (a retry can't change it), the follow-up too."""
    client, _ = setup
    pid = create(client)
    assert client.get(f"/practice-rounds/{pid}").json()["answered"] == {}
    assert answer(client, pid, "q1", "first").status_code == 200
    assert answer(client, pid, "q1", "again").status_code == 200       # a retry of q1
    answered = client.get(f"/practice-rounds/{pid}").json()["answered"]
    assert list(answered) == ["q1"] and answered["q1"]["session_id"].endswith("_first")
    assert isinstance(answered["q1"]["mean"], float)
    complete(client, pid)
    client.post(f"/practice-rounds/{pid}/followup")
    assert answer(client, pid, "q5", "retry").status_code == 200
    answered = client.get(f"/practice-rounds/{pid}").json()["answered"]
    assert sorted(answered) == ["q1", "q2", "q3", "q4", "q5"] and answered["q5"]["session_id"].endswith("_retry")
    assert answered["q1"]["session_id"].endswith("_first")


def test_mock_mode_starts_no_round_so_answers_arent_refused_later(setup, monkeypatch):
    """Mock never grades: a round would refuse every answer. The page falls back to untracked questions."""
    client, seen = setup
    monkeypatch.setattr(main, "MOCK", True)
    r = client.post("/practice-rounds", json={"resume_text": "Built an API", "job_description": "Backend engineer"})
    assert r.status_code == 503 and "mock mode" in r.json()["detail"] and not seen


def test_a_resent_graded_answer_writes_nothing(setup, monkeypatch):
    """A re-send of a graded answer (a lost reply) costs no rate-limit budget, so it must cost no storage writes."""
    client, _ = setup
    pid = create(client)
    first = answer(client, pid, "q1", attempt_id="a1")
    assert first.status_code == 200
    read = lambda: practice.store(main).read(client.cookies[practice.COOKIE])
    revision = read()["revision"]
    monkeypatch.setattr(main, "RATE_PER_BROWSER", 1)
    main._hits.clear()
    for _ in range(5):
        again = answer(client, pid, "q1", attempt_id="a1")
        assert again.status_code == 200 and again.json()["evaluation"] == first.json()["evaluation"]
    assert read()["revision"] == revision
    assert answer(client, pid, "q1", attempt_id="a1", text="Something else.").status_code == 409


def test_gcs_write_that_committed_is_found_under_a_newer_write(tmp_path, monkeypatch):
    """Audit: ours committed, its reply was lost, and another write landed before the check read: the stored
    document was no longer byte-for-byte ours, so the change was applied twice (create_round answered 409)."""
    from google.api_core.exceptions import PreconditionFailed
    bucket = FakeBucket()
    storage = LearnerStore(tmp_path, bucket)
    token = "d" * 43
    storage.mutate(token, lambda doc: doc.update(counter=0), create=True)
    real, uploads = FakeBlob.upload_from_string, []

    def upload(self, text, content_type, if_generation_match):
        uploads.append(1)
        real(self, text, content_type, if_generation_match)
        if len(uploads) == 1:
            storage.mutate(token, lambda doc: doc.update(other=True))     # lands before our check read
            raise PreconditionFailed("committed by the first try")
    monkeypatch.setattr(FakeBlob, "upload_from_string", upload)
    document = storage.mutate(token, lambda doc: doc.update(counter=doc["counter"] + 1))
    assert document["counter"] == 1 and document["other"] is True
    assert storage.read(token)["counter"] == 1
    assert len(storage.read(token)["recent_writes"]) <= 16


def test_a_lost_reply_never_returns_a_delete_as_this_write(tmp_path, monkeypatch):
    """Audit: ours committed, its reply was lost, and another tab's delete landed before the check read. The
    tombstone listed our id, so it came back as our saved document (public_memory then raised: a 500)."""
    from google.api_core.exceptions import PreconditionFailed
    bucket = FakeBucket()
    storage = LearnerStore(tmp_path, bucket)
    token = "e" * 43
    storage.mutate(token, lambda doc: doc["profile"].update(resume_text="CV"), create=True)
    real, uploads = FakeBlob.upload_from_string, []

    def upload(self, text, content_type, if_generation_match):
        uploads.append(1)
        real(self, text, content_type, if_generation_match)
        if len(uploads) == 1:
            storage.delete(token)                                   # the other tab's delete lands first
            raise PreconditionFailed("committed by the first try")
    monkeypatch.setattr(FakeBlob, "upload_from_string", upload)
    document = storage.mutate(token, lambda doc: doc.update(mark=True))
    assert document.get("mark") is True                              # applied to what is there now, not skipped
    monkeypatch.setattr(FakeBlob, "upload_from_string", real)
    storage.delete(token)
    assert len(storage.read(token)["recent_writes"]) == 1            # a tombstone lists only its own write


def test_memory_documents_are_capped_and_an_oversized_one_can_still_be_deleted(setup, monkeypatch):
    """Audit: every round copied the résumé and JD into the document, and nothing capped it: one browser could grow
    it until ten concurrent reads ran an instance out of memory."""
    import learner_store
    client, _ = setup
    pid = create(client)
    read = lambda: practice.store(main).read(client.cookies[practice.COOKIE])
    assert "profile_snapshot" not in read()["rounds"][pid]
    monkeypatch.setattr(learner_store, "MAX_WRITE_BYTES", 3000)
    big = client.put("/learner/memory", json={"resume_text": "x" * 4000, "job_description": "Backend engineer",
                                               "revision": read()["revision"]})
    assert big.status_code == 413 and "too large" in big.json()["detail"]
    assert big.json()["reason"] == "memory_too_large"                     # the page tells it from a body too large
    monkeypatch.setattr(learner_store, "MAX_READ_BYTES", 100)            # one written before the cap
    assert client.get("/learner/memory").status_code == 413
    assert client.delete("/learner/memory").status_code == 200
    monkeypatch.setattr(learner_store, "MAX_READ_BYTES", 8 * 1024 * 1024)
    assert read()["deleted"] is True


def test_a_failed_run_never_wipes_a_practice_folder_another_run_still_uses(tmp_path, monkeypatch):
    """Audit: Cancel, then Analyze again sends the same attempt_id, so two runs share one folder. The run that made
    it failed and deleted everything in it: the other run's stored video (its analysis then read nothing) or its
    saved result (its history row then showed no result)."""
    monkeypatch.setattr(main, "SESSIONS_DIR", tmp_path)
    monkeypatch.setattr(main, "SESSIONS_BUCKET", "")
    sid = "p" + "a" * 24 + "_same"
    folder = tmp_path / sid
    folder.mkdir()
    (folder / "owner.json").write_text("{}")
    (folder / "raw-0000beef.webm").write_bytes(b"the other run's video")
    main.give_back(sid, made_folder=True, claimed=False)
    assert sorted(p.name for p in folder.iterdir()) == ["owner.json", "raw-0000beef.webm"]
    (folder / "raw-0000beef.webm").unlink()
    (folder / "result.json").write_text('{"by": "the other run"}')
    main.drop_own_result(sid, '{"by": "this run"}')                    # not ours any more: stays
    main.give_back(sid, made_folder=True, claimed=False)
    assert sorted(p.name for p in folder.iterdir()) == ["owner.json", "result.json"]
    main.drop_own_result(sid, '{"by": "the other run"}')               # ours: goes, and then the folder is free
    (folder / "visual_shadow.json").write_text("{}")
    main.give_back(sid, made_folder=True, claimed=False)
    assert not list(folder.iterdir())


def test_a_run_that_reused_a_practice_folder_keeps_the_result_another_run_saved(tmp_path, monkeypatch):
    """Audit: run B reused run A's folder (same attempt_id) and saved its result; its history row then failed. While
    B waited, A saved its own result and row. B deleted result.json without checking whose it was."""
    monkeypatch.setattr(main, "SESSIONS_DIR", tmp_path)
    monkeypatch.setattr(main, "SESSIONS_BUCKET", "")
    sid = "p" + "b" * 24 + "_same"
    (tmp_path / sid).mkdir()
    (tmp_path / sid / "owner.json").write_text(json.dumps({"user_hash": "u1"}))

    async def remember(result, user, parent):             # B's row fails; meanwhile A writes its result
        (tmp_path / sid / "result.json").write_text('{"by": "run A"}')
        result["history"] = {"saved": False, "reason": "history_unavailable"}
    monkeypatch.setattr(main, "remember", remember)
    asyncio.run(main.keep_answer({"session_id": sid, "by": "run B"}, "u1", "", made_folder=False, fresh=False, claimed=False))
    assert (tmp_path / sid / "result.json").read_text() == '{"by": "run A"}'

    async def remember_alone(result, user, parent):        # nobody else wrote: B's own result goes
        result["history"] = {"saved": False, "reason": "history_unavailable"}
    monkeypatch.setattr(main, "remember", remember_alone)
    asyncio.run(main.keep_answer({"session_id": sid, "by": "run B"}, "u1", "", made_folder=False, fresh=False, claimed=False))
    assert not (tmp_path / sid / "result.json").exists() and (tmp_path / sid / "owner.json").exists()


def test_a_round_picked_from_a_memory_deleted_and_saved_again_meanwhile_is_refused(setup, monkeypatch):
    """Audit: a round request with no profile fields read memory, then the user deleted it and saved the same
    résumé and JD again while RAG picked questions; the round, picked against the deleted history, went into the
    fresh memory. Each memory has its own id now: work begun on another one gets 409."""
    client, _ = setup
    create(client)
    token = client.cookies[practice.COOKIE]
    real = main.post_json

    async def delete_and_save_again(name, url, payload):
        if url.endswith("/select"):
            st = practice.store(main)
            st.delete(token)
            practice.mutate(main, token, lambda d: d["profile"].update(
                {"resume_text": "Built an API", "job_description": "Backend engineer"}),
                create=True, revive_from=practice.tombstone_revision(st.read(token)))
        return await real(name, url, payload)
    monkeypatch.setattr(main, "post_json", delete_and_save_again)
    r = client.post("/practice-rounds", json={})
    assert r.status_code == 409, r.text
    assert practice.store(main).read(token)["rounds"] == {}


def test_a_result_saved_between_the_compare_and_the_delete_stays(monkeypatch):
    """Audit: on GCS the run read result.json, found its own text, then deleted by name. Another run of the same
    attempt that saved its result in between lost it. The delete now names the generation that was compared."""
    from google.api_core.exceptions import PreconditionFailed
    key = "sessions/p_same/result.json"
    rows = {key: (1, b'{"by": "this run"}')}

    class Blob:
        def __init__(self, generation):
            self.generation = generation

        def download_as_bytes(self, if_generation_match=None):
            if rows[key][0] != if_generation_match:
                raise PreconditionFailed("changed")
            body = rows[key][1]
            rows[key] = (2, b'{"by": "the other run"}')     # the other run saves right after this read
            return body

        def delete(self, if_generation_match=None):
            if rows[key][0] != if_generation_match:
                raise PreconditionFailed("changed")
            del rows[key]

    class Bucket:
        def get_blob(self, name):
            return Blob(rows[name][0]) if name in rows else None

        def blob(self, name):
            raise AssertionError("an unconditional handle would delete whatever is there")

    monkeypatch.setattr(main, "SESSIONS_BUCKET", "b")
    monkeypatch.setattr(main, "_bucket", lambda: Bucket())
    monkeypatch.setattr(main, "store_delete_quietly", lambda *a: (_ for _ in ()).throw(AssertionError("unconditional")))
    main.drop_own_result("p_same", '{"by": "this run"}')
    assert rows[key] == (2, b'{"by": "the other run"}')
    rows[key] = (3, b'{"by": "this run"}')
    Blob.download_as_bytes = lambda self, if_generation_match=None: rows[key][1]
    main.drop_own_result("p_same", '{"by": "this run"}')     # nobody else wrote: ours goes
    assert key not in rows
