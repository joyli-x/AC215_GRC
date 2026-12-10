## Sequence diagram: record an answer, get feedback, then a follow-up

```mermaid
sequenceDiagram
    actor U as User
    participant FE as Frontend (nginx :3000)
    participant API as api-service
    participant RAG as interview-rag
    participant A as audio
    participant V as visual
    participant S as Local files or GCS

    U->>FE: open Practice
    FE->>API: POST /questions (or /api/questions via nginx)
    API->>RAG: select questions
    RAG-->>API: questions
    API-->>FE: questions
    U->>FE: record answer, press Submit
    FE->>API: POST /api/analyze (video, session_id)
    par in parallel
        API->>A: POST /analyze
        A-->>API: speech features (pace, fillers, pauses)
    and
        API->>V: POST /analyze
        V-->>API: eye contact, gaze
    end
    API->>RAG: grade transcript
    RAG-->>API: scores + weakest areas
    Note over API: a service that fails is skipped, so the result is partial and carries a notice
    API->>S: save result.json
    API-->>FE: merged feedback
    FE-->>U: Results screen
    FE->>API: POST /sessions/{id}/followups (saved answers only)
    API-->>FE: retry goals + optional follow-up question (else the page's own picks, logic.js localFollowups)
    Note over FE,API: Tracked rounds, similar-question exercises and persistent memory<br/>use the API contract in docs/LLM_RAG_MS4.md.<br/>Every call carries the HttpOnly grc_learner cookie, never a user id.
```

## Continuous integration (.github/workflows/ci.yml)

Runs on every push and pull request without cloud secrets. Service unit tests use real
code with external calls patched. The Compose system stack runs the gateway normally
and only downstream audio, visual and RAG inference use `MOCK=1`.

| Job | What it does | Why |
|---|---|---|
| lint | `ruff check .` (rules E, F); `npm ci` (exact versions from `src/frontend/package-lock.json`), ESLint and the frontend unit tests with coverage | catch bugs and style problems in seconds, before anything slow runs |
| parity-fixtures | regenerates `src/frontend/tests/fixtures/*.json` with the visual service's Python code, fails if they differ from the committed ones, then runs the JS gaze/lighting tests on them | the live hints in the page must keep matching the analysis; a stale snapshot would hide a drift |
| test | one run per service (api-service, audio, visual, interview-rag, training) on the Python of that service's Dockerfile (3.12, 3.11, 3.11, 3.12, 3.12): `uv sync --frozen`, then pytest with coverage of the runtime modules, fails under 70%. audio gets ffmpeg, visual the MediaPipe model, interview-rag its `pipeline` group (kfp), so none of those tests skip; `-rs` lists any skip | each service is checked with its own locked dependencies and the interpreter it ships with; PRs only run services whose files changed |
| build | builds every Docker image (CI overrides, no models baked) with a GitHub Actions layer cache | proves every image still builds; the cache keeps the ~4 GB audio image from rebuilding each time |
| audio-image | builds the production audio image with the Whisper models baked in (no push), when audio changed | the image Cloud Run runs is not the one the CI override builds |
| system | starts the stack with `docker-compose.ci.yml`, waits for health, runs HTTP integration, the four-answer backend system flow and the Playwright browser tests | validates gateway/service contracts and persistence; a missing browser test file fails the build |

Deployment is a separate workflow, `.github/workflows/cd.yml`: on every push to `main` it deploys api-service and then
the frontend to Cloud Run, signing in with Workload Identity Federation ([CD.md](CD.md)).

Pushes to `main` and `milestone4` run everything. Pytest markers `integration` and `system` keep slow tests out of the per-service `test` job.

Current LLM/RAG architecture, data flow, sequence and API contracts:
[LLM_RAG_MS4.md](LLM_RAG_MS4.md). Commands and verification boundaries:
[TESTING.md](TESTING.md).
