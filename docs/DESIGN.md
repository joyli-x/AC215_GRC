# InterviewLens: application design (Milestone 4)

One page per MS4 design-document item. Sections owned by a teammate say so; deeper detail lives in the linked docs.

| MS4 item | Section | Owner |
|---|---|---|
| UI mock-ups and primary user flow | [1](#1-user-interface-and-primary-user-flow) | Yide (screens: Elaine) |
| Solution architecture | [2](#2-solution-architecture) | Yide |
| Technical architecture | [3](#3-technical-architecture) | Yide, one line per owner |
| Data-flow diagram | [4](#4-data-flow) | Yide (overview); Zhuoying RAG, Elaine visual, Elizabeth audio |
| Sequence diagram | [5](#5-sequence-diagrams) | Kefan, Elizabeth |
| API contract summary | [6](#6-api-contract-summary) | Zhuoying (draft by Yide) |
| Code organization | [7](#7-code-organization) | Yide |
| CI and tests | [8](#8-ci-and-tests) | Kefan, Elizabeth |

## 1. User interface and primary user flow

**MS2 mock-ups** (screenshots of the working app, one real run; notes in [mockup/README.md](mockup/README.md)):

| Questions for the role | Results for one answer |
|---|---|
| ![Questions](mockup/interview-practice-questions.png) | ![Results](mockup/interview-practice-results.png) |

Every screen of that run: `mockup/1_questions_input.jpg` → `6_results_face_and_gaze.jpg`.

**MS4 screens.** The page is served by the `frontend` container at http://localhost:3000 and calls the API under `/api`.

```mermaid
flowchart LR
    P["<b>Practice</b><br/>paste JD + résumé<br/>pick a question<br/>record or upload"] -->|Submit · ~30 s spinner| R["<b>Results</b><br/>content scores · transcript<br/>speech metrics · eye contact<br/>suggested exercises"]
    R -->|Retry this question| P
    R -->|See progress| G["<b>Progress</b><br/>trend per skill<br/>past sessions (reopen)"]
    G -->|open a session| R
    G -->|Practice again| P
```

Primary flow: **pick a question → record → results → retry the weakest area → see the change on Progress.**

Required states on every screen:

| State | What the user sees |
|---|---|
| Loading | spinner with text ("Finding questions…", "Analyzing your answer…"); buttons disabled |
| Partial result | "Eye-contact feedback unavailable for this answer" (one service down; `status: "partial"`) |
| No face | "We couldn't see your face" rather than "0% eye contact" |
| No speech | "We didn't hear an answer" (`grading.reason = "no_speech"`) |
| Errors | can't reach the server · unsupported file (422) · both analyses failed (502) · grading unavailable without a GCP key |
| Empty | no questions yet · no upload yet · no question matched · no saved sessions yet (Progress) |

## 2. Solution architecture

```mermaid
flowchart LR
    U((User's browser))
    subgraph Local ["docker compose (one command)"]
        FE["frontend<br/>nginx :3000"]
        API["api-service<br/>FastAPI :8000<br/>(gateway)"]
        PG[("postgres<br/>saved sessions")]
        FS[("sessions/ folder<br/>videos + result.json")]
        AU["audio<br/>WhisperX + Praat"]
        VI["visual<br/>MediaPipe + gaze classifier"]
        RAG["interview-rag<br/>Flask"]
        CH[("ChromaDB<br/>1,000-question bank")]
    end
    GEM["Gemini on Vertex AI"]
    U --> FE -->|/api/*| API
    API --> PG
    API --> FS
    API --> AU & VI & RAG
    AU & VI --> FS
    RAG --> CH
    RAG --> GEM
```

- **One door.** The browser only talks to `frontend`, which forwards `/api/*` to `api-service`. The model services are never exposed (on Cloud Run they are private and need an identity token).
- **Shared storage, not file passing.** api-service saves the video once; audio and visual read it by address (`media_uri`: local path or `gs://`).
- **Parallel, then grade.** Audio and visual run at the same time; grading runs only when there is a question and a non-blank transcript.
- **Failures become fields.** One service down gives `status: "partial"` with an `unavailable` list, not a 500 ([FAILURE_MODES.md](FAILURE_MODES.md)).
- **Two kinds of saved state.** The `practice_sessions` table in Postgres holds one row per answer for the history and Progress screens, keyed by a salted hash of the anonymous browser id. Learner memory for tracked practice rounds is a JSON document per learner ([LLM_RAG_MS4.md](LLM_RAG_MS4.md)).

## 3. Technical architecture

| Layer | Technology | Pattern / why |
|---|---|---|
| Frontend | HTML + JS served by nginx (`src/frontend`) | static files; nginx reverse proxy for `/api` so there is no CORS setup, same layout on Cloud Run |
| Gateway | FastAPI + httpx (`src/api-service`) | API gateway / orchestrator: async fan-out (`asyncio.gather`), graceful degradation, JSON stage logs with request ids |
| Saved sessions | Postgres 16 via SQLAlchemy Core + psycopg (`sessions_db.py`) | repository module: all SQL in one file; SQLite when `DATABASE_URL` is unset; tables created on first use. MS5 can swap in Firestore (lecture 16: Cloud SQL ~$51/month idle) without touching endpoints |
| Speech | WhisperX (faster-whisper + wav2vec2 alignment), Praat/parselmouth (`src/audio`) | stateless worker: transcript, words/min, fillers, pauses, pitch |
| Face / gaze | MediaPipe Face Landmarker + a small trained gaze classifier (`src/visual`) | stateless worker: per-2 s windows, quality flags |
| Questions + grading | Flask, ChromaDB, Gemini on Vertex AI (`src/interview-rag`) | RAG: retrieve and rerank from a human-written bank (the LLM picks questions but never writes them); rubric grading with evidence quotes checked against the transcript |
| Training | Vertex AI custom jobs + Pipelines, W&B (`src/training`) | gaze-classifier training with a promotion gate |
| Packaging | one Dockerfile + `pyproject.toml` + `uv.lock` per service; `docker-compose.yml` | reproducible builds; `MOCK=1` per service for CI |
| CI | GitHub Actions: ruff, ESLint, pytest + coverage, image build, compose system tests | see [DESIGN_CI_and_sequence.md](DESIGN_CI_and_sequence.md) |
| Cloud (MS3, MS5) | Cloud Run, Cloud Storage, Secret Manager, Artifact Registry | scripts in `infra/` |

## 4. Data flow

End to end, for one recorded answer (ingestion → preprocessing → models → API → frontend):

```mermaid
flowchart TB
    subgraph Offline ["Offline (ingestion, versioned with DVC)"]
        QB["question sources"] --> PRE["clean + dedupe + embed"] --> CH[("ChromaDB bank")]
        GZ["consented calibration clips<br/>+ public gaze datasets"] --> TR["Vertex AI training<br/>+ promotion gate"] --> GM["gaze model"]
    end
    subgraph Online ["Per request"]
        JD["JD + résumé"] --> SEL["interview-rag: profile → retrieve → rerank"] --> Q["questions"]
        VID["video upload"] --> ST["api-service saves raw video"]
        ST --> AU["audio: ffmpeg → Whisper → alignment<br/>→ fillers, pauses, wpm, pitch"]
        ST --> VI["visual: frames → face landmarks<br/>→ gaze per 2 s window → quality flags"]
        GM -.-> VI
        AU -->|transcript + delivery signals| EV["interview-rag: rubric + retrieved context → Gemini<br/>→ 7 scores, evidence, feedback"]
        VI -->|gaze, face visible| MERGE["api-service merges<br/>audio + visual + grading"]
        AU --> MERGE
        EV --> MERGE
        MERGE --> RJ[("result.json")]
        MERGE --> DB[("practice_sessions row<br/>scores, wpm, fillers/min, eye contact")]
        MERGE --> UI["Results screen"]
        DB --> PRG["GET /progress → Progress screen"]
    end
    CH --> SEL
    CH --> EV
```

Per-service detail: RAG in [LLM_RAG_MS4.md](LLM_RAG_MS4.md) (Zhuoying); visual and gaze training in [ms3_gaze_and_visual.md](ms3_gaze_and_visual.md) and [gaze_training_data.md](gaze_training_data.md) (Elaine); audio in `src/audio/README.md` (Elizabeth).

## 5. Sequence diagrams

- **Upload → results**, every hop, the parallel step and each failure path: [design/request_path.md](design/request_path.md).
- **Record → feedback → follow-up**: [DESIGN_CI_and_sequence.md](DESIGN_CI_and_sequence.md), with tracked rounds in [LLM_RAG_MS4.md](LLM_RAG_MS4.md).
- **Retry and progress** (saved sessions):

```mermaid
sequenceDiagram
    actor U as User
    participant FE as frontend
    participant API as api-service
    participant M as audio · visual · interview-rag
    participant DB as postgres
    U->>FE: Submit answer
    FE->>API: POST /api/analyze (video, question, client_id)
    API->>M: analyze + grade (see request_path.md)
    M-->>API: results
    API->>DB: INSERT practice_sessions row (user = HMAC(client_id))
    API-->>FE: result + history.saved
    U->>FE: Retry weakest area
    FE->>API: POST /api/analyze (..., parent_session_id)
    API->>DB: INSERT row with parent_session_id
    API-->>FE: result
    FE->>API: GET /api/sessions/{id}
    API->>DB: follow the parent chain
    API-->>FE: attempts [first, ..., this] → before/after on Results
    U->>FE: Open Progress
    FE->>API: GET /api/progress
    API->>DB: this user's rows, oldest first
    API-->>FE: series + first/latest/change per metric
```

## 6. API contract summary

Public API = api-service at http://localhost:8000 (through the frontend: http://localhost:3000/api/...). Live OpenAPI page: http://localhost:8000/docs.

| Method · path | Request | Response | Errors |
|---|---|---|---|
| GET /health | — | `ok`, `mock`, `storage`, `history` (postgres/sqlite/down), `services` {audio, visual, rag} | — |
| POST /questions | JSON `job_description`, `resume_text`, `num_questions`, optional `company_specific`, `company` | `questions[]`: id, text, why it was picked | 400 not JSON · 502 RAG down |
| GET /companies | — | company practice catalog | 502 |
| POST /analyze | multipart `video` (.webm/.mp4/.mov/.mkv/.avi); optional `session_id`, `question_id`, `question_text`, `client_id`, `parent_session_id`; tracked: `practice_id`, `attempt_id` | `session_id`, `status` complete/partial, `unavailable[]`, `audio`, `visual`, `delivery_signals`, `evaluation`, `grading` {status, reason}, `history` | 422 bad file or id · 502 audio and visual both failed |
| GET /sessions | header `X-Client-ID` | `sessions[]`, newest first | 422 no id · 503 DB down |
| GET /sessions/{id} | header `X-Client-ID` | `session`, full `result`, `attempts[]`, `retries[]` | 404 not this browser's · 503 |
| GET /progress | header `X-Client-ID` | `session_count`, `metrics` {name: better, series, first, latest, change} | 422 · 503 |
| DELETE /sessions | header `X-Client-ID` | `deleted` | 422 · 503 |
| POST /sessions/{id}/consent | JSON `training_consent`, `consent_version`, `client_id` | `training_consent`, `user`, `withdraw_code` | 400 · 422 |
| POST /sessions/{id}/calibration | multipart `video` + `gaze_task` JSON | `keep_features`, `completed`, `status` | 422 invalid task |
| POST /consent/withdraw | JSON `client_id` or `withdraw_code` | `withdrawn_sessions` | 422 |
| GET /sample | — | a saved real result for demos | — |
| /learner/memory, /practice-rounds… | see [LLM_RAG_MS4.md](LLM_RAG_MS4.md#api-contracts) | | |

Internal (called only by api-service; JSON shapes fixed in `templates/`):

| Service | Endpoint | Purpose |
|---|---|---|
| audio | POST /analyze `{session_id, media_uri}` → `01_audio_features` | transcript + speech metrics |
| visual | POST /analyze `{session_id, media_uri, keep_features?}` → `02_visual_features` | gaze and face windows |
| interview-rag | POST /v1/questions/select · /v1/answers/evaluate · /v1/questions/similar · GET /v1/companies | selection, grading, follow-up questions |

## 7. Code organization

Frontend, backend and data science live in separate folders. Each service has its own Dockerfile, `pyproject.toml` + `uv.lock`, README and `tests/`.

```text
src/
  frontend/          FRONTEND   nginx + page (Practice, Results, Progress); /api → api-service
  api-service/       BACKEND    gateway: main.py (endpoints, fan-out, merge)
                                sessions_db.py (saved sessions, the only SQL)
                                practice.py, learner_store.py, learner_memory.py (tracked rounds)
  audio/             BACKEND    app/ (service code)      | DATA SCIENCE eval/ (filler/pause experiments)
  visual/            BACKEND    api.py, pipeline.py      | DATA SCIENCE gaze classifier inference
  interview-rag/     BACKEND    main.py (Flask API)      | DATA SCIENCE data/ (bank, embeddings), selection, grading prompts
  training/          DATA SCIENCE  Vertex AI trainer, gaze pipeline, promotion gate
templates/           JSON contracts between services (schemas + examples, used by MOCK=1)
tests/               cross-service: integration/ (HTTP against compose), system/ (user flows)
infra/               GCP setup and Cloud Run deploy scripts
docs/                this file, TESTING.md, FAILURE_MODES.md, mock-ups, evidence
docker-compose.yml   the whole app; docker-compose.ci.yml = mock services for CI
.github/workflows/   ci.yml
```

## 8. CI and tests

- CI jobs and why: [DESIGN_CI_and_sequence.md](DESIGN_CI_and_sequence.md#continuous-integration-githubworkflowsciyml).
- Tools, test types with examples, how to run them, coverage per service: [TESTING.md](TESTING.md).
