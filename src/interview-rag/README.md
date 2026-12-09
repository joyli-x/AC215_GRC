# Interview RAG and LLM service

Select human-authored behavioral questions from JD + resume, then evaluate a recorded
answer's transcript. Gemini on Vertex AI handles profile extraction, query embeddings,
reranking and seven-dimension grading. This service does **not** train or fine-tune a model.

## Company practice (Milestone 3)

The default remains general/role/resume practice. Enable `company_specific` and choose
`microsoft`, `amazon`, or `google` to reserve half the questions for company practice
(round up for odd counts). The web page requests four: two company and two general/role
questions. Both tracks use the JD/resume profile and the hard role gate.

Each company has 15 manually curated references into the original human-authored bank.
These are **company-aligned practice questions, not verified questions asked by those
companies**. They reuse original text, source URLs and vectors; no question was generated
or rewritten by an LLM. One question may fit more than one company. A company result
shows only the selected company's context. The mapping is in `data/company_catalog.json`:

| Company | Guidance used for curation |
|---|---|
| Microsoft | [Interview tips](https://careers.microsoft.com/v2/global/en/hiring-tips/interview-tips.html): learning, collaboration, inclusion and customer perspective |
| Amazon | [Leadership Principles](https://amazon.jobs/content/en/our-workplace/leadership-principles): ownership, customers, decisions and evidence |
| Google | [Structured interviewing](https://rework.withgoogle.com/intl/en/guides/a-guide-to-structured-interviewing-for-better-hiring-practices): role-relevant behavior, reasoning and team impact; the practice themes are our interpretation, not Google's hiring scorecard |

If exclusions exhaust company questions, remaining slots use general questions and
`coverage_summary` explains the shortfall. Code enforces counts, unique text/IDs,
exclusions, company membership, role coverage when available, and at most one situational
question. The general track reserves role questions when available; company questions
may be broadly applicable behavioral questions. Invalid reranking falls back to retrieval
and these rules, with the fallback identified in the response.

## Local setup and checks

The deployed service was verified with `gemini-3.8-flash` for generation and
`gemini-embedding-001` for embeddings. The generation default was migrated after
`gemini-2.5-flash` retired; historical output files retain their original model names.
[Model lifecycle](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/learn/model-versions).

Python 3.12, uv. Run from `src/interview-rag`:

```bash
uv sync --frozen
GOOGLE_CLOUD_PROJECT=dummy uv run pytest -q
uv run python evaluate.py --mode offline --output outputs/offline-evaluation.json
uv run gunicorn --bind 127.0.0.1:8090 main:app
```

No credentials are needed for tests, the local question bank, `/health`,
`/v1/companies` or `/v1/questions/similar` (it uses the bank's stored vectors). Without them
`/v1/questions/select` and `/v1/answers/evaluate` return 500 (no Gemini), so in the app
question selection, practice rounds and grading fail. Tests mock model calls; CI also installs the
`pipeline` group (`uv sync --frozen --all-groups`) so the Vertex pipeline compile test runs.
Port 8090 is the one Docker Compose publishes and api-service's default `RAG_URL`. Offline evaluation reuses seed vectors from
the bank and deterministic ordering: **it does not measure semantic or LLM quality**.

For real selection/grading, authenticate to the team's project first:

```bash
gcloud auth login
gcloud auth application-default login
gcloud auth application-default set-quota-project ac215-peter
export GOOGLE_CLOUD_PROJECT=ac215-peter
export GOOGLE_CLOUD_LOCATION=global
```

For the complete local app, keep the existing root `.env` and external service-account
key setup and run `docker compose up -d --build`. The vector loader reads v2 and needs no
model calls. Cloud Run uses its attached service account and the in-memory retrieval
path, avoiding a separate persistent ChromaDB service for this small bank.

## API contract

All POST bodies must be JSON objects. `X-Request-ID` is accepted or generated and echoed
in the response. `X-Session-ID` optionally links answer evaluation with the gateway session.

| Endpoint | Input / output |
|---|---|
| `GET /health` | Bank validation, version/model metadata, vector-store status. This does **not** test Vertex credentials or model availability. |
| `GET /v1/companies` | `companies[]`: id, name, focus, question_count, provenance, guidance_url, notice |
| `GET /v1/question-bank/stats` | Bank metadata and counts by role |
| `POST /v1/questions/select` | JD + resume → candidate_profile, questions, coverage_summary, company_mode, bank_version, models, request_id |
| `POST /v1/answers/evaluate` | Question + answer → evaluation, rubric, company_context, model, bank_version, request_id |
| `POST /v1/questions/similar` | Canonical question ID + target_dimension + profile/exclusions → sourced distinct related question + exercise instruction |
| `POST /v1/rag/query` | Deprecated, HTTP 410 |

Selection request (omit company fields to preserve the default):

```json
{
  "job_description": "Backend engineer building reliable APIs...",
  "resume_text": "I built a Python service...",
  "num_questions": 4,
  "exclude_question_ids": [],
  "company_specific": true,
  "company": "amazon"
}
```

`num_questions`: integer 1–6, default 4. `exclude_question_ids`: up to 2,000 strings.
`company_specific`: boolean, default false; a supported company is required when true.
When false, `company` is ignored, including any company name mentioned in the JD.
A question includes its canonical text, ID, source URL, competencies, selection reason,
`selection_track` (`general`/`company`), and optional `company_context`. No vectors are returned.
`company_mode` reports requested and actual company counts.

Evaluation request:

```json
{
  "question_id": "ucb_01fa0e13613e",
  "answer_text": "I helped a teammate unblock the release...",
  "company_specific": true,
  "company": "amazon",
  "delivery_signals": {"speaking_rate_wpm": 140}
}
```

Alternatively provide `question` as text or an object. If an ID is provided, canonical
bank metadata wins over client-supplied question text. Company IDs must match catalog
membership when grading a bank question. The gateway carries the selected question's
company context through `/analyze`; changing the company dropdown later does not change
that question's grading context.

`evaluation.scores` has exactly seven integer 1–5 values: relevance, structure,
specificity, individual_contribution, evidence, reflection, concision. It also returns
strengths, content_feedback, delivery_feedback, company_feedback, uncertainty,
highest_priority_weakness, retry_instruction and recommended_follow_up.
Only exact answer substrings with a valid rubric dimension survive in `evidence`.
`evidence_validation` reports kept/discarded quotes and unsupported score dimensions;
scores lacking verified quotes are marked provisional in uncertainty. Quotes being
verified does not prove the entire model judgment is correct. Delivery feedback is
suppressed without measured delivery signals; company feedback is suppressed outside
company mode. Company feedback is practice guidance, not a hiring prediction.

Errors: 400 invalid input; 404 unknown question ID; 422 insufficient distinct matching
questions; 502 malformed model output/upstream rejection; 503 model rate limit or
server failure; 504 model timeout. SDK calls have a 60-second per-attempt timeout and
up to three attempts. A reranking outage degrades to deterministic selection after
retrieval succeeds. A profile, embedding or grading outage returns an error.

## Versioned question-bank workflow

The original `questions-v1.json.gz` stays intact. Sources remain UC Berkeley (387),
Beatview (587), Division50 (26). v2 contains the same 1,000 questions/vectors plus
company memberships, guidance provenance, content hash and reuse counts.

```bash
uv run python bank_workflow.py
# From repository root, after intentionally changing/rebuilding data:
python scripts/make_manifest.py --root src/interview-rag/data --version questions-v2 --notes 'Company practice catalog'
python scripts/make_manifest.py --root src/interview-rag/data --check
```

Rebuilding v2 is deterministic. Vectors are reused only for identical embedding text,
model and dimension. New/changed embedding inputs need `--project` and real credentials.
Changing the embedding model requires rebuilding **all** embeddings and selecting a new
bank version. Later dataset edits must bump the version rather than overwrite v2.
The older source scraper `build_question_bank.py` rebuilds v1; company preparation is
a separate step, so it cannot silently erase the catalog. ChromaDB stores company and
role flags; tests compare actual v2 retrieval with the in-memory implementation.

## Practice rounds and coaching memory (MS4 backend)

The gateway owns durable learner documents and server-side scores; this RAG service
remains stateless. Selection/evaluation accept optional `memory_context` containing
known rubric names in `recurring_weaknesses` and `consistent_strengths`. Free-form
historical instructions are excluded. Grading uses the current answer alone; history
personalizes coaching. Similar-question retrieval reuses the original bank vector,
preserves role/exclusion rules and sources, and targets the weak dimension without
generating new question text. ChromaDB and local retrieval are tested for parity.

Contracts, ranking, storage and frontend handoff: [LLM_RAG_MS4.md](../../docs/LLM_RAG_MS4.md).
Validation commands and limitations: [TESTING.md](../../docs/TESTING.md).

## Deployment, pipeline and monitoring

See [MS3.md](MS3.md) for Cloud Run deployment, immutable pipeline images, real model
checks, IAM, log queries, and the remaining cloud evidence checklist. Cloud settings
follow `ms3-platform`'s shared project `ac215-peter`; this branch does not merge or replace
the teammates' audio/visual or platform changes.
