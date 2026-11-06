# Interview Practice (AC215 GRC)

A mock-interview coach. You paste a job description and your résumé, get behavioral questions picked
for that role, record an answer, and get feedback on **what you said** (content scores from a rubric)
and **how you said it** (pace, fillers, pauses, pitch, gaze, face visibility).

Milestone 2: every component runs in its own container, and one command starts the whole app.

## Architecture

```text
Browser ──► api-service :8000  (serves the page, the only service the browser talks to)
               │
               ├── POST /questions ──► interview-rag ──► ChromaDB (1,000 questions)
               │                          └─ Gemini on Vertex AI (profile, embeddings, rerank, grading)
               │
               └── POST /analyze
                     1. saves the video to ./sessions/<session_id>/
                     2. audio  ─┐ run at the same time, both read the video from ./sessions
                        visual ─┘
                     3. interview-rag grades the transcript + delivery signals
                     4. returns one JSON result and saves it as result.json
```

| Service | Folder | What it does | Port on your machine |
|---|---|---|---|
| `api-service` | `src/api-service` | Front desk: web page + calls the other services | 8000 |
| `audio` | `src/audio` | WhisperX transcript, words per minute, fillers, pauses, pitch (Praat) | 8002 |
| `visual` | `src/visual` | MediaPipe Face Landmarker: gaze, head pose, expression, video quality per 2 s window | (internal only) |
| `interview-rag` | `src/interview-rag` | Picks questions from the bank (retrieval + rerank), grades answers | 8090 |
| `interview-rag-loader` | `src/interview-rag` | One-off job: loads the question bank into ChromaDB, then exits | — |
| `chromadb` | image `chromadb/chroma:1.5.9` | Vector database | 8001 |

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

Then open **http://localhost:8000**. The pill in the top-right corner shows `API · ok` once audio,
visual and interview-rag all answer.

1. **Questions:** paste a job description and résumé, then click *Get questions* (about 50 s). Samples:
   `src/interview-rag/examples/airbnb_data_scientist_jd.txt` and `resume_jordan_lee.md`.
2. **Answer:** pick a question, click *Answer this*, upload a video (`.webm`, `.mp4`, `.mov`).
3. **Results** (about 30 s): your transcript, content scores with strengths and what to improve,
   speech metrics, and face and gaze.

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

## Changes since Milestone 2

| Area | What changed | Where |
|---|---|---|
| Platform (Yide) | Shared GCP setup as a script: APIs, Artifact Registry, sessions + ML buckets, one service account per service, W&B secret, budget alert | `infra/gcp_setup.sh`, `infra/README.md` |
| Platform (Yide) | api-service stores uploads in Cloud Storage (`SESSIONS_BUCKET`) and passes `gs://` addresses; the local folder mode still works for compose | `src/api-service/main.py` |
| Platform (Yide) | api-service sends an identity token to private Cloud Run services; `MOCK=1` demo mode; one JSON log line per stage | `src/api-service/main.py` |
| Platform (Yide) | Cloud Run deployment of api-service + web page, redeployable with one command; API docs and tests | `infra/deploy_api_service.sh`, `src/api-service/README.md`, `src/api-service/tests/` |
| Contracts | Cloud conventions: `media_uri`, bucket layout, log format, mock mode, names | `templates/README.md` section 6 |

Audio, visual and RAG owners: add your rows here (W&B tracking, Vertex AI training run, gaze classifier,
Vertex AI Pipeline, Cloud Run deployments, monitoring).

## Deploying the app (Cloud Run)

One-time project setup, then one command per service. Details and names: `infra/README.md`.

```bash
bash infra/gcp_setup.sh                      # once: APIs, registry, buckets, service accounts, roles, secret, budget
bash infra/deploy_api_service.sh             # build (Cloud Build) + deploy api-service and the web page
MOCK=1 bash infra/deploy_api_service.sh      # demo mode while the other services are not deployed yet
```

The script prints the service URL and its `/health`. Redeploy = run it again. Logs: Logs Explorer with
`jsonPayload.session_id="<id>"` shows one session across every service (`infra/README.md`).

## Using the API

Base URL: `http://localhost:8000` with compose, or the Cloud Run URL printed by the deploy script.
Live reference with request/response schemas: `<base>/docs` (FastAPI).

