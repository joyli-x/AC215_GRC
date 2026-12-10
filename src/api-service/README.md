# api-service

The gateway API of the app. It serves no page: the page is the frontend service (`src/frontend`, nginx), which
forwards `/api/*` here, and this is the only backend the browser reaches. Behind it, it calls three services
over the compose network:

| Service | Address inside compose | Used for |
|---|---|---|
| `audio` (`src/audio`) | `http://audio:8000` | transcript, pace, fillers, pauses, pitch |
| `visual` (`src/visual`) | `http://visual:8000` | gaze, head pose, expression, video quality per 2 s window |
| `interview-rag` (`src/interview-rag`) | `http://interview-rag:8080` | picking questions, grading the answer |

## Flow

1. **Questions.** The page sends the job description and résumé to `POST /questions`, which forwards them to RAG
   `/v1/questions/select` and returns 4 questions from the bank.
2. **Answer.** The user records an answer to one question and uploads it to `POST /analyze`. On Cloud Run, which
   refuses request bodies over 32 MiB, the page first asks `POST /uploads` for a signed URL, `PUT`s the video
   straight into the sessions bucket, then calls `POST /analyze` with the `upload_id` instead of the file.
3. **Analyze.** `POST /analyze`:
   - saves the upload as `/sessions/<session_id>/<session_id>.<ext>` (the shared folder that audio and visual also mount);
   - sends `{session_id, media_uri}` (a local path, or `gs://…` on Cloud Run) to audio and visual at the same time;
   - builds `delivery_signals` from both results;
   - sends the transcript, the question and `delivery_signals` to RAG `/v1/answers/evaluate`;
   - returns everything as one JSON object, saves it as `/sessions/<session_id>/result.json` and one history row
     in Postgres; the video itself is deleted once audio and visual have read it.

## Endpoints

Tracked practice and learner memory are documented in [LLM/RAG MS4](../../docs/LLM_RAG_MS4.md):
`PUT/GET/DELETE /learner/memory`, `POST /practice-rounds`, `GET /practice-rounds/{id}`, text answer submission,
and lowest-score follow-up selection. For tracked video, add `practice_id`,
`question_id` and a stable `attempt_id` to `/analyze`. Every endpoint knows the browser by the same
HttpOnly `grc_learner` cookie (below); none takes a user id.

| Request | What it does |
|---|---|
| `GET /` | JSON `{service, docs, health, page}`: a pointer to `/docs`, `/health` and the frontend. No page is served here any more |
| `GET /health` | `{"ok": true, "mock": false, "storage": "...", "history": "postgres" \| "sqlite" \| "down", "services": {"audio": "ok", "visual": "ok", "rag": "ok"}}`. The downstream probes are cached for 120 s when all are ok (15 s otherwise, so a recovered service shows up quickly) and skipped while this instance is analyzing (a probe would start a second 4 GiB audio/visual instance; with several api-service instances, another instance can still probe); a cold service that doesn't answer within 40 s shows `"starting"`, an unreachable one `"down"` |
| `GET /live`, `GET /ready` | Kubernetes probes (infra/k8s). `/live`: `{"ok": true}`. `/ready`: `{"ready": true, "history": "postgres" \| "sqlite" \| "down", "pod": "<hostname>"}`; with `RUNTIME_ENV=kubernetes` it answers 503 unless `DATABASE_URL` is Postgres, `SESSIONS_BUCKET` and `LEARNERS_BUCKET` are set and the hash salt isn't the default. A database that is down is reported, not a 503: answers are still analyzed (history `history_unavailable`) |
| `GET /me` | `{"id": "<first 8 characters of this browser's pseudonym>"}`, shown in Settings |
| `GET /sample` | a saved real result (`static/sample.json`), for demos without uploading |
| `POST /questions` | JSON `{job_description, resume_text, num_questions}` → RAG question selection |
| `GET /companies` | Proxies RAG's supported company practice catalog |
| `POST /uploads` | JSON `{filename, content_type, size}` → `{upload_id, url, method: "PUT", headers, max_bytes, expires_in}`: a V4 signed URL (30 min, up to 500 MB) into `uploads/<pseudonym>/` in the sessions bucket. Only with `SESSIONS_BUCKET` (Cloud Run); otherwise `404` and the page sends the file to `/analyze`. `403` without the identity cookie (the next `/analyze` could never find the upload), `413` over 500 MB, `422` bad type/size |
| `POST /analyze` | multipart: `video` **or** `upload_id` (from `/uploads`; only this browser's own uploads are found, checked before any Session ID is claimed or folder written: an unknown one is `422`, one already analyzed `409`; finding it spends it, so an `/analyze` refused later (a round or question that isn't there, an upload refused below) can't be repeated with the same `upload_id`; one stored with a `Content-Encoding` (it could unpack past 500 MB in audio and visual) or older than 6 hours (it could outlive its `.taken` marker, so one ticket would buy a second analysis) `422` and deleted). A typed Session ID this answer claimed is given back when nothing of the answer is kept (failed, too long, or no history row). A `question_id` the bank no longer has is graded against `question_text`; optional `session_id`, `question_id`, `question_text`, `parent_session_id`, `company_specific`, `company`; tracked rounds add `practice_id`, `attempt_id` |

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

