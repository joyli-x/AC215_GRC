## Sequence diagram: record an answer, get feedback, then a follow-up

```mermaid
sequenceDiagram
    actor U as User
    participant FE as Frontend (nginx :3000)
    participant API as api-service
    participant RAG as interview-rag
    participant A as audio
    participant V as visual
    participant DB as Postgres

    U->>FE: open Practice
    FE->>API: GET /api/questions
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
    Note over API: a service that fails is skipped; the result is partial and carries a notice
    API->>DB: save session results
    API-->>FE: merged feedback + suggested exercises
    FE-->>U: Results screen
    U->>FE: pick an exercise, re-record
    FE->>API: POST /api/analyze (retry of same question)
    API-->>FE: new feedback vs first attempt
    FE-->>U: improvement shown
```

## Continuous integration (.github/workflows/ci.yml)

Runs on every push and pull request. No job uses a secret: every service runs with `MOCK=1`.

| Job | What it does | Why |
|---|---|---|
| lint | `ruff check .` (rules E, F) and ESLint on `src/frontend` | catch bugs and style problems in seconds, before anything slow runs |
| test | one run per service (api-service, audio, visual, interview-rag, training): `uv sync --frozen`, then pytest with coverage, fails under 50% | each service is checked with its own locked dependencies; PRs only run services whose files changed |
| build | builds every Docker image with a GitHub Actions layer cache | proves every image still builds; the cache keeps the ~4 GB audio image from rebuilding each time |
| system | starts the whole stack with `docker-compose.ci.yml` (mock mode, no models), waits for `/health`, runs the integration tests, then Elizabeth's Playwright test | proves the services work together and the real UI works; uploads screenshots, logs and coverage as CI artifacts |

Pushes to `main` and `milestone4` run everything. Pytest markers `integration` and `system` keep slow tests out of the per-service `test` job.
