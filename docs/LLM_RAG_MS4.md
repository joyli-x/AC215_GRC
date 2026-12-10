# LLM/RAG practice rounds and long-term learner memory

## Scope and organization

The anonymous POST /questions and POST /analyze remain compatible. Tracked practice is
an opt-in backend flow. No frontend, audio/visual extraction or cloud deployment is changed.

| Module | Responsibility |
|---|---|
| api-service/main.py | Existing gateway/video pipeline; optional tracked-answer hooks |
| api-service/practice.py | Typed HTTP contracts, ownership, rounds and follow-up orchestration |
| api-service/learner_store.py | Atomic local JSON files or generation-checked GCS documents |
| api-service/learner_memory.py | Evidence-linked coaching summary and baseline ranking |
| interview-rag/main.py | Profile extraction, selection, grading and similar-question entry points |
| interview-rag/personalization.py | Bounded memory context, related retrieval and exercise instructions |
| interview-rag/data/ | Existing versioned questions, source URLs and embeddings, reused unchanged |

FastAPI owns persistence and orchestration; Flask/Gemini owns language analysis.
No new database or Python dependency is required. Postgres exists in Compose but is
not the persistence backend for these APIs.

## Solution architecture and data flow

~~~mermaid
flowchart LR
    B[Browser / API client] --> G[FastAPI gateway]
    G <--> M[Private learner JSON: local volume or GCS]
    G --> R[Flask interview-rag]
    R --> L[Gemini: profile, rerank, grading]
    R --> Q[Versioned human-authored question bank]
    R <--> C[ChromaDB locally / bank vectors in memory on Cloud Run]
    G --> A[Audio: video to transcript]
    G --> V[Visual: delivery signals]
    A --> G
    V --> G
~~~

Ingestion: the existing pipeline preprocesses human-authored questions and stores
embeddings/provenance. Runtime extraction grounds resume anchors in exact resume
substrings. Profile and historical rubric dimensions guide retrieval/reranking.
Canonical questions and current transcripts drive grading. Only successful valid
seven-dimension grades enter coaching history.

~~~mermaid
sequenceDiagram
    actor U as API client
    participant G as Gateway
    participant S as Learner store
    participant R as RAG / Gemini
    U->>G: POST /practice-rounds (resume/JD or saved profile)
    G->>S: Read private profile and coaching history
    G->>R: Select 4 questions; exclude prior assignments
    R-->>G: Questions and grounded profile
    G->>S: Save round and profile
    G-->>U: practice_id, questions, HttpOnly cookie
    loop Each original question
        U->>G: POST /analyze (video, practice_id, question_id, attempt_id)
        Note over G: Audio/visual run, then RAG grades transcript
        G->>S: Commit validated grade once per attempt_id
        G-->>U: Feedback and progress
    end
    U->>G: POST /practice-rounds/{id}/followup
    G->>S: Read first valid grade for each original question
    Note over G: Lowest unrounded seven-score mean; ties use question order
    G->>R: Retrieve similar unused question targeting weak dimension
    R-->>G: Original bank question, source, instruction, warnings
    G->>S: Save stable recommendation
    G-->>U: Question, content exercise, baseline
    U->>G: Answer follow-up via text or video
    G->>S: Save new observation
    G-->>U: Feedback and dimension-score comparison
~~~

## API contracts

Base URL: http://localhost:8000. When using frontend nginx on port 3000, prepend /api;
nginx strips the prefix. Gateway routes themselves do not contain /api.
Same-origin fetch retains cookies; curl/HTTP clients must retain their cookie jar.