A `session_id` belongs to the first browser that used it (its pseudonym is written to `owner.json` in the session
folder); `/analyze`, consent or calibration with someone else's id is `409`. Leave it empty and the server makes one.
Requests that spend model time (`/questions`, `/uploads`, `/analyze`, calibration, practice rounds) are limited per
browser and per instance; a direct upload is charged once, at `/uploads` (its `/analyze` isn't charged again; with `MOCK=1` every `/analyze` and calibration is charged, as each still writes a folder and a history row), (`RATE_PER_BROWSER`, `RATE_PER_INSTANCE` per 10 minutes): `429` beyond that. Analyses and calibrations running at once are capped too, at `RUNNING_PER_BROWSER` (2) per browser and `RUNNING_PER_INSTANCE` (8: below the 10-request concurrency, above Cloud Run's scale-out target of 6, so a second instance starts before anyone is refused) per instance: `429` beyond that (the instance-busy one with `Retry-After: 10`, which the page retries), and `POST /uploads` says so before the PUT. Each holds a request slot for minutes, so short calls (`GET /me`, `/health`, history) always find one. History reads (`GET /sessions`, `GET /sessions/{id}`, its followups, `GET /progress`) have their own budget, 300 per browser and 3000 per instance per 10 minutes (one Open-and-Back from Progress is 4 reads), so answering many questions never blocks Progress. Every route that loads the whole practice-memory document (`GET /learner/memory`, `GET /practice-rounds/{id}`, `POST .../followup`, `POST .../answers`, `POST /practice-rounds`) is charged to a `memory-read` budget of the same size, whatever it answers (a refusal or a re-sent graded answer included). Every API reply is sent with `Cache-Control: no-store`, so nothing of a deleted history or memory stays in the browser's disk cache. Uploads are streamed to storage in 8 MiB chunks (the calibration clip too) and a multipart video's spooled copy is closed once stored. Requests that
send no cookie share one per-browser budget. Consent (30 per browser) and withdrawal (10 per code) have budgets of their
own, so answering many questions never blocks a withdrawal. Limits: the counters are per instance (up to
`MAX_INSTANCES`), and a script that fetches a new cookie every few requests can still spend an instance's budget;
stopping that needs an edge limit by IP (e.g. Cloud Armor), which this project doesn't run.

If one of audio or visual fails, the response is still `200` with `status: "partial"` and an `unavailable` list naming the
missing service (grading is skipped when audio is missing). Only when both fail is it `502` with `{"detail": "..."}`.
Audio or visual answering Cloud Run's `429` (every instance busy: visual takes one video per instance, at most 3) is
not a failure: the call is sent again with backoff for up to `BUSY_WAIT_S` (600 s), and `/health` reads that service
as `busy`, not down.
A video longer than 10 minutes (`MAX_MEDIA_S` in audio and visual, which measure it) is `422` "This video is longer
than 10 minutes. ...", so a length the browser couldn't read is still capped.
`grading` = `{"status": "done"|"skipped"|"unavailable", "reason": null|"no_question"|"audio_unavailable"|"no_speech"|"rag_unavailable"}`. A silent recording is `complete` with reason `no_speech` (audio worked, heard nothing); an audio HTTP failure is `partial` with `audio_unavailable`.

