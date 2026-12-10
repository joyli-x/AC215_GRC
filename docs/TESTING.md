# Testing

## Strategy and boundaries

Tests distinguish deterministic behavior from live model quality.

- Service unit/API tests: actual FastAPI/Flask handlers, mocked external calls,
  a real versioned question bank, ChromaDB/local retrieval parity, quote validation,
  malformed input, role/company filters, incomplete rounds, ownership, retries,
  deletion and concurrent local/GCS document updates.
- HTTP integration: actual gateway calls the running downstream services and stores
  learner state; downstream inference uses deterministic fixtures in CI. Identity is the
  HttpOnly `grc_learner` cookie, so each httpx client is one browser (it keeps the cookie);
  a second client is a second browser, used for isolation and for the 409 on a session id
  another browser owns. With curl, use a cookie jar: `curl -c jar -b jar ...`.
- Backend system: select four questions, submit four recordings, select the lowest
  content-score answer, retrieve a different practice question, submit its answer,
  compare the target dimension, reload memory in a new HTTP client, reuse the profile
  in another round, check isolation, then delete memory.
- Frontend unit (src/frontend/tests/logic.test.js, Node's built-in test runner, no
  dependencies): the page's pure logic in src/frontend/logic.js. Reading an /analyze
  result (fillers per minute, content mean, gaze fallback), look-aways (a missing face is
  not looking away; glances under 6 s are not an exercise), choosing at most two
  exercises, the page's own next steps (`localFollowups`, used when `POST /sessions/{id}/followups` has none),
  goal checks (met / not yet / not measurable) and before/after verdicts. `gaze.test.js` and
  `lighting.test.js` compare the live hints with frames scored by the visual service's Python
  code (`tests/fixtures/`; CI regenerates the fixtures and fails if they changed).
- Browser system (tests/system/test_user_flows.py, Playwright + Chromium): drives the real
  page at http://localhost:3000 through nginx → api-service → postgres. Covers: choose a
  question → upload an answer → results → retry → before/after comparison → Progress (two
  saved answers, retry marked) → reopen from history; an exercise starts a retry with a goal;
  the Progress empty state; a failed upload keeps the answer and "Try the upload again" works;
  "We couldn't see your face" and the partial-result notice (/api/analyze answered with an
  edited sample via page.route); the consent withdrawal code in Settings; deleting history.
  Each test uses a fresh browser context, so its own `grc_learner` cookie and history.
  Screenshots of each screen go to tests/system/screenshots/ (a CI artifact).
- Live Gemini quality and cloud persistence/deployment require separate acceptance
  evidence. Mock-mode success is not model-quality evidence.

No tests require actual resumes, API keys or real interview videos.

## Service checks and coverage

CI runs each service's unit tests on the Python of its Dockerfile (api-service, interview-rag and
training 3.12; audio and visual 3.11) and fails under **70%** line coverage of the runtime modules
below. The same command, from each service folder (`UV_PYTHON` picks the interpreter):

~~~bash
cd src/<service>
UV_PYTHON=3.12 uv sync --frozen            # interview-rag: add --all-groups (kfp, for the pipeline test)
printf '[run]\nomit =\n    .venv/*\n    tests/*\n    test*.py\n    */test_*.py\n' > .coveragerc
UV_PYTHON=3.12 uv run --frozen --with pytest-cov pytest -m "not integration and not system" -rs \
  <--cov flags below> --cov-config=.coveragerc --cov-report=term-missing --cov-fail-under=70

In CI the same tests run inside each service's own image (`infra/ci/unit.sh <service>`, which
also declares the coverage sources), so the interpreter and system packages are the Dockerfile's.
~~~

| Service | Python | `--cov` | Local run, 2026-12-09 |
|---|---|---|---|
| api-service | 3.12 | `main practice identity learner_store learner_memory sessions_db followups` | 94 passed, 89% |
| audio | 3.11 | `app` (needs `ffmpeg` on the PATH, else the media tests skip) | 134 passed, 1 skipped (the real-Whisper test, opt-in with `RUN_WHISPERX=1`; it skips in CI too), 93% |
| visual | 3.11 | `api pipeline config shadow serving mock scripts` | 17 passed, 1 skipped, 81% (the skip needs `models/face_landmarker.task`; with it: passes, as in CI) |
| interview-rag | 3.12 | `main selection vector_store observability mock personalization bank_workflow` | 67 passed (incl. the kfp pipeline compile test), 85% |
| training | 3.12 | `train gate ingest_sessions gaze_tasks make_gaze_table release prepare_inputs` | 66 passed, 79% |

Every service passes the 70% gate, so no gate is lowered. Weakest modules: training `gaze_tasks.py`
41% (Vertex pipeline component bodies) and `gate.py` 69%, visual `scripts/landmarks.py` 36% (runs
only with the MediaPipe model), interview-rag `mock.py` 55%.

api-service's history tests also run against a real Postgres in CI (`TEST_DATABASE_URL`, see
`src/api-service/README.md`); without it they use SQLite.

From the repository root, lint Python with:

~~~bash
uvx ruff check .
~~~

Frontend lint and unit tests (Node 20 or newer; dependencies are pinned in `package-lock.json`):

