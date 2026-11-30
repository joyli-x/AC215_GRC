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
    Note over API: a service that fails is skipped; the result is partial and carries a notice
    API->>S: save result.json
    API-->>FE: merged feedback
    FE-->>U: Results screen
    Note over FE,API: Tracked rounds, similar-question exercises and persistent memory<br/>use the new API contract in docs/LLM_RAG_MS4.md;<br/>frontend integration is pending.
```

## Continuous integration (.github/workflows/ci.yml)

Runs on every push and pull request without cloud secrets. Service unit tests use real
code with external calls patched. The Compose system stack runs the gateway normally
and only downstream audio, visual and RAG inference use `MOCK=1`.

| Job | What it does | Why |
|---|---|---|
| lint | `ruff check .` (rules E, F) and ESLint on `src/frontend` | catch bugs and style problems in seconds, before anything slow runs |
| test | one run per service (api-service, audio, visual, interview-rag, training): `uv sync --frozen`, then pytest with coverage, fails under 50% | each service is checked with its own locked dependencies; PRs only run services whose files changed |
| build | builds every Docker image with a GitHub Actions layer cache | proves every image still builds; the cache keeps the ~4 GB audio image from rebuilding each time |
| system | starts the stack with `docker-compose.ci.yml`, waits for health, runs HTTP integration and the four-answer backend system flow; runs frontend Playwright tests when their file is available | validates gateway/service contracts and persistence; warns explicitly when browser tests are absent |

Pushes to `main` and `milestone4` run everything. Pytest markers `integration` and `system` keep slow tests out of the per-service `test` job.

Current LLM/RAG architecture, data flow, sequence and API contracts:
[LLM_RAG_MS4.md](LLM_RAG_MS4.md). Commands and verification boundaries:
[TESTING.md](TESTING.md).