| Request | Body | Returns |
|---|---|---|
| `GET /health` | — | `{"ok": true, "mock": false, "storage": "gs://…", "services": {"audio": "ok", "visual": "ok", "rag": "ok"}}` |
| `GET /sample` | — | a saved real result, same shape as `/analyze` |
| `POST /questions` | JSON `{"job_description": "...", "resume_text": "...", "num_questions": 4}` | the RAG selection: `questions[]`, candidate profile, bank version |
| `POST /analyze` | multipart: `video` (webm/mp4/mov/mkv/avi, required), `session_id`, `question_id`, `question_text` (optional) | `{session_id, question, audio, visual, delivery_signals, evaluation}` |

Errors: `422` bad input (file type, session id); `502` `{"detail": "<service> service failed: ..."}`
when a service behind api-service fails.

```bash
BASE=https://api-service-xxxx-uc.a.run.app       # or http://localhost:8000
curl -s $BASE/health
curl -s -X POST $BASE/questions -H 'content-type: application/json' \
  -d @docs/evidence/01_questions_request.json
curl -s -X POST $BASE/analyze -F video=@data/clips/long_pause.webm \
  -F session_id=demo1 -F question_text="Tell me about a time you led a migration."
```

Full example responses: `docs/evidence/02_questions_response.json` and `03_analyze_response.json`.

## Evidence (Milestone 3)

`docs/evidence/ms3/`: the deployed api-service answering `curl` (`api_service_curl.txt`, `cloud_run_health.png`),
the web page served from Cloud Run (`cloud_run_web_page.png`), the Cloud Run console (`cloud_run_console.png`),
and the per-stage JSON log lines in Cloud Logging (`cloud_logging_stage_lines.txt`). Live URL:
https://api-service-ffhi3dlfja-uc.a.run.app (mock mode until the other services are deployed).
Audio, visual and RAG owners: add your W&B, Vertex AI, pipeline and curl screenshots to the same folder.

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

The working app at `http://localhost:8000`:

| 1 · Questions picked for the role | 2 · Results for one answer |
|---|---|
| ![Questions screen](docs/mockup/interview-practice-questions.png) | ![Results screen](docs/mockup/interview-practice-results.png) |

`docs/mockup/` has a screenshot of every screen, from one full run, and design notes.

## Data and model versions

| Container | Data | Version record |
|---|---|---|
| `interview-rag` | Question bank, 1,000 human-written questions (UC Berkeley, Beatview, Division50) | `src/interview-rag/data/MANIFEST.json`: `questions-v1`, hash `b4a0781473baaa94`. The loader writes this into the ChromaDB collection, and every `/questions` response reports it. |
| `interview-rag` | Models | `gemini-embedding-001` (768-d) for embeddings, `gemini-2.5-flash` for profile, rerank and grading |
| `audio` | Labeled evaluation clips | DVC: `data.dvc` in git, files in `gs://ac215_grc` (`dvc pull`). Each experiment run records the `.dvc` md5 (`src/audio/eval/EXPERIMENTS.md`). |
| `audio` | Models | Whisper `base` via WhisperX, wav2vec2 alignment, Praat (pinned in `src/audio/uv.lock`) |
| `visual` | Model | MediaPipe `face_landmarker` float16 v1, downloaded at image build time |
| `api-service` | none | — |

Python packages are pinned per container in each `uv.lock`.

## Tests

Each service tests on its own, with no other container running:

```bash
cd src/api-service   && uv sync && uv run pytest   # front desk, with the other services faked
cd src/interview-rag && uv sync && uv run pytest
cd src/audio         && uv sync && uv run pytest
cd src/visual        && uv run test.py <short_clip.mp4> --model models/face_landmarker.task   # sanity check
```

## Known issues

- **Apple Silicon Macs:** `torchcodec` 0.7.0 (the one that matches torch 2.8) has no Linux ARM wheel, so
  `src/audio/pyproject.toml` takes 0.17 on Linux ARM only. The audio service does not use torchcodec
  directly (ffmpeg decodes the audio); it is only a pyannote dependency.
- The audio image needs about 4 GB of free Docker disk space to build.
- Without the key file and `.env`, question selection and grading fail. Audio and visual still work.
- `postgres` is defined in compose for later milestones (learner history). Nothing uses it yet.

## Repository layout

```text
src/api-service/     front desk + web page (static/index.html)
src/audio/           speech service (+ eval/ experiments)
src/visual/          face/gaze service
src/interview-rag/   question selection + answer grading
templates/           JSON contracts between the services
scripts/             data-manifest tooling
docs/evidence/       sample run: inputs, outputs, logs, running containers
docs/mockup/         screenshots of the app
infra/               GCP setup and Cloud Run deploy scripts (Milestone 3)
docker-compose.yml   the whole app
```