Live API reference: `/docs` (FastAPI's page, generated from the code).

### Who is who: one browser cookie (`identity.py`)

Users have no accounts. When the page opens, its `GET /me` (with the header `X-GRC-Page: 1`) gets **`grc_learner`**
if it has none: a random
43-character token, HttpOnly (the page's JavaScript can't read or lose it), `SameSite=Strict`, one year, `Secure` on
https. Every later response sets the same token again with a fresh year, so a browser in use never loses its history.
Everything per user keys off that one token:

| What | Key |
|---|---|
| Saved answers and progress (Postgres) | `user_hash = HMAC-SHA256(GAZE_USER_HASH_SALT, token)` |
| Consent records, withdraw code | the same `user_hash` |
| Session-id ownership (`owner.json`) | the same `user_hash` |
| Practice memory and rounds (`learners/<sha256(token)>/memory.json`, `LEARNERS_BUCKET` or local files; each write is generation-conditional, and the document keeps the ids of its last 16 writes, so a write whose reply was lost is found saved even under a newer one, never applied twice) | a hash of the token |

The token itself is never stored or logged. There is **no `X-Client-ID` header and no `client_id` field**: a header
or body naming a browser is ignored. `GET /me` returns the first 8 characters of `user_hash`. Clearing cookies starts
a new, empty identity (consent can still be withdrawn with the withdraw code, below).

A request that sends **no** cookie (cookies off, or a script without a jar) is a new browser every time, so nothing it
saved could be found or deleted again. Such a request keeps nothing: `/analyze` still answers, with
`history: {"saved": false, "reason": "no_cookie"}`, and stores no result; a typed Session ID, practice rounds,
`PUT /learner/memory`, `POST /uploads`, consent and calibration are `403` ("Cookies are off in this browser ..."). The page calls
`GET /me` when it opens, so its later requests carry the cookie. Only that call gets a new cookie: a link or form from
another site arrives without the `SameSite=Strict` cookie even when the browser has one, and setting a new one then
would cut the browser off from its history (a custom header can't be sent cross-site without a CORS preflight, which
is never granted). JSON bodies over 512 KiB are `413`; only `/analyze` and calibration take big (multipart) bodies: up to 33 MiB with a bucket (the page sends a video over 30 MiB by signed URL), 501 MiB without one (local compose), counted as they stream in, since FastAPI parses every form field into memory first.

With curl, keep a cookie jar and call `/me` first, or nothing is kept:

```bash
curl -s -c jar -b jar -H 'X-GRC-Page: 1' http://localhost:8000/me
curl -s -c jar -b jar -X POST http://localhost:8000/analyze -F video=@../../data/clips/long_pause.webm
curl -s -c jar -b jar http://localhost:8000/sessions
```

### Saved sessions and progress (`sessions_db.py`)

One row per analyzed answer in table **`practice_sessions`** in Postgres: the `postgres` service in compose, Cloud SQL
instance `grc-pg` (project `ac215-peter`, `us-central1`) on Cloud Run, where `DATABASE_URL` comes from the secret
`database-url` and connects through the Cloud SQL socket. With no `DATABASE_URL` it uses SQLite at
`<SESSIONS_DIR>/sessions.db`, so a bare `uvicorn main:app` or a test run needs no setup. The table is created on first
use; there are no migrations to run.

| Request | What it does |
|---|---|
| `POST /analyze` | after the analysis, saves a row for this browser: question, rubric scores + mean, weakest dimension, words/min, fillers/min, pauses, long pauses, eye contact, face visible, time. The response gains `history: {"saved": true, "parent_session_id": ...}`, or `{"saved": false, "reason": "history_unavailable" \| "no_cookie" \| "session_id_taken"}` (the last: a typed Session ID whose folder this browser's own "Delete my history" emptied while the answer ran, and another browser then claimed, or one another browser's history row still holds). A database outage never fails the analysis, and neither does a storage error while an answer that keeps nothing gives back its folder or typed Session ID (that cleanup is best effort; an owner check storage can't answer keeps nothing, `history_unavailable`). The full result (`result.json`) is stored only with a saved row: "Delete my history" finds an answer's files through its row, so `result.json` is written first and removed again if the row can't be saved (a delete that lists the row always finds the file). If storing `result.json` fails, the answer still comes back and its row stays, with `history.result_stored: false` |
| `POST /analyze` with `parent_session_id` | marks the answer as a retry of that session (ignored unless it belongs to the same browser) |
| `GET /sessions?offset=0` | this browser's saved answers, newest first, 200 at a time from `offset` (0 to 2³¹−1, else 422), and how many there are in all: `{"sessions": [row, ...], "total": n}` |
| `GET /sessions/{id}` | `{"session": row, "result": <full /analyze result>, "attempts": [first, ..., this], "retries": [...]}`; 404 for another browser's session. `result` is `null` if the folder now belongs to another browser (files deleted earlier, row kept, id claimed again) |
| `POST /sessions/{id}/followups` | `{"followups": [...]}` from the saved analysis: measurable retry goals plus the grader's optional new question (free text, no bank `question_id`). Same browser check as `GET /sessions/{id}` (404 for another browser's session or a result no longer stored); no model call. The answer goes through `/analyze` with `parent_session_id`, for fresh scores and a comparison |
| `GET /progress` | `{"session_count": n, "metrics": {"score_mean" \| "speaking_rate_wpm" \| "fillers_per_min" \| "long_pause_count" \| "gaze_on_camera": {"better": "higher" \| "lower" \| "target", "series": [{session_id, created_at, value}], "first", "latest", "count", "change"}}}`: the series holds the newest 500 answers; first, latest and count are over every answer |
| `DELETE /sessions` | deletes this browser's rows **and** each answer's stored files (`result.json`, audio/visual outputs), locally or in the bucket: `{"deleted": n}`, plus `"not_deleted": m` when some files couldn't be deleted now (their rows stay, so pressing again retries). A folder another browser now owns is left alone. Consented calibration data stays (it has its own withdrawal, below), and so does `owner.json` while it does. Practice memory is separate: `DELETE /learner/memory` |

A browser only ever sees its own rows. Database down → 503 `"Session history is unavailable right now."`;
`/health` reports `history: "postgres" | "sqlite" | "down"` (or `"checking"` while a first check is still running),
checked at most every 30 s; `/health` itself answers within 4 s (a downstream service still being probed reads
`"starting"`, and while this instance is analyzing a stale non-ok state reads `"busy"`). The check and each
answer's history write run on four threads of their own and are waited for at most 8 s on the event loop
(then "down", or `history_unavailable`); connections time out after 5 s, statements after 10 s, and after a
failed first connection callers fail at once for 10 s. So a database that stops answering can't hold the
threads uploads and storage use. At startup the instance connects before it takes requests (retrying at once
for up to 30 s): a new Cloud Run instance's Cloud SQL socket can appear seconds late, and the request that
started the instance would otherwise read history as down and save its answer nowhere. A failed check logs
its error type (`stage: history_check`). "Delete my history" deletes each answer's files, then exactly the rows it listed: a row
replaced meanwhile (an answer under the same id finishing in another tab) stays, with its new files and its
folder's `owner.json`.

Python helpers for retries: `sessions_db.first_attempt(session_id, user)`, `sessions_db.attempt_chain(...)`,
`sessions_db.get(...)`, where `user = main.current_user(request)`.

Next steps on Results are computed by the page itself (`src/frontend/logic.js`, `localFollowups`); there is no
`/sessions/{id}/followups` endpoint.

### Consented gaze training data

Contract and flow: `docs/gaze_training_data.md`. The page's "Eye-contact calibration" card (Answer tab) and
"Settings → Withdraw" drive these:

| Request | Body | Does |
|---|---|---|
| `POST /sessions/{id}/consent` | JSON `{"training_consent": bool, "consent_version": "2026-11-v1"}` | claims the session id for this browser (409 if another owns it; practice-round ids are refused), writes `consent.json` with this browser's `user_hash` and an index entry `consents/<user_hash>/<id>`; returns `withdraw_code`. A "no" (`training_consent: false`) also deletes calibration features already kept for the session (a run still measuring reads consent again at its end). The page uses a separate session id for calibration, not an answer's |
| `POST /sessions/{id}/calibration` | multipart `video` (.webm) + `gaze_task` (JSON string, validated: known targets, `end_s > start_s`, in order, at least one `camera` step; else 422) | saves `calibration.webm` + `gaze_task.json`, then calls visual with `keep_features = consent given and not withdrawn`; visual keeps `calibration_evaluate.parquet` only then. Consent is read again after visual: withdrawn meanwhile → nothing is kept. Visual down → `status: "partial"` and `keep_features: false`: nothing was measured, so `gaze_task.json` isn't kept either. A clip whose store fails part-way is removed. One upload of a session is measured at a time (`409` while another runs, as they would share `calibration<ext>`; a lock, `calibrating.json`, expires after a crashed run), and a session whose features are already kept answers `already_measured: true` without measuring again. `POST /sessions/{id}/consent` with a "yes" answers the same `429` as the running cap before the one-minute task, so a full browser or instance is refused before it, not after; a "no" is never refused for lack of room. The lock is only taken by a create-only write (locally written whole, then linked into place, so it is never seen empty), and an expired one is deleted only while it is still that one. Kept features always come with `gaze_task.json` (training skips them without it): a run that keeps them, and the already-measured reply, write the step times again if a "no" then "yes" meanwhile deleted them, before consent is read the last time (a withdrawal writes consent first and deletes after, so it never leaves them behind). |
| `POST /consent/withdraw` | JSON `{}` (this browser, by its cookie), `{"withdraw_code": "<code>"}`, or `{"client_id": "<id>"}` (the random id of the page served at `/` until 2 Dec 2026, which never showed a code; `GET /` in a browser still offers that withdrawal, and the id grants nothing else). An empty body counts as `{}`; a body that isn't JSON is `400`, and one that isn't an object, has other keys, or sends a key as `null` `422` (never read as "this browser") | for every session with that user's hash (found through the `consents/<user_hash>/` index, not by reading every consent; the first withdrawal on an older store builds the index once): sets `withdrawn_at`, deletes `calibration_evaluate.parquet` and any calibration clip left, then drops the session's index entry (a consent given again re-adds it; one still holding a calibration's lock keeps it, as visual may still write features there), so withdrawing again costs nothing; returns the count. At most 2 withdrawals run at once per instance (`429` with `Retry-After: 30` beyond that, before the per-code budget is charged) |

Withdrawing without the page: the consent response includes `withdraw_code` (the 64-hex pseudonym). The page
should show it for the user to keep. With it, consent can be withdrawn after clearing the browser or from another device:

```bash
curl -X POST http://localhost:8000/consent/withdraw -H 'content-type: application/json' \
     -d '{"withdraw_code": "<code>"}'
```

`GAZE_USER_HASH_SALT` comes from Secret Manager (`gaze-user-hash-salt`) on Cloud Run and defaults to a fixed dev
value in compose. Without consent the calibration still runs (per-person calibration later); nothing is kept.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `AUDIO_URL`, `VISUAL_URL`, `RAG_URL` | `http://localhost:8002`, `:8003`, `:8090` (the ports in "Run without Docker") | the other services. Compose sets `http://audio:8000`, `http://visual:8000`, `http://interview-rag:8080`; Cloud Run gets the services' `https://` URLs, which get an identity token for this service's service account on every call; `http://` get none |
| `SESSIONS_DIR` | `sessions` | local folder shared with audio and visual |
| `SESSIONS_BUCKET` | unset | if set, uploads go to `gs://<bucket>/sessions/<id>/raw-<random>.<ext>` (deleted after analysis) and `result.json` is written next to it; the services receive the `gs://` address. Also turns on `POST /uploads` |
| `LEARNERS_BUCKET` | unset | practice memory (résumé, job description, rounds) in `gs://<bucket>/learners/`; unset → the sessions bucket if `SESSIONS_BUCKET` is set, else local files under `SESSIONS_DIR/_learners` |
| `RATE_PER_BROWSER`, `RATE_PER_INSTANCE` | `60`, `400` | expensive requests allowed per 10 minutes |
| `MOCK` | unset | `1`: answer `/questions` and `/analyze` from `static/sample.json` without calling any service |
| `GAZE_USER_HASH_SALT` | dev value | secret salt for `user_hash` in `consent.json`, `owner.json` and the history table (Secret Manager on Cloud Run; the service refuses to start there without it) |
| `DATABASE_URL` | unset → SQLite in `SESSIONS_DIR` | saved sessions; compose sets `postgresql+psycopg://…@postgres:5432/…` from the `POSTGRES_*` defaults; Cloud Run reads it from the secret `database-url` (Cloud SQL `grc-pg`) |

Each request to audio, visual and RAG writes one JSON log line
(`session_id, service, stage, duration_ms, status, error`), plus `upload` and `total` stages.

## Deploy on Cloud Run

```bash
bash infra/deploy_api_service.sh          # from the repo root; see infra/README.md
```

It also deploys on every push to `main` (`.github/workflows/cd.yml`, setup in `docs/CD.md`). The app's public URL is
the frontend's (https://frontend-ffhi3dlfja-uc.a.run.app); this service's URL
(https://api-service-ffhi3dlfja-uc.a.run.app) is the API only.

## Run

From the repo root (the RAG service needs a GCP key in `../secrets`, see `src/interview-rag/README.md`):

```bash
docker compose up -d --build frontend      # also starts api-service, audio, visual, interview-rag, chromadb, postgres
open http://localhost:3000                 # the app; the API itself is at http://localhost:8000/docs
docker compose logs -f api-service audio visual
docker compose down
```

The first start of `audio` downloads the Whisper models (cached in the `whisper_cache` volume afterwards).
Uploads and results appear in `./sessions/` on your machine (git-ignored); compose's one-shot `sessions-init`
service makes that folder writable for api-service (uid 1000), so there is nothing to `chmod`.

### Run without Docker

Start each service on the port below; these are api-service's built-in defaults, so the URLs only need passing
if you pick other ports:

| Service | Start it (from its folder) | URL to pass |
|---|---|---|
| audio | `uv run uvicorn app.api:app --port 8002` (`src/audio/README.md`) | `AUDIO_URL=http://localhost:8002` |
| visual | `uv run uvicorn api:app --port 8003` (`src/visual/README.md`) | `VISUAL_URL=http://localhost:8003` |
| interview-rag | `uv run gunicorn --bind 127.0.0.1:8090 main:app` (`src/interview-rag/README.md`) | `RAG_URL=http://localhost:8090` |

```bash
cd src/api-service
SESSIONS_DIR="$PWD/sessions" \
AUDIO_URL=http://localhost:8002 VISUAL_URL=http://localhost:8003 RAG_URL=http://localhost:8090 \
  uv run uvicorn main:app --port 8000
```

These are the same host ports `docker-compose.yml` publishes (audio 8002, interview-rag 8090; visual has none, so
8003 is free). Audio and visual open the video at the path api-service sends them, so give api-service an absolute
`SESSIONS_DIR`. Or skip the others: `MOCK=1 uv run uvicorn main:app --port 8000` answers from `static/sample.json`.
Mock mode never grades, so it starts no practice rounds (`POST /practice-rounds` is `503`, and the page offers untracked
questions instead).

## Tests

Full strategy, coverage commands and the Docker-free backend HTTP harness:
[TESTING.md](../../docs/TESTING.md).

```bash
cd src/api-service
uv sync
uv run pytest
```

The tests replace the three services with fakes, so no other container needs to be running. They cover
the merge of the three answers, Cloud Storage mode (faked bucket), direct uploads, the identity cookie and
session ownership (409), deleting history, the identity-token header, mock mode, the JSON stage logs, bad input
(422) and a failing service (502). CI runs them on Python 3.12 (the Dockerfile's) and fails under 70% coverage of
`main`, `practice`, `sessions_db`, `identity`, `learner_store` and `learner_memory`.

History tests (`tests/test_sessions_db.py`) use a fresh SQLite file per test. To run them against a real
Postgres, as CI does:

```bash
docker run -d --rm --name pg -e POSTGRES_USER=t -e POSTGRES_PASSWORD=t -e POSTGRES_DB=t -p 55432:5432 postgres:16-alpine
TEST_DATABASE_URL=postgresql+psycopg://t:t@localhost:55432/t uv run pytest
```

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
