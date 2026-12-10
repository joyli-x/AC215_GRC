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

**Earlier wireframes and mock-ups.** MS1 wireframes (dashboard, practice prompt, recording, analysis,
targeted drills, progress metrics):

![MS1 wireframes, part 1](mockup/mockup1.png)
![MS1 wireframes, part 2](mockup/mockup2.png)
![MS1 wireframes, part 3](mockup/mockup3.png)

MS2 mock-ups, screenshots of the working app from one real run (notes in [mockup/README.md](mockup/README.md)):

| Questions for the role | Results for one answer |
|---|---|
| ![Questions](mockup/interview-practice-questions.png) | ![Results](mockup/interview-practice-results.png) |

How MS4 follows them: the MS1 screens became Home and Record (prompt and recording), Results (analysis),
Drills (the MS1 "Targeted Drills" screen: model contrast, drill prompt, syllabus) and Progress (metrics
and past sessions). The MS2 flow (questions for the role → answer → results) is the practice-round path.

**MS4 screens.** The page is served by the `frontend` container at http://localhost:3000 and calls the API under `/api`.
Screenshots of every screen and state (mock mode): [evidence/ms4/](evidence/ms4/README.md).

| Home: three ways to start | Record | Results |
|---|---|---|
| ![Home](evidence/ms4/01_home.png) | ![Record](evidence/ms4/02_record.png) | ![Results](evidence/ms4/05_results.png) |
| **Follow-up exercise** | **Targeted drill** | **Progress** |
| ![Follow-up](evidence/ms4/06_followup_exercise_page.png) | ![Drills](evidence/ms4/10_drills.png) | ![Progress](evidence/ms4/12_progress.png) |

**Screens and how you move between them.** Solid arrows are buttons on the page; every screen except Home
also has a Back button (dashed). The top bar always reaches Practice (Home), Results, Drills, Progress and Settings.

```mermaid
flowchart TB
    H["<b>Home</b><br/>hero: start practicing · sample result<br/>a. match questions to a job (JD + résumé)<br/>b. type a question · c. skip"]
    RD["<b>Practice round</b> (on Home)<br/>4 questions for the role · progress"]
    REC["<b>Record</b><br/>question · record in browser or upload<br/>live eye-contact + lighting hints · hide video · Analyze"]
    CAL(["Calibrate popup<br/>consent → withdrawal code"])
    PROC["Processing<br/>steps: upload · speech · eye contact · grading<br/>~30 s, cancel"]
    RES["<b>Results</b><br/>left: content · speech · eye contact · lighting tips<br/>right: next steps · round progress"]
    FU["<b>Follow-up</b><br/>exercise goal · question + recorder<br/>tips · last time · different question"]
    DR["<b>Drills</b><br/>model contrast · prompt from the bank<br/>goal · syllabus"]
    PG["<b>Progress</b><br/>trend per skill · past answers"]
    ST["<b>Settings</b><br/>re-calibrate · practice memory<br/>history · withdraw consent"]

    H -->|a. start a round| RD
    RD -->|answer a question| REC
    H -->|b. or c.| REC
    REC -.->|Calibrate| CAL
    ST -.->|Re-calibrate| CAL
    REC -->|Analyze| PROC
    PROC --> RES
    PROC -->|upload failed: answer kept| REC
    RES -->|next exercise · retry| FU
    RES -->|next round question| REC
    RES -->|"or practice it as a drill"| DR
    RD -->|all answered: follow-up for the weakest area| FU
    DR -->|record drill answer| FU
    FU -->|Analyze| PROC
    RES -->|see progress| PG
    PG -->|open a past answer| RES

    REC -. back .-> H
    FU -. back .-> RES
    FU -. "back (drill)" .-> DR
    RES -. back .-> H
    RES -. "back (opened from Progress)" .-> PG
```

Primary flow: **pick a question → record → results → do the recommended exercise → see the goal check and the
change on Progress.** A practice round adds: answer all four → follow-up on the weakest one. Drills are the
same loop for one skill at a time.

What each screen calls:

