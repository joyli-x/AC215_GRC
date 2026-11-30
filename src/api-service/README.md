# api-service

The front desk of the app. It serves the web page and is the only service the browser talks to.
Behind it, it calls three services over the compose network:

| Service | Address inside compose | Used for |
|---|---|---|
| `audio` (`src/audio`) | `http://audio:8000` | transcript, pace, fillers, pauses, pitch |
| `visual` (`src/visual`) | `http://visual:8000` | gaze, head pose, expression, video quality per 2 s window |
| `interview-rag` (`src/interview-rag`) | `http://interview-rag:8080` | picking questions, grading the answer |

## Flow

1. **Questions.** The page sends the job description and résumé to `POST /questions`, which forwards them to RAG
   `/v1/questions/select` and returns 4 questions from the bank.
2. **Answer.** The user records an answer to one question and uploads it to `POST /analyze`.
3. **Analyze.** `POST /analyze`:
   - saves the upload as `/sessions/<session_id>/<session_id>.<ext>` (the shared folder that audio and visual also mount);
   - sends `{session_id, media_path}` to audio and visual at the same time;
   - builds `delivery_signals` from both results;
   - sends the transcript, the question and `delivery_signals` to RAG `/v1/answers/evaluate`;
   - returns everything as one JSON object and also saves it as `/sessions/<session_id>/result.json`.

## Endpoints

Tracked practice and learner memory are documented in [LLM/RAG MS4](../../docs/LLM_RAG_MS4.md):
`PUT/GET/DELETE /learner/memory`, `POST /practice-rounds`, `GET /practice-rounds/{id}`, text answer submission,
and lowest-score follow-up selection. For tracked video, add `practice_id`,
`question_id` and a stable `attempt_id` to `/analyze`; retain the HttpOnly learner
cookie. The existing anonymous endpoints below remain compatible.

| Request | What it does |
|---|---|
| `GET /` | the web page (`static/index.html`, based on Elaine's visual page) |
| `GET /health` | `{"ok": true, "services": {"audio": "ok", "visual": "ok", "rag": "ok"}}` |
| `GET /sample` | a saved real result (`static/sample.json`), for demos without uploading |
| `POST /questions` | JSON `{job_description, resume_text, num_questions}` → RAG question selection |
| `GET /companies` | Proxies RAG's supported company practice catalog |
| `POST /analyze` | multipart: `video` (required), `session_id`, `question_id`, `question_text` (optional) |

`POST /analyze` response:

```json
{
  "session_id": "s20261019T031500_ab12cd",
  "question": {"question_id": "...", "question_text": "..."},
  "visual": { "...": "visual.json from src/visual" },
  "audio": { "...": "01_audio_features from src/audio" },
  "delivery_signals": {"speaking_rate_wpm": 144, "filler_count": 6, "gaze_on_camera_ratio_mean": 0.71, "...": "..."},
  "evaluation": { "...": "RAG /v1/answers/evaluate response, or null when no question was chosen" }
}
```

If one of audio or visual fails, the response is still `200` with `status: "partial"` and an `unavailable` list naming the
missing service (grading is skipped when audio is missing). Only when both fail is it `502` with `{"detail": "..."}`.
`grading` = `{"status": "done"|"skipped"|"unavailable", "reason": null|"no_question"|"audio_unavailable"|"no_speech"|"rag_unavailable"}`. A silent recording is `complete` with reason `no_speech` (audio worked, heard nothing); an audio HTTP failure is `partial` with `audio_unavailable`.

Live API reference: `/docs` (FastAPI's page, generated from the code).

### Consented gaze training data

Contract and flow: `docs/gaze_training_data.md`. The page's "Eye-contact calibration" card (Answer tab) and
"Settings → Withdraw" drive these:

| Request | Body | Does |
|---|---|---|
| `POST /sessions/{id}/consent` | JSON `{"training_consent": bool, "consent_version": "2026-11-v1", "client_id": "<browser id>"}` | writes `consent.json` with a salted HMAC of `client_id` as `user_hash` (the id itself is never stored or logged) |
| `POST /sessions/{id}/calibration` | multipart `video` (.webm) + `gaze_task` (JSON string, validated: known targets, `end_s > start_s`, in order, at least one `camera` step; else 422) | saves `calibration.webm` + `gaze_task.json`, then calls visual with `keep_features = consent given and not withdrawn`; visual keeps `calibration_evaluate.parquet` only then. Visual down → `status: "partial"`. |
| `POST /consent/withdraw` | JSON `{"client_id": "<browser id>"}` | for every session with that user's hash: sets `withdrawn_at`, deletes `calibration_evaluate.parquet`; returns the count |

`GAZE_USER_HASH_SALT` comes from Secret Manager (`gaze-user-hash-salt`) on Cloud Run and defaults to a fixed dev
value in compose. Without consent the calibration still runs (per-person calibration later); nothing is kept.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `AUDIO_URL`, `VISUAL_URL`, `RAG_URL` | localhost ports | the other services. `https://` addresses (Cloud Run) get an identity token for this service's service account on every call; `http://` (compose) get none |
| `SESSIONS_DIR` | `sessions` | local folder shared with audio and visual |
| `SESSIONS_BUCKET` | unset | if set, uploads go to `gs://<bucket>/sessions/<id>/raw.<ext>` and `result.json` is written next to it; the services receive the `gs://` address |
| `MOCK` | unset | `1`: answer `/questions` and `/analyze` from `static/sample.json` without calling any service |
| `GAZE_USER_HASH_SALT` | dev value | secret salt for `user_hash` in `consent.json` (Secret Manager on Cloud Run) |

Each request to audio, visual and RAG writes one JSON log line
(`session_id, service, stage, duration_ms, status, error`), plus `upload` and `total` stages.

## Deploy on Cloud Run

```bash
bash infra/deploy_api_service.sh          # from the repo root; see infra/README.md
```

## Run

From the repo root (the RAG service needs a GCP key in `../secrets`, see `src/interview-rag/README.md`):

```bash
docker compose up -d --build api-service   # also starts audio, visual, interview-rag, chromadb
open http://localhost:8000
docker compose logs -f api-service audio visual
docker compose down
```

The first start of `audio` downloads the Whisper models (cached in the `whisper_cache` volume afterwards).
Uploads and results appear in `./sessions/` on your machine (git-ignored).

## Tests

Full strategy, coverage commands and the Docker-free backend HTTP harness:
[TESTING.md](../../docs/TESTING.md).

```bash
cd src/api-service
uv sync
uv run pytest
```

The tests replace the three services with fakes, so no other container needs to be running. They cover
the merge of the three answers, Cloud Storage mode (faked bucket), the identity-token header, mock mode,
the JSON stage logs, bad input (422) and a failing service (502).

## Company practice and Cloud Run authentication

`POST /questions` additionally accepts `company_specific` (boolean, default false),
`company` (`microsoft`, `amazon`, `google`) and `exclude_question_ids`. The page loads
the catalog from `/companies` and enables a company selector when opted in. Company
practice is clearly marked as curated practice, rather than verified company questions.

`POST /analyze` additionally accepts multipart `company_specific` and `company`;
the page sends the context belonging to the selected question. The gateway forwards
it for grading and the result page displays `company_feedback`, verified quotations
and uncertainty alongside the existing seven scores.

Every request has an echoed/propagated `X-Request-ID`; grading also carries
`X-Session-ID`. HTTPS downstream URLs get a cached audience-specific identity token
from the gateway's attached GCP account; local HTTP URLs do not. Cloud Storage mode and deployment are described in the sections above.
