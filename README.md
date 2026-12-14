# Interview Practice (AC215 GRC)

A mock-interview coach. You paste a job description and your résumé, get behavioral questions picked
for that role, record an answer, and get feedback on **what you said** (content scores from a rubric)
and **how you said it** (pace, fillers, pauses, pitch, gaze, face visibility).

Milestone 2: every component runs in its own container, and one command starts the whole app.

Milestone 3 RAG/LLM implementation adds optional Microsoft/Amazon/Google practice (15
curated questions per company), validated selection/grading, structured logs, a private
Cloud Run deploy script, and a training-free Vertex AI preprocessing/evaluation pipeline.
See [RAG setup and API](src/interview-rag/README.md) and [MS3 deployment and acceptance](src/interview-rag/MS3.md).
Real Gemini selection/grading, private Cloud Run deployment, a public RAG preview and a
successful three-step Vertex AI Pipeline were verified on November 9, 2026 (ET); see
[cloud acceptance evidence](docs/evidence/ms3/rag/cloud_validation.md). That RAG-only preview is
retired: real question selection and grading now run in [the app](https://frontend-ffhi3dlfja-uc.a.run.app)
(deployed with `infra/deploy_frontend.sh`), together with the audio and visual analysis.

## Milestone 5

| The milestone asks for | Where it is |
|---|---|
| Prerequisites and setup | [Setup](#setup) and [Run](#run) (one `docker compose up`) |
| Deployment instructions | Kubernetes (GKE): [`docs/MS5.md`](docs/MS5.md). Cloud Run (the live app): [Deploy and redeploy](#deploy-and-redeploy), [`docs/CD.md`](docs/CD.md) |
| Usage and examples | The app: https://frontend-ffhi3dlfja-uc.a.run.app · the API: [Use the API](#use-the-api) |
| Known issues and limitations | [Known issues](#known-issues) |
| Scaling commands and logs | `infra/k8s/scale.sh` (1 → 3 → 1 API replicas), described in [`docs/MS5.md`](docs/MS5.md#application-deployment-and-scaling) |
| CI/CD and the 70% coverage gate | `.github/workflows/ci.yml`, `deploy.yml`; [`docs/TESTING.md`](docs/TESTING.md); what is not tested: [`coverage-gaps.md`](docs/evidence/ms5/coverage-gaps.md) |
| ML workflow, retraining and the promotion thresholds | `.github/workflows/retrain.yml`, `src/training/configs/promotion.yaml`; [`docs/MS5.md`](docs/MS5.md#automated-ml-workflow) |

### Frontend changes

Kubernetes deployment, full-service CI with a 70% backend line-coverage gate, automatic main
deployment and gated gaze-model retraining/release are documented in [the MS5 runbook](docs/MS5.md).
See [validation and outstanding cloud evidence](docs/evidence/ms5/README.md) for what has actually
been exercised. The existing Cloud Run setup and earlier frontend work below are retained.

| Change | What the user sees | Where |
|---|---|---|
| Live eye-contact hint | While recording, a ring around the camera preview turns green when you look at the camera, amber after about a second of looking away, dashed when your face is out of view. Runs in the browser with the same model file and on-camera rule (12°/15°) as the visual service; frames are not uploaded. Can be turned off; if the model can't load, recording works as before | `src/frontend/live-gaze.js`, `gaze.js` |
| Live lighting hint | A chip on the preview names the problem and the fix (e.g. "Bright light behind you: face the light or close the blind"). Same rule as the analysis, checked about once a second, shown only after it holds for several checks | `src/frontend/lighting.js` |
| Better lighting check in the analysis | Thresholds re-calibrated on the team's clips, with two new rules so a shadowed-eye face or a white wall isn't flagged; the results page lists each lighting problem with how much of the video it affected and a fix | [`docs/lighting_calibration.md`](docs/lighting_calibration.md), `src/visual/scripts/video_quality.py` |
| Think time and countdown | "Start recording" shows the question with time to think (15 s to 2 min, or none; skippable; kept for every question), then 3-2-1, like a real interview | `src/frontend/app.js`, `logic.js` |
| More questions in one sitting | "Try a different question" on Results goes straight to a new question you haven't answered yet | `src/frontend/app.js` |
| Recording desk | The Record page shows the question as a card, a think-time card and the camera side by side; a ring empties around the think-time clock and each 3-2-1 (on retries too) | `src/frontend/index.html`, `app.js`, `styles.css` |
| Notes on your answer | Results opens with a page of notes: one thing to keep, a line per skill with the weakest marked, and the next exercise pinned; the full feedback follows | `src/frontend/app.js`, `logic.js` (`answerNotes`) |
| Random question | "Try a random question" on Home (three short rows that open one at a time, so Home fits a laptop screen) starts with a behavioral question you haven't answered yet, from a built-in list | `src/frontend/app.js`, `logic.js` |
| Exercises as popups | A retry, drill or follow-up opens in a popup over the page it came from (tips you can hide, last time's numbers beside it); right after its answer, the goal result pops up first | `src/frontend/index.html`, `app.js`, `styles.css` |
| Keep going | "Keep going" on a missed goal starts the same exercise again, measured from where you got to, on a new question picked at random (Home's list, then the interviewer's follow-up, then a built-in bank) until the goal is met | `src/frontend/app.js`, `logic.js` |
| Review your video | Optional on Results: watch the answer back with its look-aways, filler words and long pauses as moments to jump to | `src/frontend/app.js`, `logic.js` (`reviewMoments`) |
| Goal met | The goal card shows before → after big, with a short burst | `src/frontend/app.js`, `styles.css` |
| Pace over time, hedging words | Speech card: a chart of words per minute through the answer (same definition as the Speaking rate tile) and the hedging words you used ("I think", "kind of"), marked in the transcript | `src/frontend/logic.js` (`paceSeries`, `findHedges`) |
| Analysis steps | "Analyzing your answer" shows upload (measured), speech, eye contact and grading (estimated) instead of one spinner | `src/frontend/progress.js` |
| Notebook look | Cream paper, serif headings and folder tabs on every page; Home's three ways to start open one at a time, with the résumé and job description open first | `src/frontend/index.html`, `styles.css` |
| Record screen | The question leads the page, the camera sits in the middle, and a side panel holds think time, live hints, "Hide my video" and "Audio only" (microphone alone; that answer gets no eye-contact feedback), remembered if you ask. The same two switches are in the exercise popup | `src/frontend/index.html`, `app.js` |
| Re-roll | A round arrow beside a random question swaps it for another without leaving the page | `src/frontend/app.js` |
| Progress charts | Each skill's chart has a value axis and dates; speaking rate shows the ideal 120–160 words-per-minute range | `src/frontend/app.js` (`sparkline`) |
| Settings | Think time, coaching tips and live hints can be set in Settings as well as on the Record screen | `src/frontend/index.html`, `app.js` |
| Phones and tablets | Every page lays out in one column on a narrow screen; the tabs share the width and the camera box stands upright | `src/frontend/styles.css` (last block) |
| New look | Logo, landing hero ("Start practicing", "See a sample result"), one colour per skill, dark mode (follows the system, remembered when toggled) | `src/frontend/index.html`, `styles.css` |

Unit tests compare the JavaScript gaze and lighting rules with the Python code on fixture frames
(`src/frontend/tests/`); browser system tests cover each change (`tests/system/test_user_flows.py`).

## Milestone 4: the app, CI and tests

**Run it (no key, no `.env` needed):**

```bash
git clone https://github.com/joyli-x/AC215_GRC.git && cd AC215_GRC
docker compose up -d --build
```

| What | URL |
|---|---|
| App (frontend container, nginx) | http://localhost:3000 |
| API (api-service) | http://localhost:8000, interactive docs at http://localhost:8000/docs |
| Health of every service + database | http://localhost:8000/health |

**Without a GCP key** the app starts, but everything that calls Gemini fails:
- **Works:** recording or uploading an answer; speech analysis (transcript, pace, fillers, pauses, pitch); eye contact and
  lighting; typing your own question (or none); the written drill prompts; next steps on Results (computed in the page);
  Progress and history; eye-contact calibration; the sample result; the company list.
- **Fails:** picking questions from a job description and résumé (Home → *Match a question to a job*, *Try a different
  question*, Drills → questions from the bank), practice rounds and their follow-up, and content grading (Results say
  "grading unavailable"). interview-rag answers `/health` and `/v1/companies` without a key; `/v1/questions/select`
  returns 500.

With the key (Setup below) everything works. For a demo without a key or the speech and face models, add the CI
overrides: `docker compose -f docker-compose.yml -f docker-compose.ci.yml up -d --build`. Then audio, visual and
interview-rag answer with fixed example data (`templates/`), including questions and grades: fine for clicking
through, not real feedback.

**Use it:** Practice (paste a JD and résumé, pick a question, record or upload) → Results (scores, transcript, speech, eye contact, suggested exercises) → retry the weakest area → Progress (trends per skill, reopen past sessions).

**What changed since MS3:**

| MS4 requirement | What we built | Where |
|---|---|---|
| App design | Design document: screens and user flow, solution and technical architecture, data flow, sequence diagrams, API contract, code organization | [`docs/DESIGN.md`](docs/DESIGN.md) |
| Frontend | Its own nginx container on :3000, forwarding `/api` to api-service. Screens: Home (three ways to start, practice rounds), Record (record in the browser or upload, eye-contact calibration), Results, Follow-up exercise, Targeted drills, Progress, Settings; loading, error, empty and partial-result states; Back buttons on every screen | `src/frontend/`, screens and flow in [`docs/DESIGN.md`](docs/DESIGN.md#1-user-interface-and-primary-user-flow) |
| Saved sessions and progress | One row per answer in Postgres, table `practice_sessions` (scores, words/min, fillers/min, pauses, eye contact, retry parent), keyed by a salted HMAC of the browser's HttpOnly `grc_learner` cookie (no accounts); `GET /sessions`, `GET /sessions/{id}`, `GET /progress`, `DELETE /sessions`. Created on first use. Cloud SQL (`grc-pg`) in the cloud | `src/api-service/sessions_db.py`, `identity.py` |
| Follow-up exercises | Practice rounds with persistent learner memory and a follow-up on the weakest answer (content); delivery goals checked against your own first attempt | [`docs/LLM_RAG_MS4.md`](docs/LLM_RAG_MS4.md) |
| Privacy fix from MS3 Q&A | Consent returns a withdrawal code, so consent can be withdrawn without the page | `src/api-service/README.md` |
| CI | GitHub Actions on every push and PR: ruff + ESLint (`npm ci` from the lockfile), per-service pytest on each Dockerfile's Python with coverage (fails under 70%), JS/Python parity fixtures regenerated and diffed, every image builds (plus the production audio image), compose system tests in mock mode | [`.github/workflows/ci.yml`](.github/workflows/ci.yml), [`docs/DESIGN_CI_and_sequence.md`](docs/DESIGN_CI_and_sequence.md) |
| CD | On every push to `main`: deploy api-service, then the frontend, to Cloud Run (Workload Identity Federation, no key). Skipped until the repo variables are set | [`.github/workflows/cd.yml`](.github/workflows/cd.yml), [`docs/CD.md`](docs/CD.md) |
| Automated tests | Unit tests per service, integration tests over HTTP against the running containers (incl. Postgres), system tests of whole user flows | [`docs/TESTING.md`](docs/TESTING.md) |
| Demo | Screenshots of every screen and state, captured by the browser system tests (mock mode) | [`docs/evidence/ms4/`](docs/evidence/ms4/README.md) |

## Milestone 3: what changed since MS2

| MS3 objective | What we built | Where |
|---|---|---|
| **Experiment tracking (W&B)** | Audio experiments logged to W&B (team `benzyl`, project `grc-audio`): disfluency prompt on/off and Whisper `base` vs `small.en`, re-run on a new labelled set (5 clips, 4 speakers, with hand-marked pauses and technical terms); a W&B Sweep of the pause threshold and filler rules checked with leave-one-speaker-out (threshold raised from 0.3 s to 0.4 s); and a technical-vocabulary prompt that fixes "Kenya's neighbor" -> "k-nearest neighbor". Each run records its settings, DVC data version, git commit, seconds per clip and peak memory. We kept `base`: across 4 speakers it caught more filler words than `small.en` (recall 0.62 vs 0.38) at 1.7× the speed and about 60% of the cost; `small.en` was better at technical terms, which the vocabulary prompt recovers more cheaply. | `src/audio/eval/`, results in [`EXPERIMENTS.md`](src/audio/eval/EXPERIMENTS.md) |
| **Serverless training (Vertex AI)** | One config-driven trainer, run as Vertex AI custom jobs and logged to W&B (`benzyl/grc-training`). The model is a **gaze classifier** ("is this person looking at the camera?") trained on our own scripted recordings and compared with the fixed 12°/15° rule, tested on people the model never saw (leave-one-person-out). Three runs succeeded on 2026-11-11: base features, plus expression (blendshape) features, plus blendshapes with class balancing. Result (Vertex AI pipeline run 2026-11-13, 7 people, each held out in turn): the best model, logistic regression on head/eye angles plus eye blendshapes with every person weighted equally, reached **balanced accuracy 0.73 vs 0.62 for the rule** (F1 0.58 vs 0.45) and beat the rule for 6 of 7 people; it recognizes looking down at notes 98% of the time (rule 17%) and reading a script on screen 65% (rule 2%), which the rule treats as eye contact. The promotion gate did **not** promote any model: judged as users would see it, it raised 2.2 false "you looked away" flags per minute of real eye contact against a limit of 0.2, and with only about 3 minutes of labelled eye contact that rate can't yet be measured precisely enough to pass. So the rule stays in production, and a candidate model runs next to it in shadow mode on the visual service, logging where they disagree without users seeing it (`src/training/README.md`, Results). Multi-GPU is not applicable: small scikit-learn models train in seconds on one CPU machine. | [`src/training/`](src/training/README.md) |
| **ML pipeline (Vertex AI Pipelines)** | interview-rag question bank: preprocessing → embeddings → live Gemini evaluation; successful run on 2026-11-09. | [`src/interview-rag/MS3.md`](src/interview-rag/MS3.md) |
| **Serverless deployment (Cloud Run)** | interview-rag (private, attached service account, no key file) and a public preview of the app with real question selection and grading (since retired: the app below does the same); audio service deploy script (4 GiB, concurrency 1, private). visual is deployed (private, 4 GiB, attached service account `visual@`, reads `gs://` clips). The full app (api-service + web page) is deployed publicly and calls audio, visual and interview-rag on Cloud Run with identity tokens; uploads and results live in `gs://ac215-grc-sessions/sessions/<id>/`. One full answer (audio + visual + grading) ran end to end in the cloud on 2026-11-13: `docs/evidence/ms3/cloud_full_analyze.json`. Not deployed: nothing; Docker Compose remains the local dev path. | Deploy table below |
| **Production monitoring** | Services log one JSON line per stage (`service`, `stage`, `duration_ms`, `status`, `session_id`/`request_id`), collected by Cloud Logging; queries documented. | Monitoring section below |
| **Shared cloud setup and integration (platform)** | One idempotent script creates everything the team shares on GCP (APIs, Artifact Registry, sessions + ML buckets, one service account per service plus training and pipeline, W&B and salt secrets, budget alert). api-service stores uploads in Cloud Storage, calls the private services with identity tokens, logs one JSON line per stage, degrades gracefully when a service is down, and has a `MOCK=1` demo mode. New in MS3: consented calibration data for the gaze classifier (`docs/gaze_training_data.md`). | [`infra/`](infra/README.md), [`src/api-service/`](src/api-service/README.md) |
| **Working API** | api-service endpoints documented and tested with the other services mocked; private downstream calls use identity tokens. interview-rag API documented and tested. | [`src/api-service/README.md`](src/api-service/README.md), [`src/interview-rag/README.md`](src/interview-rag/README.md) |

### LLM/RAG changes since MS2:

- Added opt-in practice rounds and durable learner memory: grade all four answers, retrieve a sourced similar question for the lowest-scoring answer, and compare the follow-up's target dimension. Backend APIs and frontend handoff: [`docs/LLM_RAG_MS4.md`](docs/LLM_RAG_MS4.md). The frontend uses them: Home starts a round, every round answer is tracked, and the follow-up opens on the Follow-up page (`src/frontend/README.md`). Testing and course requirements: [`docs/TESTING.md`](docs/TESTING.md).

- Added optional Microsoft, Amazon and Google practice, with 15 questions per company manually mapped to competencies described in official hiring guidance. The default four-question set combines two company questions with two role/résumé-matched questions, excludes previously asked questions and reports insufficient coverage.
- Added company-aware Gemini feedback, score validation, transcript quote verification, error handling and structured logs.
- Added Cloud Run deployment scripts and a Vertex AI Pipeline for question-bank preprocessing, embeddings and live Gemini evaluation; verified real question selection and grading in the cloud.

### Gaze classifier and visual service changes since MS2:

Overview, results and how to run everything: [`docs/ms3_gaze_and_visual.md`](docs/ms3_gaze_and_visual.md).

- **Trained a gaze classifier** to replace the fixed 12°/15° eye-contact rule, on labeled
  recordings from seven people, evaluated with each person held out. The rule treats reading as
  eye contact (desk notes 17%, screen reading 2% recognized); the best model recognizes 98% and
  65%, and is better than the rule for six of seven people.
- **Evaluated it the way users experience it:** sustained look-aways only (never brief glances),
  with false "you looked away" flags per minute of real eye contact, plus a sweep over decision
  settings with an honest estimate on unseen people.
- **Training on Vertex AI**, tracked in W&B with commit, data version, config and seed per run.
- **Vertex AI Pipeline with a promotion gate:** build table → train three configs in parallel →
  gate with rules fixed in advance. It ran on Vertex and rejected all three models for raising too
  many false alarms, so the rule stays live.
- **Visual service on Cloud Run** (private, `deploy.sh`), with `gs://` inputs, a fresh folder per
  request, and one structured log line per stage in Cloud Logging.
- **Shadow mode in production:** the classifier scores every video next to the rule, without
  changing what users see; the comparison is logged and saved per session.
- **Consented training data:** with the user's consent, a guided one-minute calibration task in the
  app (Answer tab) becomes labeled training data automatically: api-service saves the consent and the
  task, visual keeps the measurements (never the video), and `ingest_sessions.py` turns consented
  sessions into new pipeline inputs. Users can withdraw in Settings. Contract:
  [`docs/gaze_training_data.md`](docs/gaze_training_data.md).

### Reproduce a training run

```bash
cd src/training
uv sync && uv run pytest                                        # about 60 tests
uv run python train.py --config configs/demo.yaml --wandb off   # local, synthetic data

# Vertex AI (project ac215-peter). Commit first: submit.sh refuses uncommitted changes.
export PROJECT=ac215-peter BUCKET=ac215-grc-ml REPO=grc \
       SA=training@ac215-peter.iam.gserviceaccount.com WANDB_ENTITY=benzyl
./submit.sh configs/demo.yaml
./submit.sh configs/gaze_blendshapes_balanced.yaml gs://ac215-grc-ml/training/gaze/v2/gaze_frames_raw.csv
```

The W&B key is read from Secret Manager (`wandb-api-key`), never from the repo. Each run saves
`model.joblib`, `metrics.json`, `errors.csv` and `run_info.json` (config, data hash, git commit,
library versions) to `gs://ac215-grc-ml/training/<config>/runs/<commit>-<time>/model/`.
Building the gaze table from recordings, comparing runs and the promotion gate: [`src/training/README.md`](src/training/README.md)
and [`src/training/GAZE_RUNBOOK.md`](src/training/GAZE_RUNBOOK.md). (Use whichever `training/gaze/vN/` table version
exists: `gcloud storage ls gs://ac215-grc-ml/training/gaze/`.)
Audio experiments: [`src/audio/README.md`](src/audio/README.md) section 7.

### Deploy and redeploy

| Service | Command (redeploy = run it again) | Settings | Docs |
|---|---|---|---|
| interview-rag | `src/interview-rag/deploy.sh` | private, attached service account | [`MS3.md`](src/interview-rag/MS3.md) |
| audio | `PROJECT=... REGION=... REPO=grc SA=... bash src/audio/deploy.sh` | 4 GiB, 2 CPU, concurrency 1, timeout 900 s, private | [`src/audio/README.md`](src/audio/README.md) section 10 |
| visual | `bash infra/deploy_visual.sh` (runs `src/visual/deploy.sh`; `SHADOW_MODEL=gs://…` turns shadow mode on, `off` turns it off, unset keeps it) | 4 GiB, 2 CPU, concurrency 1, timeout 900 s, private (api-service only); image tag `<git-sha>-<timestamp>` | [`src/visual/README.md`](src/visual/README.md) |
| api-service (the API behind the app) | `bash infra/deploy_api_service.sh` (`MOCK=1 …` for a demo without the other services) | public, 1 GiB, timeout 3600 s, `SESSIONS_BUCKET=ac215-grc-sessions`, history in Cloud SQL Postgres `grc-pg`, service URLs resolved from Cloud Run, identity token per call; API at https://api-service-ffhi3dlfja-uc.a.run.app | [`infra/README.md`](infra/README.md), [`src/api-service/README.md`](src/api-service/README.md) |
| frontend (the app) | `bash infra/deploy_frontend.sh` (after api-service; forwards `/api` to it) | public, nginx, 512 MiB; live at https://frontend-ffhi3dlfja-uc.a.run.app | [`src/frontend/README.md`](src/frontend/README.md) |

api-service and the frontend also deploy automatically on every push to `main` (`.github/workflows/cd.yml`,
one-time setup in [`docs/CD.md`](docs/CD.md)).

### Run the ML pipeline

Two Vertex AI Pipelines:

- **Gaze classifier** (preprocessing → training → evaluation → promotion gate), the one that includes training:
  from `src/training/`, `PROJECT=ac215-peter BUCKET=ac215-grc-ml REPO=grc ./run_pipeline.sh <inputs version>`.
  It builds the training image, submits the pipeline (build the labelled table → train three models → gate: promote
  only if the model beats the current one), and runs under `pipeline@`. Steps and evidence:
  [`src/training/GAZE_RUNBOOK.md`](src/training/GAZE_RUNBOOK.md) section 4.
  
   -  [`src/training/GAZE_RUNBOOK.md`](src/training/GAZE_RUNBOOK.md) section 4. Last run (2026-11-13): 5/5 steps in
  8.5 minutes, no model promoted; graph `docs/evidence/ms3/training/vertex_ai_gaze_pipeline_run_graph.png`, decision
  `vertex_ai_gaze_promotion_gate_decision.png`.

- **Question bank** (preprocess → embed → live evaluation, no training): [`src/interview-rag/MS3.md`](src/interview-rag/MS3.md),
  compile and submit `vertex_pipeline.py`. Run graph: `docs/evidence/ms3/rag/cloud_screenshots/pipeline_success.jpg`.

### Use the API

The app: https://frontend-ffhi3dlfja-uc.a.run.app (public). The API it calls under `/api`:
https://api-service-ffhi3dlfja-uc.a.run.app (`GET /` only lists `/docs` and `/health`; live reference with request
and response schemas at `/docs`). With Docker Compose the API is `http://localhost:8000` and the app `http://localhost:3000`.

Who you are: no accounts. api-service sets one HttpOnly cookie, `grc_learner`, on the first request; history,
practice memory, consent and session ownership all key off it (`GET /me` shows its short form). There is no
`X-Client-ID` header or `client_id` field. With curl, keep a cookie jar (`-c jar -b jar`) or every call is a new browser.

| Request | Body | Returns |
|---|---|---|
| `GET /health` | — | `{"ok": true, "mock": false, "storage": "gs://…", "history": "postgres", "services": {"audio": "ok", "visual": "ok", "rag": "ok"}}`; service probes are cached for 120 s, and a cold service can show `"starting"` |
| `GET /me` | — | `{"id": "<first 8 characters of this browser's pseudonym>"}` |
| `GET /sample` | — | a saved real result, same shape as `/analyze` |
| `POST /questions` | JSON `{"job_description": "...", "resume_text": "...", "num_questions": 4}` | the RAG selection: `questions[]`, candidate profile, bank version |
| `POST /analyze` | multipart: `video` (webm/mp4/mov/mkv/avi) or `upload_id` (below); optional `session_id`, `question_id`, `question_text`, `parent_session_id` | `{session_id, status, unavailable, question, audio, visual, delivery_signals, evaluation, grading, history}` |
| `POST /uploads` | JSON `{filename, content_type, size}` | Cloud Run only (it refuses bodies over 32 MiB): a signed URL to `PUT` the video into the sessions bucket, then `/analyze` with `upload_id`. Locally 404: send the file to `/analyze` |
| `GET /sessions`, `GET /sessions/{id}`, `GET /progress` | — | this browser's saved answers and trends |
| `DELETE /sessions` | — | deletes this browser's history rows and their stored results: `{"deleted": n}` |
| `POST /sessions/{id}/consent`, `POST /sessions/{id}/calibration`, `POST /consent/withdraw` | see `docs/gaze_training_data.md` | consented calibration data for the gaze classifier |

Errors: `422` bad input (file type, session id); `409` a session id another browser already used; `429` too many
analyses from one browser. If one of audio or visual is down, `/analyze` still returns `200`
with `status: "partial"` and an `unavailable` list naming the missing service (grading is skipped when audio is
missing, since it needs the transcript). `502` only when both audio and visual fail.
Grading needs a chosen question, a successful audio result and a non-blank transcript; `grading.reason` says which
was missing (`no_question`, `audio_unavailable`, `no_speech`) or `rag_unavailable`. A silent recording is `complete`
with `no_speech`, not `partial`: see `docs/FAILURE_MODES.md`.

```bash
BASE=https://api-service-ffhi3dlfja-uc.a.run.app       # or http://localhost:8000
curl -s $BASE/health
curl -s -c jar -b jar -X POST $BASE/questions -H 'content-type: application/json' \
  -d @docs/evidence/01_questions_request.json
curl -s -c jar -b jar -X POST $BASE/analyze -F video=@data/clips/long_pause.webm \
  -F question_text="Tell me about a time you led a migration."
curl -s -c jar -b jar $BASE/sessions                 # the answer above, saved for this cookie only
```

Leave `session_id` out (the server makes one) or pick a fresh one: a session id belongs to the first browser that
used it. Videos over 32 MiB on Cloud Run go through `POST /uploads` (the page does this on its own).

Example responses: `docs/evidence/ms3/cloud_full_analyze.json` (full app on Cloud Run),
`docs/evidence/02_questions_response.json`, `03_analyze_response.json`.

The MS3 RAG-only public preview is retired: question selection and grading run in the app above
(deployed with `infra/deploy_frontend.sh`), or call `POST /questions` on the API.

All endpoints, inputs, outputs and error codes: [`src/api-service/README.md`](src/api-service/README.md).

### Monitoring

Cloud Run sends each service's output to Cloud Logging. Open
[Logs Explorer](https://console.cloud.google.com/logs/query?project=ac215-peter) and filter:

| To see | Query |
|---|---|
| One service | `resource.type="cloud_run_revision" resource.labels.service_name="interview-rag"` (or `audio`, `visual`, `api-service`) |
| Errors only | add `severity>=ERROR` |
| One answer across services | `jsonPayload.session_id="<SESSION_ID>"` |
| Gaze shadow mode (model vs rule per video) | `resource.labels.service_name="visual" jsonPayload.stage="shadow"` |

What each service logs: [audio](src/audio/README.md) section 11, [visual](src/visual/README.md) (Monitoring),
[interview-rag](src/interview-rag/MS3.md).
Request counts, error rates and latency come from Cloud Run's built-in metrics.

### Evidence (MS3)

| What | File |
|---|---|
| Training runs on Vertex AI (3 gaze runs, pipeline steps) | `docs/evidence/ms3/training/vertex_jobs_succeeded.png` |
| A training run tracked in W&B | gaze runs: `docs/evidence/ms3/training/wnb/result_blendshapesbalanced_run.png`, `wnb/run_comparisons.png`; promotion gate: `vertex_ai_gaze_promotion_gate_decision.png`, pipeline graph: `vertex_ai_gaze_pipeline_run_graph.png`; demo runs: `wnb/wandb_vertex_demo_run_1.png`, `_2.png` |
| Audio experiments in W&B | `docs/evidence/ms3/audio/wandb_audio_runs.png`, `wandb_audio_run_detail.png`, `wandb_audio_ms3_runs.png`; sweep: `wandb_sweep_parallel.png`, `wandb_sweep_importance.png`, `wandb_sweep_loso.png` |
| Vertex AI pipeline run | `docs/evidence/ms3/rag/cloud_screenshots/pipeline_success.jpg` |
| Deployed service answering a request | full app (live, non-mock): `docs/evidence/ms3/api_service_curl.txt`, `cloud_run_health_live.png`, `cloud_full_analyze.json` (one real answer analyzed end to end on Cloud Run), `cloud_run_web_page.png`; audio: `audio_curl.png`; visual: `cloud_run_curl_visual.png`; RAG: `rag/public_health.json`, `rag/cloud_acceptance/` |
| Cloud Run console | `docs/evidence/ms3/cloud_run_console.png`, `cloud_run_metrics_visual.png`, `cloud_run_revisions_visual.png` |
| Cloud Logging | one answer traced across all four services: `docs/evidence/ms3/cloud_logging_one_session_all_services.txt`; per-stage lines: `cloud_logging_stage_lines.txt`, `audio_logs.png`, `logging_visual_shadow_mode.png`; RAG: `rag/cloud_logging.json` |

## Architecture

```text
Browser ──► frontend :3000 (nginx: the page; /api/* ──► api-service :8000, the gateway API)
               │
               ├── POST /questions ──► interview-rag ──► ChromaDB (1,000 questions)
               │                          └─ Gemini on Vertex AI (profile, embeddings, rerank, grading)
               │
               └── POST /analyze
                     1. saves the video to ./sessions/<session_id>/
                     2. audio  ─┐ run at the same time, both read the video from ./sessions
                        visual ─┘
                     3. interview-rag grades the transcript + delivery signals
                     4. returns one JSON result, saves it as result.json and one history row in Postgres
```

| Service | Folder | What it does | Port on your machine |
|---|---|---|---|
| `api-service` | `src/api-service` | Gateway API (JSON only): calls the other services, keeps history and practice memory | 8000 |
| `audio` | `src/audio` | WhisperX transcript, words per minute, fillers, pauses, pitch (Praat) | 8002 |
| `visual` | `src/visual` | MediaPipe Face Landmarker: gaze, head pose, expression, video quality per 2 s window | (internal only; 8003 when run by hand) |
| `interview-rag` | `src/interview-rag` | Picks questions from the bank (retrieval + rerank), grades answers | 8090 |
| `interview-rag-loader` | `src/interview-rag` | One-off job: loads the question bank into ChromaDB, then exits | — |
| `chromadb` | image `chromadb/chroma:1.5.9` | Vector database | 8001 |
| `postgres` | image `postgres:16-alpine` | Saved sessions and progress (api-service, table `practice_sessions`) | 5432 |
| `frontend` | `src/frontend` | nginx: the web page, `/api` → api-service | 3000 |
| `sessions-init` | image `busybox` | One-off: hands `./sessions` to uid 1000 so api-service can write uploads, then exits | — |

Ports are the host ports compose publishes (loopback only, except 3000 and 8000). Inside compose, audio and visual
listen on 8000 and interview-rag on 8080, and api-service finds them by name (`AUDIO_URL=http://audio:8000`, …).

The JSON each service returns is fixed in `templates/` (schemas and examples). Each service has its own
`Dockerfile`, `pyproject.toml` + `uv.lock`, `README.md` and `tests/`.

## Setup

**You need:** Docker Desktop (or Docker Engine with Compose v2), git, and access to the team's GCP project.
`uv` is only needed to run tests outside Docker. DVC is only needed for the audio experiments.

1. Clone the repo:
   ```bash
   git clone https://github.com/joyli-x/AC215_GRC.git
   cd AC215_GRC
   ```
2. Put the GCP service-account key **next to** the repo, never inside it:
   ```text
   parent-folder/
   ├── AC215_GRC/          ← this repo
   └── secrets/
       └── <key-file>.json ← service account with Vertex AI access
   ```
   The key is mounted read-only into `interview-rag` only. On Cloud Run the service uses its attached
   service account instead, so no key file is needed there (see `src/interview-rag/README.md`).
3. Create `.env` in the repo root (git-ignored):
   ```bash
   GOOGLE_CLOUD_PROJECT=<your-gcp-project-id>
   GCP_KEY_FILE=<key-file>.json
   ```

## Run

```bash
docker compose up -d --build
```

Then open **http://localhost:3000** (the frontend; the API is at http://localhost:8000). The pill in the
top-right corner shows `API · ok` once audio, visual and interview-rag all answer.

1. **Home:** pick how to start. *Match a question to a job* takes a job description and résumé and starts
   a practice round of four questions (about 50 s). Samples: `src/interview-rag/examples/airbnb_data_scientist_jd.txt`
   and `resume_jordan_lee.md`. Or type your own question, or skip.
2. **Record:** record in the browser (webcam and microphone, up to 3 minutes, preview can be hidden) or
   upload a video (`.webm`, `.mp4`, `.mov`), then *Analyze my answer*. *Calibrate eye contact* is optional.
3. **Results** (about 30 s): content scores and what to improve, speech metrics, eye contact, and the
   recommended next steps. Each next step opens a **Follow-up** page with one goal, and the next result
   checks it.
4. **Drills** and **Progress** are in the top bar: single-skill drills with questions from the bank, and
   trends across your saved answers.

Screens and flow: [`docs/DESIGN.md`](docs/DESIGN.md#1-user-interface-and-primary-user-flow); screenshots:
[`docs/evidence/ms4/`](docs/evidence/ms4/README.md).

Useful commands:

```bash
docker compose ps                                   # what is running
docker compose logs -f api-service audio visual     # follow the logs
curl localhost:8000/health                          # {"ok":true,"services":{"audio":"ok",...}}
docker compose down                                 # stop everything
```

Uploads and results are written to `./sessions/<session_id>/` (git-ignored).

**First start is slow.** `audio` downloads the Whisper and alignment models (a few minutes). They are
cached in the `whisper_cache` volume after that.

## Evidence that it works end to end (Milestone 2)

`docs/evidence/` holds one full run from 2026-10-19 with the sample JD/résumé and the clip `long_pause.webm`:

| File | What it is |
|---|---|
| `01_questions_request.json` | input: job description + résumé |
| `02_questions_response.json` | 4 questions, the extracted candidate profile, and the vector-DB version used |
| `03_analyze_response.json` | output for one answer: audio, visual, `delivery_signals`, and the RAG evaluation |
| `04_pipeline_run.log` | the container logs for that run (api-service, audio, visual) |
| `compose_ps.txt`, `running_instances.png` | the running containers (MS2 deliverable 1) |

The RAG service also has its own retrieval examples in `src/interview-rag/outputs/` (query → retrieved
questions → reranked result), with the prompts and raw model responses.

## App mock-up

The MS2 page, which api-service used to serve, has been removed; the app is the frontend at `http://localhost:3000`
(screenshots in [`docs/evidence/ms4/`](docs/evidence/ms4/README.md)). The MS2 screens, for the record:

| 1 · Questions picked for the role | 2 · Results for one answer |
|---|---|
| ![Questions screen](docs/mockup/interview-practice-questions.png) | ![Results screen](docs/mockup/interview-practice-results.png) |

`docs/mockup/` has a screenshot of every screen, from one full run, and design notes.

## Data and model versions

| Container | Data | Version record |
|---|---|---|
| `interview-rag` | Question bank, 1,000 human-written questions (UC Berkeley, Beatview, Division50), plus company practice mappings | `src/interview-rag/data/MANIFEST.json`: `questions-v2`, hash `d593f1b6377428af`. Original v1 text/vectors are preserved; v2 adds company tags and content/reuse metadata. |
| `interview-rag` | Models | `gemini-embedding-001` (768-d) for embeddings, `gemini-3.8-flash` for profile, rerank and grading (generation model configurable) |
| `audio` | Labeled evaluation clips | DVC: `data.dvc` in git, files in `gs://ac215_grc` (`dvc pull`). Each experiment run records the `.dvc` md5 (`src/audio/eval/EXPERIMENTS.md`). |
| `audio` | Models | Whisper `base` via WhisperX, wav2vec2 alignment, Praat (pinned in `src/audio/uv.lock`) |
| `visual` | Model | MediaPipe `face_landmarker` float16 v1, downloaded at image build time |
| `audio` | MS3 evaluation set | 5 clips from 4 speakers in `data/clips_eval/` (same DVC version), labels in `src/audio/eval/labels/`; every run records the `.dvc` md5 |
| `training` | Gaze training data | visual's per-frame outputs and labels, uploaded as versioned folders `gs://ac215-grc-ml/training/gaze/inputs/<v1, v2>/`; every run records the data file's SHA-256 and the git commit in `run_info.json` and W&B (`src/training/GAZE_RUNBOOK.md`) |
| `training` / `visual` | Gaze model | registered at `gs://ac215-grc-ml/training/gaze/registry/CANDIDATE.json` only if it passes the promotion gate (none has yet); the visual service can score frames with a model in shadow mode (`GAZE_SHADOW_MODEL`) while the rule stays in production |
| `api-service` | none | — |

Python packages are pinned per container in each `uv.lock`.

## Tests

Each service tests on its own, with no other container running:

```bash
cd src/api-service   && uv sync && uv run pytest   # front desk, with the other services faked
cd src/interview-rag && uv sync && uv run pytest
cd src/audio         && uv sync && uv run pytest
cd src/visual        && uv sync && uv run pytest -q   # HTTP API and shadow mode, with a stand-in model
cd src/training      && uv sync && uv run pytest      # trainer, metrics, gaze tables, submit script
cd src/visual        && uv run test.py <short_clip.mp4> --model models/face_landmarker.task   # manual check on a real clip
```

CI runs these with coverage (fails under 70% per service) on the Python of each service's Dockerfile, and the
cross-service integration, backend system and browser tests against the compose stack: [`docs/TESTING.md`](docs/TESTING.md).

## Known issues

- **Kubernetes and automated retraining are implemented but not yet evidenced in the cloud.** The GKE manifests,
  deploy-on-merge workflow and gated retraining workflow exist and are tested locally, but the workflows skip
  until the GitHub variables in [`docs/MS5.md`](docs/MS5.md) are set and `infra/k8s/bootstrap.sh` has been run by a
  project owner. The live app runs on Cloud Run. See [what has been exercised](docs/evidence/ms5/README.md).
- **No trained gaze model is in production.** The recorded candidates did not pass the promotion gate, so eye
  contact is scored by the rule (12°/15°); the gate's thresholds were not lowered.
- **On Kubernetes, Postgres and Chroma are single instances** with persistent volumes, not highly available clusters.
- **Audio-only answers** get speech and content feedback only. The eye-contact part is reported as unavailable.
- **On a phone**, wide tables (past answers, per-window details) scroll sideways inside their box.

- **Apple Silicon Macs:** `torchcodec` 0.7.0 (the one that matches torch 2.8) has no Linux ARM wheel, so
  `src/audio/pyproject.toml` takes 0.17 on Linux ARM only. The audio service does not use torchcodec
  directly (ffmpeg decodes the audio); it is only a pyannote dependency.
- The audio image needs about 4 GB of free Docker disk space to build.
- Without the key file and `.env`, everything that calls Gemini fails (question selection, practice rounds,
  grading); see "Run it" above for what still works.
- Run outside compose, start audio on 8002, visual on 8003 and interview-rag on 8090 (api-service's defaults), or set
  `AUDIO_URL`, `VISUAL_URL` and `RAG_URL`: [`src/api-service/README.md`](src/api-service/README.md#run-without-docker).

## Repository layout

```text
src/frontend/        the web page, served by nginx on :3000 (/api → api-service)
src/api-service/     gateway API; identity.py = the browser cookie, sessions_db.py = saved sessions (Postgres)
src/audio/           speech service (+ eval/ experiments)
src/visual/          face/gaze service
src/interview-rag/   question selection + answer grading
src/training/        training on Vertex AI: trainer, gaze pipeline, promotion gate (Milestone 3)
templates/           JSON contracts between the services
scripts/             data-manifest tooling
docs/evidence/       sample run: inputs, outputs, logs, running containers
docs/mockup/         screenshots of the app
infra/               GCP setup and Cloud Run deploy scripts (Milestone 3)
docs/DESIGN.md       application design document (Milestone 4)
docs/CD.md           automatic deployment: what cd.yml does and its one-time GCP setup
.github/workflows/   ci.yml (lint, tests, coverage, builds, system tests), cd.yml (deploy to Cloud Run)
docs/TESTING.md      test tools, types and how to run them
docs/FAILURE_MODES.md  what happens when each part fails
docs/gaze_training_data.md  consented in-app calibration task that collects gaze training data
docker-compose.yml   the whole app
```