| Screen | API calls (all under `/api`) |
|---|---|
| Home | `GET /companies`, `POST /practice-rounds` (falls back to `POST /questions`), `GET /practice-rounds/{id}`, `GET /learner/memory` |
| Record | `POST /analyze` (video or `upload_id`, question; `parent_session_id` for a retry; `practice_id`, `question_id`, `attempt_id` in a round); on Cloud Run first `POST /uploads` and a `PUT` of the video to the signed URL; calibrate (its own session id): `POST /sessions/{id}/consent`, `POST /sessions/{id}/calibration` |
| Results | `GET /sessions/{id}` (first vs this attempt), `POST /practice-rounds/{id}/followup`. Next steps: `POST /sessions/{id}/followups` for an answer saved to this browser's history (`#re-exercises` gets `data-source="api"`); otherwise, or when it fails or returns nothing, the page's own picks (`logic.js`, `localFollowups`; `data-source="local"`) |
| Drills | `POST /questions` (drill prompts from the bank, matched by competency) |
| Progress | `GET /progress`, `GET /sessions`, `GET /sessions/{id}` |
| Settings | `GET /me` (short browser id), `DELETE /sessions`, `POST /consent/withdraw`, `GET` / `DELETE /learner/memory` |

No call carries a user id: the browser's HttpOnly `grc_learner` cookie goes with every same-origin request
([identity below](#identity-and-saved-state)).

**Live hints on the Record screen (MS5).** While the camera is on, the page runs MediaPipe Face Landmarker in the
browser (same model file as the visual service) and applies JavaScript ports of the visual service's on-camera rule
(`gaze.js`) and lighting rule (`lighting.js`). The ring around the preview shows eye contact; a chip shows a
lighting problem once it has held for a few seconds. No frames leave the browser; the uploaded video is still
analyzed by the visual service, so the hint and the results use the same definitions. Unit tests check both
ports against values computed by the Python code; the lighting thresholds and how they were chosen are in
[lighting_calibration.md](lighting_calibration.md).

Required states on every screen:

| State | What the user sees |
|---|---|
| Loading | spinner with text ("Picking questions for your role…"); for an answer, four steps: upload (measured), speech, eye contact, grading (estimated); buttons disabled |
| Partial result | "Eye-contact feedback unavailable for this answer" (one service down; `status: "partial"`) |
| No face | "We couldn't see your face" rather than "0% eye contact" |
| No speech | "We didn't hear an answer" (`grading.reason = "no_speech"`) |
| Errors | can't reach the server · unsupported file (422) · both analyses failed (502) · upload failed, with the recording kept and "Try the upload again" · grading unavailable |
| Not counted | "This answer didn't count toward your practice round" (`practice.memory_updated: false`) |
| Fallbacks | rounds unavailable → untracked questions, labelled · no JD/résumé → drill prompts written by us, labelled · direct upload unavailable (`/uploads` 404, docker compose) → the video goes to `/analyze` itself |
| Live hints unavailable | "The live hints couldn't load here", recording works as before (MediaPipe can't load: offline, old browser, blocked CDN) |
| Poor video | each lighting or visibility problem listed with the share of the video it affected and what to change |
| Empty | no questions yet · no answer yet · no saved sessions yet (Progress) · nothing to fix in this answer |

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
- **Two kinds of saved state, one identity.** The `practice_sessions` table in Postgres holds one row per answer for the history and Progress screens. Learner memory for tracked practice rounds is a JSON document per learner ([LLM_RAG_MS4.md](LLM_RAG_MS4.md)). Both key off the same browser cookie (next section).

### Identity and saved state

- **One cookie, no accounts.** api-service (`identity.py`) gives each browser a random token in one HttpOnly cookie,
  `grc_learner` (`SameSite=Strict`, one year, `Secure` on https). The page's JavaScript can't read it, so there is no
  `X-Client-ID` header, no `client_id` field and no id in localStorage; a header naming somebody is ignored.
  `GET /me` returns the first 8 characters of the pseudonym for Settings.
- **What keys off it.** History rows, consent records and session ownership use `user_hash = HMAC(salt, token)`
  (salt in Secret Manager on Cloud Run); practice memory uses a hash of the token (`learners/<hash>/memory.json` in
  `LEARNERS_BUCKET`, or local files). The token itself is never stored or logged.
- **Session ids have owners.** The first browser to use a session id writes `owner.json` into its folder; `/analyze`,
  consent or calibration from another browser gets `409`. Calibration uses its own session id.
- **History.** Postgres table `practice_sessions` (compose: the `postgres` service; Cloud Run: Cloud SQL instance
  `grc-pg`, `DATABASE_URL` from Secret Manager; tests: SQLite). `DELETE /sessions` deletes this browser's rows and
  each answer's stored files and returns `{"deleted": n}`; consented calibration data stays until consent is
  withdrawn, and practice memory has its own `DELETE /learner/memory`. `GET /learner/memory` is `204` when nothing is saved.
- **Large uploads.** Cloud Run refuses request bodies over 32 MiB, so on Cloud Run the page asks `POST /uploads` for a
  V4 signed URL (30 min, up to 500 MB), `PUT`s the video straight into the sessions bucket under this browser's
  pseudonym, then calls `POST /analyze` with the `upload_id`. With docker compose `/uploads` is 404 and the page sends
  the file as multipart (nginx allows 500 MB). Either way the video is deleted once audio and visual have read it.
- **curl** needs a cookie jar (`curl -c jar -b jar …`); without one every request is a new, empty browser.

## 3. Technical architecture

| Layer | Technology | Pattern / why |
|---|---|---|
| Frontend | HTML + JS served by nginx (`src/frontend`) | static files; nginx reverse proxy for `/api` so there is no CORS setup, same layout on Cloud Run |
| Gateway | FastAPI + httpx (`src/api-service`) | API gateway / orchestrator: async fan-out (`asyncio.gather`), graceful degradation, JSON stage logs with request ids |
| Saved sessions | Postgres 16 via SQLAlchemy Core + psycopg (`sessions_db.py`); Cloud SQL `grc-pg` on Cloud Run | repository module: all SQL in one file; SQLite when `DATABASE_URL` is unset; tables created on first use. Firestore could replace it (lecture 16: Cloud SQL ~$51/month idle) without touching endpoints |
| Identity | one HttpOnly cookie, `grc_learner` (`identity.py`) | anonymous per-browser pseudonym; no accounts, no client-side id |
| Speech | WhisperX (faster-whisper + wav2vec2 alignment), Praat/parselmouth (`src/audio`) | stateless worker: transcript, words/min, fillers, pauses, pitch |
| Face / gaze | MediaPipe Face Landmarker + a small trained gaze classifier (`src/visual`) | stateless worker: per-2 s windows, quality flags |
| Questions + grading | Flask, ChromaDB, Gemini on Vertex AI (`src/interview-rag`) | RAG: retrieve and rerank from a human-written bank (the LLM picks questions but never writes them); rubric grading with evidence quotes checked against the transcript |
| Training | Vertex AI custom jobs + Pipelines, W&B (`src/training`) | gaze-classifier training with a promotion gate |
| Packaging | one Dockerfile + `pyproject.toml` + `uv.lock` per service; `docker-compose.yml` | reproducible builds; `MOCK=1` per service for CI |
| CI | GitHub Actions: ruff, ESLint, pytest + coverage (70% per service), parity fixtures, image builds, compose system tests | see [DESIGN_CI_and_sequence.md](DESIGN_CI_and_sequence.md) |
| CD | GitHub Actions `cd.yml`: on push to `main`, deploy api-service then frontend; Workload Identity Federation, no key | [CD.md](CD.md) |
| Cloud (MS3, MS5) | Cloud Run (project `ac215-peter`, `us-central1`), Cloud Storage, Cloud SQL, Secret Manager, Artifact Registry | scripts in `infra/` |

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
    FE->>API: POST /api/analyze (video, question, cookie grc_learner)
    API->>M: analyze + grade (see request_path.md)
    M-->>API: results
    API->>DB: INSERT practice_sessions row (user = HMAC(salt, cookie token))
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

- **Practice round → follow-up** (tracked; learner memory behind an HttpOnly cookie):

```mermaid
sequenceDiagram
    actor U as User
    participant FE as frontend
    participant API as api-service
    participant R as interview-rag
    participant LM as learner memory (JSON)
    U->>FE: Paste JD + résumé, "Start a practice round"
    FE->>API: POST /api/practice-rounds (+ revision if memory exists)
    API->>R: POST /v1/questions/select (exclude questions already asked)
    R-->>API: 4 questions + candidate profile
    API->>LM: save round + profile
    API-->>FE: practice_id, questions (Set-Cookie grc_learner)
    loop each of the 4 questions
        U->>FE: Record, Analyze
        FE->>API: POST /api/analyze (video, practice_id, question_id, attempt_id)
        API->>LM: reserve attempt_id (same id on "try again" → not counted twice)
        API->>R: grade
        API->>LM: record scores
        API-->>FE: result + practice {progress, memory_updated}
        FE->>FE: mark the question answered (localStorage grc_round)
    end
    U->>FE: "Get my follow-up question"
    FE->>API: POST /api/practice-rounds/{id}/followup
    API->>R: POST /v1/questions/similar (weakest answer, lowest dimension)
    API-->>FE: question + exercise {goal: content.scores.<dim> ≥ baseline + 1}
    U->>FE: Answer it on the Follow-up page
    FE->>API: POST /api/analyze (practice_id, follow-up question_id, attempt_id)
    API-->>FE: result + practice.comparison → goal check on Results
```

- **Targeted drill** (prompts from the question bank; progress per drill stays in the browser):

```mermaid
sequenceDiagram
    actor U as User
    participant FE as frontend
    participant API as api-service
    participant R as interview-rag
    U->>FE: Drills → "Get questions for your role from the bank"
    FE->>API: POST /api/questions (JD + résumé from Home or memory, num_questions 6)
    API->>R: POST /v1/questions/select
    R-->>API: 6 bank questions with competencies + source_url
    API-->>FE: questions
    FE->>FE: each drill takes the questions whose competencies fit it (pool in localStorage)
    U->>FE: Record drill answer (Follow-up page)
    FE->>API: POST /api/analyze (video, bank question_id + text)
    API-->>FE: result (graded against that question)
    FE->>FE: check the drill's goal, mark it tried or met (localStorage grc_drills)
```

## 6. API contract summary

Public API = api-service at http://localhost:8000 (through the frontend: http://localhost:3000/api/...). Live OpenAPI page: http://localhost:8000/docs.
On Cloud Run the app is https://frontend-ffhi3dlfja-uc.a.run.app and the API https://api-service-ffhi3dlfja-uc.a.run.app
(`GET /` there returns JSON pointing to `/docs` and `/health`; no page is served by api-service).
Every request is identified by the `grc_learner` cookie; no request carries a user id.

| Method · path | Request | Response | Errors |
|---|---|---|---|
| GET / | — | `service`, `docs`, `health`, `page` (where the app is) | — |
| GET /health | — | `ok`, `mock`, `storage`, `history` (postgres/sqlite/down), `services` {audio, visual, rag}: ok / starting / down / HTTP n, probes cached 120 s | — |
| GET /me | — | `id`: first 8 characters of this browser's pseudonym | — |
| POST /questions | JSON `job_description`, `resume_text`, `num_questions`, optional `company_specific`, `company` | `questions[]`: id, text, why it was picked | 400 not JSON · 502 RAG down |
| GET /companies | — | company practice catalog | 502 |
| POST /uploads | JSON `filename`, `content_type`, `size` | `upload_id`, signed `url`, `method` PUT, `headers`, `max_bytes`, `expires_in` | 404 no bucket (compose) · 413 over 500 MB · 422 · 503 signing failed |
| POST /analyze | multipart `video` (.webm/.mp4/.mov/.mkv/.avi) or `upload_id`; optional `session_id`, `question_id`, `question_text`, `parent_session_id`; tracked: `practice_id`, `attempt_id` | `session_id`, `status` complete/partial, `unavailable[]`, `audio`, `visual`, `delivery_signals`, `evaluation`, `grading` {status, reason}, `history` | 409 session id owned by another browser · 422 bad file, id or upload · 429 rate limit · 502 audio and visual both failed |
| GET /sessions | — | this browser's `sessions[]`, newest first | 503 DB down |
| GET /sessions/{id} | — | `session`, full `result`, `attempts[]`, `retries[]` (newest 100) | 404 not this browser's · 429 · 503 |
| GET /progress | — | `session_count`, `metrics` {name: better, series (newest 500 answers), first, latest, count, change} | 429 · 503 |
| DELETE /sessions | — | `deleted` (rows removed; their stored results are deleted too) | 503 |
| POST /sessions/{id}/consent | JSON `training_consent`, `consent_version` | `training_consent`, `user`, `withdraw_code` | 400 · 409 · 422 |
| POST /sessions/{id}/calibration | multipart `video` + `gaze_task` JSON | `keep_features`, `completed`, `status` | 409 · 422 invalid task |
| POST /consent/withdraw | JSON `{}` (this browser) or `withdraw_code` | `withdrawn_sessions` | 422 |
| GET /sample | — | a saved real result for demos | — |
| /learner/memory, /practice-rounds… | see [LLM_RAG_MS4.md](LLM_RAG_MS4.md#api-contracts); `GET /learner/memory` is 204 when nothing is saved | | |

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
                                gaze.js, lighting.js, live-gaze.js (live hints, run in the browser)
  api-service/       BACKEND    gateway: main.py (endpoints, fan-out, merge, uploads)
                                identity.py (the grc_learner cookie)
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
.github/workflows/   ci.yml (checks on every push and PR), cd.yml (deploy to Cloud Run from main)
```

## 8. CI and tests

- CI jobs and why: [DESIGN_CI_and_sequence.md](DESIGN_CI_and_sequence.md#continuous-integration-githubworkflowsciyml).
- Deployment from `main`: [CD.md](CD.md).
- Tools, test types with examples, how to run them, coverage per service: [TESTING.md](TESTING.md).
