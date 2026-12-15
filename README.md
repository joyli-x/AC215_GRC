# Interview Practice (AC215 GRC)

A mock-interview coach. Paste a job description and your résumé, get behavioral questions picked for that role,
record an answer, and get feedback on **what you said** (rubric-based content scores from Gemini) and **how you said
it** (pace, fillers, pauses, pitch, eye contact, lighting). Practice rounds, follow-up exercises and progress
tracking build on that.

**Live app**

| Where | URL | How it gets updated |
|---|---|---|
| GKE Autopilot cluster `grc-ms5` (us-central1) | https://8-232-135-18.nip.io | automatically after every green CI run on `main` (`deploy.yml`) |
| Cloud Run (MS3/MS4 deployment, kept) | https://frontend-ffhi3dlfja-uc.a.run.app | by hand with `infra/deploy_*.sh` |

## Milestones

### MS2: every component in its own container

- Six containers (api-service, audio, visual, interview-rag, ChromaDB, Postgres) started with one `docker compose up`.
- One full run from 2026-10-19 (sample JD/résumé, clip `long_pause.webm`): request, questions, analysis, logs and
  running containers in [`docs/evidence/`](docs/evidence/) (`01_…`–`04_…`, `compose_ps.txt`, `running_instances.png`).
- MS2 page screenshots (since replaced by the MS4 frontend): [`docs/mockup/`](docs/mockup/).

### MS3: experiments, training, pipelines, Cloud Run

