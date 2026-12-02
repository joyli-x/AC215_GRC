# Testing

## Strategy and boundaries

Tests distinguish deterministic behavior from live model quality.

- Service unit/API tests: actual FastAPI/Flask handlers, mocked external calls,
  a real versioned question bank, ChromaDB/local retrieval parity, quote validation,
  malformed input, role/company filters, incomplete rounds, ownership, retries,
  deletion and concurrent local/GCS document updates.
- HTTP integration: actual gateway calls the running downstream services and stores
  learner state; downstream inference uses deterministic fixtures in CI.
- Backend system: select four questions, submit four recordings, select the lowest
  content-score answer, retrieve a different practice question, submit its answer,
  compare the target dimension, reload memory in a new HTTP client, reuse the profile
  in another round, check isolation, then delete memory.
- Frontend unit (src/frontend/tests/logic.test.js, Node's built-in test runner, no
  dependencies): the page's pure logic in src/frontend/logic.js. Reading an /analyze
  result (fillers per minute, content mean, gaze fallback), look-aways (a missing face is
  not looking away; glances under 6 s are not an exercise), choosing at most two
  exercises, turning POST /sessions/{id}/followups items into cards, goal checks
  (met / not yet / not measurable) and before/after verdicts.
- Browser system (tests/system/test_user_flows.py, Playwright + Chromium): drives the real
  page at http://localhost:3000 through nginx → api-service → postgres. Covers: choose a
  question → upload an answer → results → retry → before/after comparison → Progress (two
  saved answers, retry marked) → reopen from history; an exercise starts a retry with a goal;
  the Progress empty state; a failed upload keeps the answer and "Try the upload again" works;
  "We couldn't see your face" and the partial-result notice (/api/analyze answered with an
  edited sample via page.route); the consent withdrawal code in Settings; deleting history.
  Each test uses a fresh browser context, so its own anonymous browser id and history.
  Screenshots of each screen go to tests/system/screenshots/ (a CI artifact).
- Live Gemini quality and cloud persistence/deployment require separate acceptance
  evidence. Mock-mode success is not model-quality evidence.

No tests require actual resumes, API keys or real interview videos.

## Service checks and coverage

Python 3.12 and uv are required. From the repository root:

~~~bash
uv run --project src/api-service --frozen --with pytest-cov pytest \
  src/api-service/tests \
  --cov=main --cov=practice --cov=learner_store --cov=learner_memory \
  --cov-report=term-missing --cov-report=xml --cov-fail-under=50
~~~

For service tests, running from each service folder is the simplest way to ensure
pytest uses that service's module path:

~~~bash
cd src/api-service
uv sync --frozen
uv run --with pytest-cov pytest \
  --cov=main --cov=practice --cov=learner_store --cov=learner_memory \
  --cov-report=term-missing --cov-report=xml --cov-fail-under=50
~~~

~~~bash
cd src/interview-rag
uv sync --frozen
uv run --with pytest-cov pytest \
  --cov=main --cov=selection --cov=vector_store --cov=observability --cov=mock \
  --cov=personalization --cov-report=term-missing --cov-report=xml --cov-fail-under=50
~~~

From the repository root, lint Python with:

~~~bash
uvx ruff check .
~~~

Frontend lint and unit tests (Node 20 or newer):

~~~bash
cd src/frontend
npm install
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

The optional pipeline compilation test uses pytest.importorskip when kfp is absent.
To exercise it locally, sync the pipeline group in interview-rag as well.
Coverage includes all new runtime modules; no new module is excluded to inflate results.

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
The legacy Postgres-specific integration test may skip until its sessions table exists.

Browser system tests (FRONTEND_URL defaults to http://localhost:3000):

~~~bash
cd tests
uv run --with pytest --with pytest-playwright --with httpx playwright install --with-deps chromium
uv run --with pytest --with pytest-playwright --with httpx \
  pytest system/test_user_flows.py -m system -v
~~~

## CI

.github/workflows/ci.yml runs on every push and pull request:

1. Ruff, ESLint and the frontend unit tests (with a coverage report).
2. Service-specific pytest jobs, coverage XML artifacts and a 50% minimum per service.
   New API memory/round modules and RAG personalization are explicitly in coverage.
3. Docker builds.
4. Real gateway plus mocked downstream Compose stack: HTTP integration and backend
   system tests, then the Playwright browser tests. A missing browser test file fails
   the build instead of being skipped.

Main/milestone4 pushes run every service. PRs use the existing changed-service filter;
a shared CI/Compose change runs all services. Test output appears in job logs.
Coverage XML is uploaded per service. Browser screenshots and test results are uploaded
on every run; container logs are printed and saved when a step fails.

## Manual acceptance after frontend integration

With actual Vertex credentials and the normal stack, check sourced questions for at
least two target roles and a company-mode round. Use four distinct answers with a
deliberately weaker one; inspect scores and verified quotations, then confirm the
follow-up is related and distinct. Reopen the same browser after a service restart to
check persistent memory. Edit the resume/job with its latest revision and verify the
next selection uses it. Test deletion and another browser's isolation.

Save a frontend screenshot or short demo showing this full user flow for the course.
Do not represent fixture scores or a cross-question score difference as evidence of
real coaching accuracy or measured learning.
