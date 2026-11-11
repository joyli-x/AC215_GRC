# Interview Practice (AC215 GRC)

A mock-interview coach. You paste a job description and your résumé, get behavioral questions picked
for that role, record an answer, and get feedback on **what you said** (content scores from a rubric)
and **how you said it** (pace, fillers, pauses, pitch, gaze, face visibility).

Milestone 2: every component runs in its own container, and one command starts the whole app.

Milestone 3 RAG/LLM implementation adds optional Microsoft/Amazon/Google practice (15
curated questions per company), validated selection/grading, structured logs, a private
Cloud Run deploy script, and a training-free Vertex AI preprocessing/evaluation pipeline.
See [RAG setup and API](src/interview-rag/README.md) and [MS3 deployment and acceptance](src/interview-rag/MS3.md).
Real Gemini selection/grading, private Cloud Run deployment, public RAG preview and a
successful three-step Vertex AI Pipeline were verified on November 9, 2026 (ET).
Try the [real RAG preview](https://interview-rag-preview-ffhi3dlfja-uc.a.run.app) or see
[cloud acceptance evidence](docs/evidence/ms3/rag/cloud_validation.md).
This preview covers question retrieval and LLM integration; audio/visual services are
not deployed behind it. The team's existing mock `api-service` deployment is preserved.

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

## Evidence that it works end to end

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
| `interview-rag` | Question bank, 1,000 human-written questions (UC Berkeley, Beatview, Division50), plus company practice mappings | `src/interview-rag/data/MANIFEST.json`: `questions-v2`, hash `d593f1b6377428af`. Original v1 text/vectors are preserved; v2 adds company tags and content/reuse metadata. |
| `interview-rag` | Models | `gemini-embedding-001` (768-d) for embeddings, `gemini-3.8-flash` for profile, rerank and grading (generation model configurable) |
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
docker-compose.yml   the whole app
```