| Method/path | Request | Response |
|---|---|---|
| PUT /learner/memory | Optional resume_text, job_description, company_specific, company; revision for edits | schema_version, revision, updated_at, profile, candidate_profile, coaching_memory |
| GET /learner/memory | Learner cookie | Readable JSON profile and evidence-linked coaching summary; 204 (no body) when nothing is saved (never saved, or deleted) |
| DELETE /learner/memory | Learner cookie | deleted + notice; clears résumé, job description, rounds and coaching history. The browser keeps its cookie, so its saved answers stay until DELETE /sessions |
| POST /practice-rounds | Resume/JD or empty object to reuse saved profile; num_questions defaults to 4 (1–6 supported) | RAG selection plus practice_id, progress, memory_revision, data_persisted |
| GET /practice-rounds/{id} | Learner cookie | Questions, progress, cached followup, and `answered`: `{question_id: {session_id, mean}}`, the first valid answer to each question (and the follow-up), so the page counts an answer it stopped waiting for |
| POST /practice-rounds/{id}/answers | question_id, answer_text, attempt_id | session_id, evaluation, progress, memory_updated; comparison for follow-up answers |
| POST /practice-rounds/{id}/followup | No client grades | question, source_question_id, source_session_id, baseline_mean, baseline_uncertainty, exercise and provenance |
| POST /analyze | Existing video fields; optionally practice_id, question_id, attempt_id | Existing merged result plus practice when tracked |

Internal POST /v1/questions/similar accepts question_id, target_dimension,
candidate_profile, exclude_question_ids, company_specific/company. Returns a canonical
question, instruction, semantic_similarity, shared_competencies, selection_reason,
warnings, bank_version and request_id. This is private downstream functionality.

Typed request bodies reject unknown fields and incorrect types. Tracked submissions
never accept client grades. OpenAPI schemas for the new gateway requests are at /docs.

### Baseline and related-question rules

- First successful valid answer per original question is the fixed baseline.
  Later attempts remain in history but cannot rewrite the original weakest answer.
- All original questions must have exactly seven integer scores in [1,5].
  Silence, missing audio and invalid/failed grades remain unanswered, never zero.
- Compare unrounded seven-score means, excluding audio/visual delivery measurements.
  Equal means use original question order. Equal dimensions use rubric order:
  relevance, structure, specificity, individual_contribution, evidence, reflection, concision.
- Reuse the source question's embedding. Preserve target-role filtering; exclude prior
  assignments/answers, including normalized duplicate text. Prefer shared competencies,
  question type and weak-dimension answer signals.
- Minimum cosine similarity is 0.45, plus shared competencies or cosine >=0.65.
  These are engineering heuristics, not calibrated relevance probabilities.
- Prefer a related question in the original company track. If exhausted, return
  general/role practice with a warning. Return original question text and source URL.
- Cache one recommendation per round. Goal: raise the target dimension by one, capped
  at 5; maintain 5 when already at 5. Across-question differences are coaching feedback,
  not controlled evidence of learning.

Illustrative response fields:

~~~json
{
  "source_question_id": "original-bank-id",
  "question": {"question_id": "different-bank-id", "question_text": "...", "source_url": "..."},
  "exercise": {
    "kind": "content",
    "area": "specificity",
    "instruction": "Describe one concrete event, the constraints and the decisions you made.",
    "goal": {"metric": "content.scores.specificity", "op": ">=", "target": 3},
    "baseline": 2
  }
}
~~~

Next steps after an answer come from POST /sessions/{id}/followups (api-service followups.py, from the
saved result: measurable retry goals and, when the grader gave one, an optional free-text follow-up question
without a bank question_id). It answers only for this browser's own saved session (identity cookie; 404
otherwise), with no model call. When the answer isn't saved, or the call fails or returns nothing, the page
picks them itself (src/frontend/logic.js, localFollowups). The cards in #re-exercises carry
data-source="api" or "local".

### Identity and durable memory

A random 256-bit browser credential lives in one HttpOnly, SameSite=Strict cookie,
grc_learner (Secure on HTTPS), set by api-service on the first request (identity.py).
Only its SHA-256 digest names the document. This supports anonymous same-browser
persistence, not accounts or cross-device sync. The same cookie is the only identity
for everything else too: saved answers (Postgres practice_sessions), consent records and
session-id ownership use an HMAC of it. There is no X-Client-ID header or client_id field.

Local documents: $SESSIONS_DIR/_learners/<digest>.json in the existing persistent volume.
Cloud: gs://<LEARNERS_BUCKET>/learners/<digest>/memory.json (LEARNERS_BUCKET defaults to
SESSIONS_BUCKET; the deploy script uses ac215-grc-learners, which only api-service can read).
No in-memory dictionary or Cloud Run temporary disk is used for cloud persistence.

