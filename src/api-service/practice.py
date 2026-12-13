"""Opt-in learner memory and practice rounds, kept per browser identity (identity.py).

Deleting memory keeps the browser's identity (its saved answers are a separate store, see
sessions_db.py) and leaves a tombstone, so a grading call already in flight can't recreate the
deleted memory; the next round or profile save the user starts begins a fresh document.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
import uuid

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

import identity as browser
from learner_memory import DIMENSIONS, baseline_attempts, context, public_memory, valid_scores, weakest
from learner_store import Conflict, LearnerStore, TooLarge, empty_document, now

COOKIE = browser.COOKIE
# Reads load the whole document (up to 4 MiB), so like history reads they have a budget of their own: far above
# what the page asks for, but a script can't loop on them forever. Every route that loads it is charged (GET memory,
# GET round, follow-up, text answer, new round), whatever it answers.
MEMORY_READS_PER_BROWSER = 300
MEMORY_READS_PER_INSTANCE = 3000
ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class ProfileInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    resume_text: str | None = Field(default=None, max_length=18000)
    job_description: str | None = Field(default=None, max_length=18000)
    company_specific: bool | None = None
    company: str | None = Field(default=None, max_length=50)
    revision: int | None = Field(default=None, ge=0)


class RoundInput(ProfileInput):
    num_questions: int = Field(default=4, ge=1, le=6)


class AnswerInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    question_id: str = Field(min_length=1, max_length=100)
    answer_text: str = Field(min_length=1, max_length=18000)
    attempt_id: str = Field(default_factory=lambda: uuid.uuid4().hex, pattern=r"^[A-Za-z0-9_-]{1,32}$")


def store(gateway):
    """Résumés and job descriptions live in their own bucket when LEARNERS_BUCKET is set, out of
    reach of the audio and visual services (which only need the sessions bucket)."""
    if getattr(gateway, "LEARNERS_BUCKET", ""):
        return LearnerStore(gateway.SESSIONS_DIR / "_learners", gateway.storage_client().bucket(gateway.LEARNERS_BUCKET))
    return LearnerStore(gateway.SESSIONS_DIR / "_learners", gateway._bucket() if gateway.SESSIONS_BUCKET else None)


def identity(request, *, create=False):
    """This browser's token: the one identity every per-user store uses (identity.py)."""
    return browser.token(request)


def document_for(gateway, token):
    document = store(gateway).read(token)
    if not document or document.get("deleted"):
        raise HTTPException(404, "Learner memory does not exist")
    return document


def tombstone_revision(document):
    """The revision of a deleted memory the caller may start over from, else None."""
    return document["revision"] if document and document.get("deleted") else None


def mutate(gateway, token, change, *, create=False, revive_from=None):
    """Apply `change`. A deleted (tombstoned) document refuses changes with 409, except when the
    caller read exactly that tombstone before (revive_from): a new round or profile the user asked
    for after deleting starts a fresh document. Work begun before the deletion still gets 409."""
    def guarded(document):
        if document.get("deleted"):
            if revive_from is None or document.get("revision") != revive_from:
                raise HTTPException(409, "Practice memory was deleted while this request was running; start again")
            fresh = empty_document()
            fresh["revision"] = document["revision"]
            document.clear()
            document.update(fresh)
        change(document)
    try:
        return store(gateway).mutate(token, guarded, create=create)
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(404, "Learner memory does not exist") from exc


def get_round(document, practice_id):
    if not ID.fullmatch(practice_id):
        raise HTTPException(422, "Invalid practice ID")
    practice = document["rounds"].get(practice_id)
    if practice is None:
        raise HTTPException(404, "Practice round does not exist for this learner")
    return practice


def profile_changes(body):
    changes = body.model_dump(exclude_none=True, exclude={"revision", "num_questions"})
    for key in ("resume_text", "job_description"):
        if key in changes:
            changes[key] = changes[key].strip()
            if not changes[key]:
                raise HTTPException(422, f"{key} cannot be blank")
    if "company" in changes:
        changes["company"] = changes["company"].strip().lower()
    return changes


def validate_company(profile):
    if profile.get("company_specific") and profile.get("company") not in {"amazon", "google", "microsoft"}:
        raise HTTPException(422, "Choose amazon, google or microsoft for company practice")