~~~bash
cd src/frontend
npm ci
npm run lint
npm test                 # or: npm run test:coverage
~~~

Pre-commit runs these checks before each commit (ruff, ESLint, the frontend unit tests,
YAML/JSON validity, private keys, large files). Install it once from the repository root:

~~~bash
uvx pre-commit install
uvx pre-commit run --all-files
~~~

Without Node, the two frontend hooks print a notice and skip; CI still runs them.

The pipeline compilation test (interview-rag `tests/test_pipeline.py`) skips when kfp is
absent; CI installs the `pipeline` group (`uv sync --frozen --all-groups`), so it runs there.
Locally, sync with `--all-groups` too.
Coverage includes all runtime modules; no module is excluded to inflate results.

JS/Python parity fixtures: after changing the visual service's gaze or lighting code, regenerate
and commit them (CI fails on a difference):

~~~bash
cd src/visual
uv run python ../frontend/tests/fixtures/make_gaze_fixture.py
uv run python ../frontend/tests/fixtures/make_lighting_fixture.py
~~~

The exact coverage sources are declared in `infra/ci/unit.sh`. Cloud deployment scripts, Vertex
submission wrappers and one-off data-science scripts are outside the service coverage denominator;
Vertex compilation and Kubernetes schema validation are separate checks. See the
[module/function gap inventory](evidence/ms5/coverage-gaps.md), rather than treating coverage as
proof of live model quality or successful cloud deployment.

## HTTP backend flow without Docker

Install the locked dependencies into both service virtual environments first
(uv sync --frozen in each service directory), then from the repository root:

~~~bash
python3 tests/run_backend_smoke.py
~~~

The harness starts the real gateway and interview-rag app in separate processes,
uses deterministic inference/audio/visual fixtures, runs the new HTTP integration
and backend system tests, then stops processes and removes temporary test data.
It needs local loopback-port access, but no GCP credentials, Docker or browser.
Only the test data is temporary; production uses the sessions volume or GCS.

## Full Compose integration and system tests

From the repository root:

~~~bash
touch .env
docker compose -f docker-compose.yml -f docker-compose.ci.yml up -d --build \
  postgres api-service audio visual interview-rag frontend
cd tests
uv run --with pytest --with httpx pytest integration -m integration -v
uv run --with pytest --with httpx pytest system/test_practice_flow.py -m system -v
~~~

The API_URL environment variable defaults to http://localhost:8000.
The gateway must run normally; only downstream services use MOCK=1.
The existing integration tests that stop containers need Docker access.
The Postgres integration tests check the `practice_sessions` table directly (`docker compose exec postgres psql`).

Browser system tests (FRONTEND_URL defaults to http://localhost:3000):

~~~bash
cd tests
uv run --with pytest --with pytest-playwright --with httpx playwright install --with-deps chromium
uv run --with pytest --with pytest-playwright --with httpx \
  pytest system/test_user_flows.py -m system -v
~~~

## CI

.github/workflows/ci.yml runs on every push and pull request:

1. Ruff, ESLint and the frontend unit tests (with a coverage report), from `npm ci`; Kubernetes
   manifest validation, the deployment-script unit tests and the Vertex pipeline compile.
2. The JS/Python parity fixtures, regenerated and diffed against the committed ones.
3. Every Python service runs pytest inside its own image (`infra/ci/unit.sh`) on every push and PR,
   with a 70% line-coverage minimum per service and a coverage-gap report; api-service's history
   tests use a real Postgres (`TEST_DATABASE_URL`). The frontend tests also run in a Node image.
4. Docker builds (CI overrides).
5. Real gateway plus mocked downstream Compose stack: HTTP integration and backend
   system tests, then the Playwright browser tests. A missing browser test file fails
   the build instead of being skipped.

All PRs and pushes run all first-party services; the changed-service filter has been removed.
Kubernetes schemas, deployment shell syntax and infrastructure regressions are also checked.
Coverage XML and uncovered-line/function inventories are uploaded per service. Browser screenshots and test results are uploaded
on every run; container logs are printed and saved when a step fails.

## Manual acceptance after frontend integration

With actual Vertex credentials and the normal stack, check sourced questions for at
least two target roles and a company-mode round. Use four distinct answers with a
deliberately weaker one; inspect scores and verified quotations, then confirm the
follow-up is related and distinct. Reopen the same browser after a service restart to
check persistent memory. Edit the resume/job with its latest revision and verify the
next selection uses it. Test deletion ("Delete my history" empties Progress and removes the
answers' results; practice memory is deleted separately) and another browser's isolation.
For an answer over 32 MiB on Cloud Run, check that it uploads (the page uses `POST /uploads`).

Save a frontend screenshot or short demo showing this full user flow for the course.
Do not represent fixture scores or a cross-question score difference as evidence of
real coaching accuracy or measured learning.

## MS5 live acceptance and model delivery

See [MS5](MS5.md) for GKE, automatic code/model rollout and scaling. `infra/k8s/smoke.py` uses a
real speaking clip, rejects mocked inference, checks a freshly graded retry and its persisted
comparison, and can reuse its own random test identity across replica changes. Cloud runs and
held-out model metrics are separate from deterministic unit/browser results. Current locally
measured results and remaining evidence are in [the MS5 evidence index](evidence/ms5/README.md).
