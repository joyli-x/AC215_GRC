<h1><img src="readme-assets/logo.svg" alt="InterviewLens logo" width="36" align="center"> InterviewLens: An Interactive Interview Coach</h1>

**Practice out loud. Without the pressure.**

InterviewLens helps job seekers turn interview practice into actionable improvements. It combines role-specific question retrieval, LLM-based content feedback, speech analysis and computer vision to coach what you said, how you said it and where you looked. Each retry offers a focused goal and compares your progress with your previous attempt.

Built for Harvard AC215, Fall 2026, by Elizabeth Jiang, Kefan Gu, Yide Bian, Zhuoying Li and Elaine Zhang.

## 🎯 [Try InterviewLens](https://frontend-ffhi3dlfja-uc.a.run.app/)
This link is our Cloud Run deployment. The app also runs on Kubernetes (GKE) at https://8-232-135-18.nip.io.

## Contents

- [Features](#features)
- [Architecture](#architecture)
- [Prerequisites and setup](#prerequisites-and-setup)
- [Usage and examples](#usage-and-examples)
- [Deployment](#deployment)
- [Known issues and limitations](#known-issues-and-limitations)
- [Project documentation](#project-documentation)
- [Repository layout](#repository-layout)


## Features

- **Personalized practice:** paste a resume and job description to retrieve relevant behavioral questions from a bank of 1,000 questions covering 81 roles. Optional company-specific practice covers Microsoft, Amazon and Google.
- **Content coaching:** Gemini evaluates answers across seven STAR-based rubric dimensions, with supporting transcript excerpts checked against the original transcript.
- **Speech coaching:** review transcription, speaking rate, filler words, pauses, pitch and loudness.
- **Visual coaching:** optional live eye-contact and lighting hints, plus post-recording gaze and video-quality feedback.
- **Iterative improvement:** retry an answer or complete a targeted drill, compare before/after metrics, and revisit previous attempts in Progress.
- **Flexible practice:** record in the browser, upload a video, write your own question, or start with a random question.

## Architecture

![InterviewLens Kubernetes architecture](readme-assets/architecture.png)

The gateway processes audio and video concurrently, then sends the transcript for content grading. If one analysis service is unavailable, the app can return partial feedback. The browser runs live gaze hints locally; recordings are sent for analysis only when the user chooses Analyze. In local development, session files are stored on disk instead of Cloud Storage.

| Component | Purpose | Local address / port |
|---|---|---|
| `frontend` | Browser UI and reverse proxy | 3000 |
| `api-service` | FastAPI gateway, session history and orchestration | 8000 |
| `audio` | WhisperX transcription, alignment and speech metrics | 8002 |
| `visual` | MediaPipe gaze, head pose and lighting | Internal; 8003 standalone |
| `interview-rag` | Question retrieval, reranking and grading | 8090 |
| `chromadb` | Question-bank vector index | 8001 |
| `postgres` | Practice history and progress | 5432 |
| `training` | Offline gaze training and evaluation on Vertex AI | Not a serving endpoint |

## Prerequisites and setup

> **Note:** The audio Docker image alone requires roughly 4 GB of disk space.

### 1. Clone the repository

```bash
git clone https://github.com/joyli-x/AC215_GRC.git
cd AC215_GRC
```

### 2. Choose a local mode

| Mode | Credentials | Behavior |
|---|---|---|
| Mock demo | None | Fixed example outputs for UI and integration testing; not real feedback |
| Local analysis | None | Real audio/visual analysis, but Gemini-dependent selection and grading unavailable |
| Full application | Vertex AI credentials | Real audio, visual, question selection and content grading |

For a quick mock demo:

```bash
docker compose -f docker-compose.yml -f docker-compose.ci.yml up -d --build
```

For real local audio and visual analysis without Gemini:

```bash
docker compose up -d --build
```

For full functionality, place an authorized service-account JSON file **outside** the repository, in a sibling `secrets/` directory:

```text
parent-folder/
  AC215_GRC/
  secrets/
    vertex-key.json
```

Create a git-ignored `.env` in the repository root:

```dotenv
GOOGLE_CLOUD_PROJECT=your-gcp-project-id
GCP_KEY_FILE=vertex-key.json
```

Use your actual filename and project. Never commit credentials. The local RAG service mounts the key read-only; cloud deployments use workload/service identities instead.

```bash
docker compose up -d --build
```

### 3. Verify and stop

Open [http://localhost:3000](http://localhost:3000). API documentation is at [http://localhost:8000/docs](http://localhost:8000/docs).

```bash
docker compose ps
curl http://localhost:8000/health
docker compose logs -f api-service audio visual
# Stop the application when finished:
docker compose down
```

Allow time for the first model download and question-bank initialization. If switching away from mock mode, stop it using the same Compose files before starting the real stack.

## Usage and examples

### Practice in the browser

https://github.com/user-attachments/assets/a2549ed3-1cee-4b3d-befa-ec7e3ea8f439

**1. Match questions to a role.** Paste your resume and job description, or choose a custom or random question.

![Practice role](readme-assets/practice-role.webp)

**2. Choose a question.** Start with one of the four questions selected for your role.

![Practice questions](readme-assets/practice-questions.webp)

**3. Record your answer.** Use your camera and microphone or upload a video, then select Analyze.

![Practice record](readme-assets/practice-record.webp)

**4. Review your feedback.** Explore content scores, speech metrics, eye contact, and recommended next steps.

![Practice feedback](readme-assets/practice-feedback.webp)

**5. Try again with a goal.** Re-answer the question with a focused improvement target and compare your attempts.

![Practice retry](readme-assets/practice-retry.webp)

### API examples

Run these from the repository root with the local stack running. Keep the cookie jar across requests to preserve the same learner identity.

```bash
BASE=http://localhost:8000
curl -s "$BASE/health"

# Select role-specific questions (requires Gemini or mock mode).
curl -s -c jar -b jar -X POST "$BASE/questions" \
  -H 'Content-Type: application/json' \
  -d @docs/evidence/01_questions_request.json

# Analyze a recording; replace the path with your own video.
curl -s -c jar -b jar -X POST "$BASE/analyze" \
  -F 'video=@/path/to/answer.webm' \
  -F 'question_text=Tell me about a time you led a difficult project.'

# Retrieve this browser's saved sessions and progress.
curl -s -c jar -b jar "$BASE/sessions"
curl -s -c jar -b jar "$BASE/progress"
```

| Endpoint | Purpose |
|---|---|
| `GET /health` | Service and database health |
| `GET /sample` | Example analysis result |
| `POST /questions` | Retrieve and rank questions |
| `POST /analyze` | Analyze a recorded answer |
| `GET /sessions`, `GET /sessions/{id}` | Retrieve saved attempts |
| `GET /progress` | Retrieve learning trends |
| `DELETE /sessions` | Delete this learner's history |

See [request/response examples](docs/evidence/) and the [complete API reference](src/api-service/README.md) for schemas, errors, signed uploads and consent endpoints.

## Deployment

### Kubernetes (primary deployment)

The final project uses GKE Autopilot in `us-central1`. The public entry point is the HTTPS frontend; internal services communicate using Kubernetes Services. PostgreSQL and ChromaDB have persistent volumes, and session media and learner memory use Cloud Storage.

The following commands are for authorized project operators, not needed to try the hosted app. Reuse existing shared resources rather than recreating them.

```bash
export PROJECT=ac215-peter REGION=us-central1 REPOSITORY=grc CLUSTER=grc-ms5
export GITHUB_REPOSITORY=joyli-x/AC215_GRC
export APP_DOMAIN=8-232-135-18.nip.io
export APP_URL="https://$APP_DOMAIN"
gcloud auth login
gcloud config set project "$PROJECT"
bash infra/k8s/bootstrap.sh
```

Bootstrap provisions cluster infrastructure and identities. Configure DNS, HTTPS and GitHub repository variables using the [MS5 runbook](docs/MS5.md#one-time-setup), including the Workload Identity provider, deploy/training service accounts, storage buckets, app URL and consented smoke-test clip. Do not expose secret values in logs or source control.

For a manual deployment from a tested commit:

```bash
export TAG=$(git rev-parse HEAD) IMAGES_JSON=/tmp/grc-images.json
export SMOKE_VIDEO=/path/to/consented-reference.webm
gcloud auth configure-docker "$REGION-docker.pkg.dev"
bash infra/k8s/build.sh
bash infra/k8s/deploy.sh
kubectl -n grc get pods
```

The deployment uses immutable image digests, waits for readiness and performs live smoke checks. See the [runbook](docs/MS5.md) for prerequisites, rollback and configuration details.

For a local browser demo through the cluster when HTTPS is not yet configured:

```bash
kubectl -n grc port-forward service/frontend 3000:3000
```

### Manual scaling demonstration

```bash
EVIDENCE_DIR=/tmp/grc-scaling bash infra/k8s/scale.sh
```

The script exercises API replica counts of 1, 3 and 1, recording pod identities, requests and persistence of saved retry history. The underlying scaling operation is `kubectl -n grc scale deployment/api-service --replicas=3` (or `--replicas=1`). See [MS5 evidence](docs/evidence/ms5/README.md) for the recorded cluster demonstration.

### Automatic deployments

[deploy.yml](.github/workflows/deploy.yml) deploys the tested main-branch commit to GKE after CI passes. It builds images, publishes them to Artifact Registry, rolls out the Kubernetes release and then exercises the live API. For example, [this run](https://github.com/joyli-x/AC215_GRC/actions/runs/49370499598) deployed the merge of pull request #47 on December 14, 2026. Inspect the [Actions deployment history](https://github.com/joyli-x/AC215_GRC/actions) and release artifacts for further execution evidence.

### Alternative: Cloud Run

The earlier Cloud Run deployment remains a separate target. Follow [cloud infrastructure setup](infra/README.md) and the service-specific deployment instructions:

| Service | Deployment entry point |
|---|---|
| RAG | [`src/interview-rag/deploy.sh`](src/interview-rag/deploy.sh) |
| Audio | [`src/audio/deploy.sh`](src/audio/deploy.sh) |
| Visual | [`infra/deploy_visual.sh`](infra/deploy_visual.sh) |
| API gateway | [`infra/deploy_api_service.sh`](infra/deploy_api_service.sh) |
| Frontend (after API) | [`infra/deploy_frontend.sh`](infra/deploy_frontend.sh) |

For Cloud Run configuration and credentials see [infra documentation](infra/README.md) and [CD setup](docs/CD.md). Do not delete shared cloud resources without checking ownership and preserving backups.

## Known issues and limitations

| Issue | Impact and mitigation |
|---|---|
| First-start latency and image size | Speech models need downloading and the audio build uses substantial disk space. Allow initialization time and inspect service logs. |
| Camera/microphone and lighting | Browser recording needs permissions and HTTPS or localhost. Poor lighting or obscured faces can reduce gaze quality; optional calibration and lighting hints may help. |
| Gaze generalization | Seven participants cannot represent diverse glasses, eye conditions and gaze habits. The current angle rule can mistake reading for eye contact; the learned candidate produces too many false alarms. Eye-contact feedback is optional. |
| Speech and LLM errors | Transcription can miss fillers or technical terms. Rubric scores and generated coaching may be imperfect even with transcript-quote validation. Treat feedback as guidance, not a hiring assessment. |
| Infrastructure availability | PostgreSQL and ChromaDB are persistent single instances, not a highly available database cluster. Cloud capacity, costs and service availability may affect demonstrations. |

## Project documentation

| Topic | Where |
|---|---|
| Testing and CI (70% backend line-coverage gate, untested functions) | [Testing guide](docs/TESTING.md) · [coverage gaps](docs/evidence/ms5/coverage-gaps.md) |
| ML workflow (automatic retraining, promotion thresholds) | [MS5 runbook](docs/MS5.md#automated-ml-workflow) |
| Deployment, scaling and retraining evidence | [MS5 evidence](docs/evidence/ms5/README.md) |
| System design | [Design notes](docs/DESIGN.md) |

## Repository Layout

```text
AC215_GRC/
├── src/
│   ├── frontend/        browser app (nginx, plain JavaScript)
│   ├── api-service/     FastAPI gateway, history, and progress
│   ├── audio/           WhisperX transcription and speech metrics
│   ├── visual/          MediaPipe gaze, head pose, and lighting
│   ├── interview-rag/   question retrieval, reranking, and grading (Gemini)
│   └── training/        gaze-model training, evaluation, and promotion gate
├── infra/               GCP setup, Cloud Run scripts, k8s/ (GKE), ci/ (coverage)
├── tests/               integration, browser system and infrastructure tests (unit tests live in each service's tests/)
├── docs/                design, testing, MS5 runbook, and evidence
├── templates/           example JSON for each stage's output
├── .github/workflows/   CI, GKE deployment, retraining
├── docker-compose.yml   the whole app locally
└── data.dvc             DVC pointer to the recorded clips
```

Each service folder has its own README.

## Acknowledgments

We would like to thank Peter Chen, Patrick, Professor Pavlos Protopapas, the AC215 teaching staff, our volunteer recording participants, and the question-bank source providers:

- [UC Berkeley Career Engagement](https://career.berkeley.edu/prepare-for-success/interviewing/)
- [Beatview interview question bank](https://beatview.ai/interview-questions)
- [Division50](https://division50.com/)