def rag_message(payload) -> str:
    """interview-rag answers errors as {"error": "..."} (Flask) or {"detail": ...}: one sentence for the page."""
    for key in ("error", "detail", "message", "reason"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "The question service couldn't handle this request"


async def rag(gateway, endpoint, payload):
    try:
        return await gateway.post_json("rag", f"{gateway.RAG_URL}{endpoint}", payload)
    except gateway.ServiceError as exc:
        if exc.status_code in {400, 404, 422} and isinstance(exc.payload, dict):
            # "rag" tells the page this came from the question service (e.g. no questions left for this
            # role), so it can fall back to /questions; api-service's own 422s carry no marker.
            raise HTTPException(exc.status_code, {"message": rag_message(exc.payload),
                                                  "rag": exc.status_code}) from exc
        raise HTTPException(502, "RAG service unavailable; no practice result was recorded") from exc


def progress(document, practice):
    return {"answered": len(baseline_attempts(document, practice)), "total": len(practice["question_ids"])}


def prepare_answer(gateway, request, practice_id, question_id, attempt_id, digest, charge=None):
    """Claim attempt_id for this answer in memory. `charge` (the rate limit) runs first for a new attempt:
    a refused request writes nothing, so claims can't pile up past the budget."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", attempt_id):
        raise HTTPException(422, "attempt_id must contain 1–32 letters, digits, - or _")
    token = identity(request)
    document = document_for(gateway, token)
    practice = get_round(document, practice_id)
    questions = practice["questions"] + ([practice["followup"]["question"]] if practice.get("followup") else [])
    question = next((q for q in questions if q["question_id"] == question_id), None)
    if question is None:
        raise HTTPException(422, "Question does not belong to this practice round")
    # Namespace video/results paths by the credential digest; never accept a caller's shared storage path.
    session_id = "p" + hashlib.sha256(token.encode()).hexdigest()[:24] + "_" + attempt_id
    existing = document["attempts"].get(session_id)
    claim = {"practice_id": practice_id, "question_id": question_id, "answer_digest": digest}
    if existing:
        # A re-send of a graded answer (a lost reply): answered from the document already read, with no write.
        # It costs no rate-limit budget, so it must cost no storage writes either.
        if any(existing[k] != claim[k] for k in claim):
            raise HTTPException(409, "attempt_id was already used for a different answer")
        return {"token": token, "practice": practice, "question": question, "session_id": session_id,
                "answer_digest": digest, "memory_context": context(document), "existing": existing,
                "document": document}
    if charge:
        charge()

    def reserve(current):
        get_round(current, practice_id)
        claims = current.setdefault("answer_claims", {})
        previous = claims.get(session_id) or current["attempts"].get(session_id)
        if previous and any(previous[k] != claim[k] for k in claim):
            raise HTTPException(409, "attempt_id was already used for a different answer")
        claims.setdefault(session_id, claim)
    # Reserve before any model call or file write, including failed/silent attempts. This
    # prevents concurrent requests from overwriting a different upload under the same key.
    mutate(gateway, token, reserve)
    return {"token": token, "practice": practice, "question": question, "session_id": session_id,
            "answer_digest": digest, "memory_context": context(document), "existing": existing}


def answered_state(document, practice):
    """The server's record of each answered round question, {question_id: {session_id, mean}}: the first valid
    answer to each original question (the baseline a retry can't change) and to the follow-up. An answer the
    page stopped waiting for (Cancel once sent, a 504, a reload) still counts, so the page reads it back here."""
    first = {a["question_id"]: a for a in baseline_attempts(document, practice)}
    followup = practice.get("followup")
    if followup:
        qid = followup["question"]["question_id"]
        for attempt in document["attempts"].values():
            if attempt["practice_id"] == practice["practice_id"] and attempt["question_id"] == qid:
                first.setdefault(qid, attempt)
                break
    return {qid: {"session_id": a["session_id"],
                  "mean": round(sum(a["scores"].values()) / len(a["scores"]), 2) if a["scores"] else None}
            for qid, a in first.items()}


def record_answer(gateway, prepared, evaluation, answer_text):
    assessment = evaluation.get("evaluation", {})
    if not valid_scores(assessment):
        raise HTTPException(502, "RAG returned invalid scores; answer was not added to memory")
    # Only exact answer quotations become persistent evidence. Model prose stays labelled feedback.
    evidence = [{"dimension": e["dimension"], "quote": e["quote"][:500]}
                for e in assessment.get("evidence", []) if isinstance(e, dict)
                and e.get("dimension") in assessment["scores"] and isinstance(e.get("quote"), str)
                and e["quote"] and e["quote"] in answer_text][:20]
    attempt = {"session_id": prepared["session_id"], "practice_id": prepared["practice"]["practice_id"],
               "question_id": prepared["question"]["question_id"], "answer_digest": prepared["answer_digest"],
               "scores": assessment["scores"], "evidence": evidence, "created_at": now(),
               "uncertainty": assessment.get("uncertainty", []),
               "evaluation": evaluation}
    for key in ("strengths", "content_feedback"):
        attempt[key] = [v[:500] for v in assessment.get(key, []) if isinstance(v, str)][:10]

    def save(document):
        get_round(document, attempt["practice_id"])
        old = document["attempts"].get(attempt["session_id"])
        if old and any(old[k] != attempt[k] for k in ("practice_id", "question_id", "answer_digest")):
            raise HTTPException(409, "attempt_id was already used for a different answer")
        document["attempts"].setdefault(attempt["session_id"], attempt)
    # A re-send (prepare_answer found the attempt saved): the answer stands, so read it back, don't write.
    document = prepared["document"] if prepared.get("existing") else mutate(gateway, prepared["token"], save)
    saved = document["attempts"][attempt["session_id"]]
    practice = get_round(document, attempt["practice_id"])
    result = {"practice_id": practice["practice_id"], "session_id": attempt["session_id"],
              "evaluation": saved["evaluation"], "progress": progress(document, practice), "memory_updated": True}
    followup = practice.get("followup")
    if followup and attempt["question_id"] == followup["question"]["question_id"]:
        source = document["attempts"][followup["source_session_id"]]
        area = followup["exercise"]["area"]
        result["comparison"] = {"target_dimension": area, "baseline": source["scores"][area],
                                "current": saved["scores"][area],
                                "delta": saved["scores"][area] - source["scores"][area],
                                "notice": "Different questions: score changes are practice feedback, not a controlled measure of improvement."}
    return result


def install(app, gateway):
    def reading(request: Request):
        gateway.rate_limit(request, "memory-read", per_browser=MEMORY_READS_PER_BROWSER,
                           per_instance=MEMORY_READS_PER_INSTANCE)

    @app.get("/learner/memory", tags=["Learner memory"])
    def read_memory(request: Request):
        """This browser's practice memory, or 204 when it has none (never saved, or deleted)."""
        reading(request)
        try:
            return public_memory(document_for(gateway, identity(request)))
        except HTTPException as exc:
            if exc.status_code == 404:
                return Response(status_code=204)
            raise

    @app.put("/learner/memory", tags=["Learner memory"])
    def update_memory(body: ProfileInput, request: Request):
        changes = profile_changes(body)
        if not changes:
            raise HTTPException(422, "Provide resume_text, job_description or company settings")
        browser.require(request, "your résumé and job description")
        # Each browser keeps one document, but a script can make up cookies: the instance budget caps
        # how many it writes.
        gateway.rate_limit(request, "memory", per_browser=30, per_instance=300)
        token = identity(request)
        revive_from = tombstone_revision(store(gateway).read(token))

        def update(document):
            fresh_start = revive_from is not None and document["revision"] == revive_from
            if document["revision"] and not fresh_start and body.revision != document["revision"]:
                raise HTTPException(409, "Supply the latest memory revision before editing the profile")
            document["profile"].update(changes)
            if {"resume_text", "job_description"} & changes.keys():
                document.pop("candidate_profile", None)
            validate_company(document["profile"])
        document = mutate(gateway, token, update, create=True, revive_from=revive_from)
        return public_memory(document)

    @app.delete("/learner/memory", tags=["Learner memory"])
    def delete_memory(request: Request):
        """Delete résumé, job description, rounds and coaching history. The browser keeps its
        identity, so its saved answers (Progress) stay until "Delete my history"."""
        token = identity(request)
        try:
            document_for(gateway, token)
        except TooLarge:                  # there, but too large to load: deleting it is the way out
            pass
        try:
            store(gateway).delete(token)
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except KeyError:                  # deleted by another request since document_for read it
            raise HTTPException(404, "Learner memory does not exist")
        return {"deleted": True, "notice": "Résumé, job description, practice rounds and coaching history deleted. "
                                           "Saved answers stay in your history until you delete it."}

    @app.post("/practice-rounds", tags=["Practice rounds"])
    async def create_round(body: RoundInput, request: Request):
        # Mock mode never grades, so every answer to a round would be refused: no round (before any model call).
        # The page then offers untracked questions from POST /questions.
        if gateway.MOCK:
            raise HTTPException(503, gateway.MOCK_NO_ROUNDS)
        browser.require(request, "practice rounds")
        reading(request)                      # the document is loaded before any refusal below
        token = identity(request)
        document = await asyncio.to_thread(lambda: store(gateway).read(token))   # the client is built off the loop
        revive_from = tombstone_revision(document)
        if revive_from is not None:
            document = None                       # deleted earlier: this round starts a fresh memory
        profile = dict((document or {}).get("profile", {}))
        changes = profile_changes(body)
        # Profile edits require explicit revision; an unchanged saved profile is reusable without it.
        if document and changes and body.revision != document["revision"]:
            raise HTTPException(409, "Supply the latest memory revision before editing the profile")
        profile.update(changes)
        validate_company(profile)
        if not profile.get("resume_text") or not profile.get("job_description"):
            raise HTTPException(422, "Save or provide both resume_text and job_description")
        excluded = list(dict.fromkeys(a["question_id"] for a in (document or {}).get("attempts", {}).values()))
        # Every already assigned question is excluded, including unanswered and follow-up questions.
        for previous in (document or {}).get("rounds", {}).values():
            excluded.extend(previous["question_ids"])
            if previous.get("followup"):
                excluded.append(previous["followup"]["question"]["question_id"])
        excluded = list(dict.fromkeys(excluded))
        gateway.rate_limit(request)
        selection = await rag(gateway, "/v1/questions/select", {**profile, "num_questions": body.num_questions,
                              "exclude_question_ids": excluded, "memory_context": context(document) if document else {}})
        questions = selection.get("questions", [])
        if (len(questions) != body.num_questions or any(not isinstance(q, dict) or not q.get("question_id")
                or not q.get("question_text") for q in questions)
                or len({q["question_id"] for q in questions}) != body.num_questions
                or any(q["question_id"] in excluded for q in questions)
                or len({q["question_text"].strip().casefold() for q in questions}) != body.num_questions):
            raise HTTPException(502, "RAG returned an incomplete question set")
        practice_id = "r" + uuid.uuid4().hex
        practice = {"practice_id": practice_id, "created_at": now(), "questions": questions,
                    "question_ids": [q["question_id"] for q in questions], "candidate_profile": selection.get("candidate_profile", {}),
                    "bank_version": selection.get("bank_version"), "followup": None}

        def save(current):
            if document is not None and current.get("memory_id") != document.get("memory_id"):
                raise HTTPException(409, "Practice memory was deleted while selecting questions; start again")
            if document is None and current["revision"] != (revive_from or 0):
                raise HTTPException(409, "Learner state changed while selecting questions; retry selection")
            if document and current["profile"] != document["profile"]:
                raise HTTPException(409, "Profile changed while selecting questions; retry selection")
            if changes and document and current["revision"] != body.revision:
                raise HTTPException(409, "Memory changed while selecting questions; retry with its latest revision")
            assigned = {qid for previous in current["rounds"].values() for qid in previous["question_ids"]}
            assigned.update(previous["followup"]["question"]["question_id"] for previous in current["rounds"].values()
                            if previous.get("followup"))
            if assigned.intersection(practice["question_ids"]):
                raise HTTPException(409, "Another round assigned these questions; retry selection")
            if changes:
                current["profile"].update(changes)
            current["candidate_profile"] = selection.get("candidate_profile", {})
            current["rounds"][practice_id] = practice
        saved = await asyncio.to_thread(mutate, gateway, token, save, create=True, revive_from=revive_from)
        return {**selection, "practice_id": practice_id, "progress": {"answered": 0, "total": len(questions)},
                "memory_revision": saved["revision"], "data_persisted": True}

    @app.get("/practice-rounds/{practice_id}", tags=["Practice rounds"])
    def read_round(practice_id: str, request: Request):
        reading(request)
        document = document_for(gateway, identity(request))
        practice = get_round(document, practice_id)
        return {"practice_id": practice_id, "questions": practice["questions"], "progress": progress(document, practice),
                "followup": practice["followup"], "answered": answered_state(document, practice)}

    @app.post("/practice-rounds/{practice_id}/answers", tags=["Practice rounds"])
    async def text_answer(practice_id: str, body: AnswerInput, request: Request):
        if not body.answer_text.strip():
            raise HTTPException(422, "answer_text cannot be blank")
        reading(request)                      # a refused or re-sent answer loads the document too
        digest = hashlib.sha256(body.answer_text.encode()).hexdigest()
        prepared = await asyncio.to_thread(prepare_answer, gateway, request, practice_id, body.question_id,
                                           body.attempt_id, digest, lambda: gateway.rate_limit(request))
        if prepared["existing"]:
            return await asyncio.to_thread(record_answer, gateway, prepared, prepared["existing"]["evaluation"],
                                           body.answer_text)
        question = prepared["question"]
        company = question.get("company_context", {}).get("company")
        evaluation = await rag(gateway, "/v1/answers/evaluate", {
            "question_id": body.question_id, "answer_text": body.answer_text, "session_id": prepared["session_id"],
            "memory_context": prepared["memory_context"], "company_specific": bool(company), "company": company})
        return await asyncio.to_thread(record_answer, gateway, prepared, evaluation, body.answer_text)

    @app.post("/practice-rounds/{practice_id}/followup", tags=["Practice rounds"])
    async def followup(practice_id: str, request: Request):
        reading(request)
        token = identity(request)
        document = await asyncio.to_thread(document_for, gateway, token)
        practice = get_round(document, practice_id)
        if practice["followup"]:
            return practice["followup"]
        attempts = baseline_attempts(document, practice)
        if len(attempts) != len(practice["question_ids"]):
            raise HTTPException(409, {"reason": "Complete all original questions with valid scores first",
                                      "progress": progress(document, practice)})
        source = weakest(attempts)
        area = min(DIMENSIONS, key=source["scores"].get)
        excluded = {a["question_id"] for a in document["attempts"].values()}
        for item in document["rounds"].values():
            excluded.update(item["question_ids"])
            if item.get("followup"):
                excluded.add(item["followup"]["question"]["question_id"])
        company = next(q for q in practice["questions"] if q["question_id"] == source["question_id"]).get("company_context", {}).get("company")
        gateway.rate_limit(request)
        similar = await rag(gateway, "/v1/questions/similar", {
            "question_id": source["question_id"], "target_dimension": area,
            "candidate_profile": practice["candidate_profile"], "exclude_question_ids": sorted(excluded),
            "company_specific": bool(company), "company": company})
        if not similar.get("question"):
            raise HTTPException(422, "No distinct related question is available; the original answer can still be retried")
        result = {**similar, "practice_id": practice_id, "source_question_id": source["question_id"],
                  "source_session_id": source["session_id"], "baseline_mean": sum(source["scores"].values()) / 7,
                  "baseline_uncertainty": source.get("uncertainty", []),
                  "exercise": {"kind": "content", "area": area, "instruction": similar["instruction"],
                               "goal": {"metric": f"content.scores.{area}", "op": ">=", "target": min(5, source["scores"][area] + 1)},
                               "baseline": source["scores"][area]}}

        def save(current):
            current_practice = get_round(current, practice_id)
            if not current_practice["followup"]:
                assigned = {qid for item in current["rounds"].values() for qid in item["question_ids"]}
                assigned.update(item["followup"]["question"]["question_id"] for item in current["rounds"].values()
                                if item.get("followup"))
                if result["question"]["question_id"] in assigned:
                    raise HTTPException(409, "Another round assigned this question; retry follow-up selection")
                current_practice["followup"] = result
        saved = await asyncio.to_thread(mutate, gateway, token, save)
        return saved["rounds"][practice_id]["followup"]