The private document stores current resume/JD, grounded extracted profile, round
snapshots, attempt reservations and assessment history. GET /learner/memory exports
the readable profile and coaching summary. Raw transcripts/videos are not duplicated
in coaching summaries; their existing session-file retention still applies.

Profile edits require the latest revision to prevent stale overwrites. A new round
can reuse saved inputs with an empty object. Earlier round snapshots stay stable
when the learner changes jobs. Changed resume/JD invalidates the old extracted profile
until the next selection.

Coaching summaries are deterministic: at least two assessments and mean <=3 indicate
a recurring weak dimension; mean >=4 indicates a consistent strength. Recent entries
include feedback, exact answer evidence, uncertainty and source session IDs. Statistics
include repeated practice and are not standardized across difficulty. These are
observations about practice answers, not personal facts. Explicit resume facts and
current goals remain separate. Only known rubric dimension names enter prompts as
history; grading explicitly scores the current answer alone.

### Concurrency, retries and deletion

Local writes use a process-shared file lock and atomic rename. GCS pins reads to an
object generation and uses if_generation_match for writes; conflicting updates reread
and retry. Profile changes also check the caller's revision.

Reserve attempt_id before model calls/upload writes and bind it to the round, question
and content hash. Identical retries do not count twice, and a retry of an attempt already
graded is answered from memory with no write (it is not rate-limited, so it costs no storage
writes either); different content under the same ID returns 409. Failed submissions can retry the same content/ID; changed content
needs a new ID. Tracked video session_id uses the learner's namespace, irrespective of
the optional legacy session_id field. Concurrent selection cannot assign the same
question to two rounds of one learner.

Deletion removes the active profile, rounds and coaching history and writes an empty
tombstone, preventing in-flight calls from restoring the data. Existing video/results
and storage-provider backup/version retention are separate.

| Status | Meaning |
|---|---|
| 404 | No active memory to delete, or no round owned by this learner (GET /learner/memory answers 204 instead) |
| 409 | Incomplete round, stale revision, reused attempt ID, concurrent assignment or deleted memory |
| 422 | Invalid input, exhausted bank or no unused related question |
| 502 | Downstream unavailable or invalid grade; invalid scores are not recorded |

Tracked video preserves audio/visual results if the memory update is rejected:
practice.memory_updated=false with an error. Check that separately from grading.status.
Silent video uses the existing no_speech response and does not advance progress.

## Frontend handoff

1. Start tracked selection with POST /practice-rounds; retain practice_id.
2. Send practice_id, question_id and a stable attempt_id with each /analyze upload.
3. Show progress; enable follow-up after all original answers are graded.
4. Display the returned question/source and exercise, then record its answer.
5. Read memory for returning users; include revision for edits and offer deletion.

The page (src/frontend) implements steps 1–5: Home starts a round and lists its questions, every round
answer is tracked, Results shows progress and the next question, the follow-up opens on the Follow-up page,
and Settings reads and deletes memory. If a round can't be started it falls back to anonymous POST /questions.

## Course screenshot audit

| Requirement | Evidence / remaining work |
|---|---|
| Architecture, technologies, organization, data flow and sequence | This document and docs/design/request_path.md |
| API contract summary | Tables above; typed gateway /docs and /openapi.json |
| Local API and containerization | Existing Dockerfiles/Compose include new modules, existing sessions volume and dependencies |
| Relevant sources | Canonical question source_url, verified answer quotes, sourced follow-up questions |
| Push/PR build and lint | Existing CI retained; new code included in lint and build contexts |
| Unit, integration and system tests | Service tests plus HTTP backend flow; TESTING.md |
| >=70% coverage | CI gate of 70% per service over every runtime module (TESTING.md) |
| Test documentation | TESTING.md |
| User-facing UI/demo | The frontend uses these APIs (src/frontend/README.md); screenshots in docs/evidence/ms4/ |
| Browser E2E | tests/system/test_user_flows.py (Playwright), run by CI |

Deterministic downstream fixtures validate backend behavior and service contracts.
They do not establish live Gemini judgment quality, cloud deployment success or new UI
behavior. Those need separate acceptance evidence after integration/deployment.