| What | Result | Where |
|---|---|---|
| Audio experiments (W&B `benzyl/grc-audio`) | Whisper `base` vs `small.en`, disfluency prompt, pause/filler sweep with leave-one-speaker-out (threshold 0.3 s → 0.4 s), technical-vocabulary prompt. Kept `base` (filler recall 0.62 vs 0.38, 1.7× faster) | [`src/audio/eval/EXPERIMENTS.md`](src/audio/eval/EXPERIMENTS.md) |
| Gaze classifier on Vertex AI (W&B `benzyl/grc-training`) | Replaces the fixed 12°/15° eye-contact rule; 7 people, leave-one-person-out. Best model: balanced accuracy 0.73 vs 0.62 for the rule. **Not promoted**: 2.2 false "looked away" flags/min against a limit of 0.2. Runs in shadow mode next to the rule | [`docs/ms3_gaze_and_visual.md`](docs/ms3_gaze_and_visual.md), [`src/training/`](src/training/README.md) |
| Vertex AI Pipelines | Gaze: build table → train 3 configs → gate (2026-11-13, 5/5 steps, no model promoted). Question bank: preprocess → embed → live Gemini evaluation (2026-11-09) | [`src/training/GAZE_RUNBOOK.md`](src/training/GAZE_RUNBOOK.md), [`src/interview-rag/MS3.md`](src/interview-rag/MS3.md) |
| Cloud Run | All services deployed (audio, visual, interview-rag private; api-service and frontend public); one real answer analyzed end to end on 2026-11-13 | [`docs/evidence/ms3/cloud_full_analyze.json`](docs/evidence/ms3/cloud_full_analyze.json), [RAG cloud validation](docs/evidence/ms3/rag/cloud_validation.md) |
| RAG/LLM | Microsoft/Amazon/Google practice (15 curated questions each), validated selection and grading, transcript quote checks, structured logs | [`src/interview-rag/README.md`](src/interview-rag/README.md) |
| Monitoring | One JSON log line per stage per service in Cloud Logging | [Monitoring](#monitoring) |
| Consented training data | Optional one-minute calibration task in the app becomes labelled gaze data; withdrawable | [`docs/gaze_training_data.md`](docs/gaze_training_data.md) |

All MS3 screenshots and logs: [`docs/evidence/ms3/`](docs/evidence/ms3/).

### MS4: frontend, saved sessions, CI and tests

| What | Where |
|---|---|
| Design document (screens, architecture, data flow, sequence diagrams, API contract) | [`docs/DESIGN.md`](docs/DESIGN.md) |
| Frontend: own nginx container on :3000; Home, Record, Results, Follow-up, Drills, Progress, Settings; loading, error, empty and partial states | [`src/frontend/`](src/frontend/README.md) |
| Saved sessions and progress in Postgres, keyed by a salted HMAC of an HttpOnly browser cookie (no accounts) | `src/api-service/sessions_db.py`, `identity.py` |
| Practice rounds with learner memory and a follow-up on the weakest answer | [`docs/LLM_RAG_MS4.md`](docs/LLM_RAG_MS4.md) |
| CI on every push and PR: ruff + ESLint, per-service pytest with a 70% coverage floor, image builds, compose integration and browser system tests | [`.github/workflows/ci.yml`](.github/workflows/ci.yml), [`docs/DESIGN_CI_and_sequence.md`](docs/DESIGN_CI_and_sequence.md) |
| Unit, integration and system tests | [`docs/TESTING.md`](docs/TESTING.md) |
| Screenshots of every screen and state, plus a green CI run | [`docs/evidence/ms4/`](docs/evidence/ms4/README.md) |

`cd.yml` (Cloud Run deploy on push to `main`) exists but is skipped: its repository variables were never set, so
Cloud Run is redeployed by hand. MS5 replaced it with the GKE workflow below.

### MS5: Kubernetes, CI/CD, automated ML workflow

Full runbook: [`docs/MS5.md`](docs/MS5.md). Evidence: [`docs/evidence/ms5/`](docs/evidence/ms5/README.md).

- **Kubernetes.** GKE Autopilot cluster `grc-ms5`, first deployed 2026-12-13 with `infra/k8s/bootstrap.sh` +
  `deploy.sh`; images deployed by digest, live smoke test passed with real inference
  ([`gke/release/`](docs/evidence/ms5/gke/release/)). Only the frontend is behind the Ingress; Postgres and Chroma are
  StatefulSets with PVCs; Google access via Workload Identity (no key files).
- **Scaling.** `infra/k8s/scale.sh` scaled api-service 1 → 3 → 1; requests reached all three pods and saved history
  and retry chains survived each step ([`gke/scaling/`](docs/evidence/ms5/gke/scaling/): commands, pods, requests).
- **CI.** Runs on every push and PR (public repo): unit tests in every service image, API integration and browser
  system tests, ≥70% line coverage per backend service, uncovered functions listed in
  [`coverage-gaps.md`](docs/evidence/ms5/coverage-gaps.md).
- **CD to GKE.** `deploy.yml` deploys the exact commit that passed CI on `main`. First automatic run: after PR #46
  merged (`d104a46`, 2026-12-14), run
  [49220159451](https://github.com/joyli-x/AC215_GRC/actions/runs/49220159451) succeeded; later merges deploy the
  same way.
- **Automated retraining.** `retrain.yml` runs after each green `main` CI and daily (cron). It trains only if the
  hash of the consented inputs or the training source version changed since `last_evaluated.json`; otherwise it
  stops. App users' calibration sessions count **only after a reviewer approves them** in `approved_sessions.json`;
  without approval, training uses the curated team data alone.
- **Gated release.** First automatic run
  ([49220159685](https://github.com/joyli-x/AC215_GRC/actions/runs/49220159685)) submitted a real Vertex AI
  pipeline (preprocess → train → held-out evaluation → gate;
  `gs://ac215-grc-ml/training/gaze/pipeline_runs/d104a464b18ac4a3fd73622184d78bfe93ba6406-20261214-053420`). The gate
  returned `approved=false`, so promotion was skipped and production keeps the 12°/15° rule. Gate thresholds:
  `src/training/configs/promotion.yaml` (≥5 held-out people, ≤0.2 false flags/min, ≥0.10 recall gain, …).
- **Frontend.** Live eye-contact and lighting hints while recording (in the browser, frames not uploaded), think
  time and countdown, answer notes, video review with jump-to moments, pace chart and hedging words, exercise
  popups, random questions, phone/tablet layouts, dark mode. Details: [`src/frontend/README.md`](src/frontend/README.md).

## Architecture

```text
Browser ──► frontend (nginx: the page; /api/* ──► api-service, the gateway API)
               ├── POST /questions ──► interview-rag ──► ChromaDB (1,000 questions)
               │                          └─ Gemini on Vertex AI (profile, embeddings, rerank, grading)
               └── POST /analyze
                     1. stores the video (./sessions locally, gs://ac215-grc-sessions in the cloud)
                     2. audio and visual run in parallel on it
                     3. interview-rag grades the transcript + delivery signals
                     4. returns one JSON result; saves it and one history row in Postgres
```

| Service | Folder | What it does | Local port |
|---|---|---|---|
| `api-service` | `src/api-service` | Gateway API: calls the other services, keeps history and practice memory | 8000 |
| `audio` | `src/audio` | WhisperX transcript, words/min, fillers, pauses, pitch (Praat) | 8002 |
| `visual` | `src/visual` | MediaPipe Face Landmarker: gaze, head pose, expression, video quality | internal |
| `interview-rag` | `src/interview-rag` | Question selection (retrieval + rerank) and grading | 8090 |
| `chromadb`, `postgres` | images | Vector DB; saved sessions | 8001, 5432 |
| `frontend` | `src/frontend` | nginx: the page, `/api` → api-service | 3000 |

JSON contracts between services: `templates/`. Each service has its own `Dockerfile`, `uv.lock`, `README.md`, `tests/`.

## Setup (local)

**Prerequisites:** Docker Desktop (or Engine + Compose v2), git; for real Gemini calls, a GCP service-account key
with Vertex AI access. `uv` only for tests outside Docker.

```bash
git clone https://github.com/joyli-x/AC215_GRC.git && cd AC215_GRC
docker compose up -d --build        # app: http://localhost:3000, API: http://localhost:8000/docs
```

For real question selection and grading, put the key **next to** the repo (`../secrets/<key-file>.json`, never
inside it) and create a git-ignored `.env`:

```bash
GOOGLE_CLOUD_PROJECT=<your-gcp-project-id>
GCP_KEY_FILE=<key-file>.json
```

Without the key, recording, speech analysis, eye contact, lighting, drills, Progress and the sample result work;
question selection, practice rounds and grading fail ("grading unavailable"). For a click-through demo with fixed
example data: `docker compose -f docker-compose.yml -f docker-compose.ci.yml up -d --build`.

First start is slow: audio downloads the Whisper models (cached in the `whisper_cache` volume afterwards).

## Deployment

**GKE (MS5).** One-time `bash infra/k8s/bootstrap.sh` (cluster, identities, GitHub Workload Identity), then
`build.sh` + `deploy.sh`; `scale.sh` runs the scaling demo. After that, merges to `main` deploy automatically.
Commands and variables: [`docs/MS5.md`](docs/MS5.md).

**Cloud Run (MS3/MS4, by hand; redeploy = run again).**

| Service | Command | Notes |
|---|---|---|
| interview-rag | `src/interview-rag/deploy.sh` | private; [`MS3.md`](src/interview-rag/MS3.md) |
| audio | `PROJECT=... REGION=... REPO=grc SA=... bash src/audio/deploy.sh` | private, 4 GiB, concurrency 1 |
| visual | `bash infra/deploy_visual.sh` (`SHADOW_MODEL=gs://…` turns shadow mode on) | private, 4 GiB |
| api-service | `bash infra/deploy_api_service.sh` | public, Cloud SQL `grc-pg`; https://api-service-ffhi3dlfja-uc.a.run.app |
| frontend | `bash infra/deploy_frontend.sh` (after api-service) | public; https://frontend-ffhi3dlfja-uc.a.run.app |

Shared GCP setup (buckets, registry, service accounts, secrets): [`infra/README.md`](infra/README.md).

**Training and pipelines by hand.** From `src/training/`: `./submit.sh <config>` (one Vertex custom job) or
`PROJECT=ac215-peter BUCKET=ac215-grc-ml REPO=grc ./run_pipeline.sh <inputs version>` (full gaze pipeline). The W&B
key comes from Secret Manager. See [`src/training/README.md`](src/training/README.md).

## Usage

**In the app:** Home (match a question to a JD + résumé, start a four-question round, a random question, or your
own) → Record (record or upload; optional eye-contact calibration) → Results (content scores, transcript, speech,
eye contact, next steps) → Follow-up exercise with one goal → Progress (trends, past answers). Sample inputs:
`src/interview-rag/examples/airbnb_data_scientist_jd.txt`, `resume_jordan_lee.md`.

**The API** (`/api` on either deployment, or `http://localhost:8000`; live reference at `/docs`). Identity is one
HttpOnly cookie, `grc_learner`; with curl keep a cookie jar.

| Request | Returns |
|---|---|
| `GET /health` | service status, storage, history backend |
| `POST /questions` `{job_description, resume_text, num_questions}` | selected questions + candidate profile |
| `POST /analyze` (multipart `video` or `upload_id`; optional `question_text`, `parent_session_id`) | audio, visual, delivery signals, grading |
| `POST /uploads` | signed URL for videos over 32 MiB (cloud only) |
| `GET /sessions`, `GET /progress`, `DELETE /sessions` | this browser's history and trends |
| `POST /sessions/{id}/consent`, `/calibration`, `POST /consent/withdraw` | consented gaze data ([contract](docs/gaze_training_data.md)) |

```bash
BASE=https://8-232-135-18.nip.io/api       # or http://localhost:8000
curl -s $BASE/health
curl -s -c jar -b jar -X POST $BASE/questions -H 'content-type: application/json' \
  -d @docs/evidence/01_questions_request.json
curl -s -c jar -b jar -X POST $BASE/analyze -F video=@data/clips/long_pause.webm \
  -F question_text="Tell me about a time you led a migration."
```

If audio or visual is down, `/analyze` still returns `200` with `status: "partial"`; `502` only when both fail.
All endpoints and error codes: [`src/api-service/README.md`](src/api-service/README.md);
failure behaviour: [`docs/FAILURE_MODES.md`](docs/FAILURE_MODES.md).

## Monitoring

Every service logs one JSON line per stage (`service`, `stage`, `duration_ms`, `status`, `session_id`) to Cloud
Logging. In [Logs Explorer](https://console.cloud.google.com/logs/query?project=ac215-peter): filter
`jsonPayload.session_id="<id>"` for one answer across services, add `severity>=ERROR` for errors, or
`jsonPayload.stage="shadow"` on visual for model-vs-rule comparisons.

## Data and model versions

| Container | Data / model | Version record |
|---|---|---|
| `interview-rag` | 1,000 human-written questions + company mappings; `gemini-embedding-001`, `gemini-3.8-flash` | `src/interview-rag/data/MANIFEST.json` (`questions-v2`, hash `d593f1b6377428af`) |
| `audio` | Labelled eval clips (DVC, `gs://ac215_grc`); Whisper `base` via WhisperX | `data.dvc` md5 per run in `EXPERIMENTS.md`; `src/audio/uv.lock` |
| `visual` | MediaPipe `face_landmarker` float16 v1 | downloaded at image build |
| `training` | Gaze inputs `gs://ac215-grc-ml/training/gaze/inputs/<version>/`; each run records data SHA-256 and git commit | `run_info.json`, W&B, per-run `release.json` |
| `visual` (gaze model) | Production uses the 12°/15° rule; no model has passed the gate yet | `gs://ac215-grc-ml/training/gaze/registry/` |

## Tests

```bash
cd src/<service> && uv sync && uv run pytest     # api-service, interview-rag, audio, visual, training
```

CI runs these in each service's image with coverage, plus integration and browser system tests against the compose
stack: [`docs/TESTING.md`](docs/TESTING.md).

## Known issues and limitations

- **No gaze model in production yet.** Real candidates have failed the fixed gate on false alarms; more labelled
  eye-contact data is needed. Gemini is used as a managed API, not fine-tuned.
- **App-collected training data needs a reviewer.** Consented calibration sessions are not used until approved in
  `approved_sessions.json`.
- **GKE uses a nip.io hostname** for HTTPS, not a custom domain. Postgres and Chroma are single-instance
  StatefulSets, not highly available.
- **Two deployments.** Cloud Run is not auto-deployed (`cd.yml` is skipped) and can lag behind GKE.
- Without the GCP key, everything that calls Gemini fails locally (see Setup).
- Apple Silicon: `torchcodec` uses 0.17 on Linux ARM (no 0.7.0 wheel); only a pyannote dependency.
- The audio image needs about 4 GB of free Docker disk.

## Repository layout

```text
src/frontend/  src/api-service/  src/audio/  src/visual/  src/interview-rag/   the services
src/training/        gaze trainer, Vertex pipeline, promotion gate, release
infra/               GCP setup, Cloud Run deploy scripts; infra/k8s/ for GKE (bootstrap, build, deploy, scale)
.github/workflows/   ci.yml, deploy.yml (GKE), retrain.yml (gaze model), cd.yml (Cloud Run, skipped)
templates/           JSON contracts between services
docs/                design, MS5 runbook, testing, failure modes; docs/evidence/ per milestone
docker-compose.yml   the whole app locally
```
