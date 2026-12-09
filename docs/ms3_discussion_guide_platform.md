# MS3 discussion guide: platform (api-service, cloud setup, integration)

Owner: Yide. For the whole team, so anyone can answer the TF's questions about this part.

> **Written for MS3; since then:** api-service no longer serves a page (`GET /` returns JSON). The app is the
> frontend service, https://frontend-ffhi3dlfja-uc.a.run.app, which forwards `/api` to api-service; the
> api-service URL below is the API only. Users are identified by one HttpOnly cookie (`grc_learner`), not a
> `client_id`. Current design: [DESIGN.md](DESIGN.md).
Code: `src/api-service/`, `infra/`, `docs/gaze_training_data.md` (the api-service and frontend parts).

## What this part is

api-service is the only service the browser talks to. It serves the web page, stores the uploaded
video, calls audio and visual in parallel, then sends the transcript plus delivery signals to
interview-rag for grading, and returns one JSON result. On Cloud Run it is the public front door;
the three services behind it are private.

```
browser ──► api-service (public) ──► audio (private)      ─┐ parallel
                 │                ──► visual (private)     ─┘
                 │                ──► interview-rag (private), after audio
                 └── gs://ac215-grc-sessions/sessions/<id>/raw.webm, result.json, consent.json, …
```

## Key decisions and why

| Decision | Alternatives | Why this one |
|---|---|---|
| **One GCP project (`ac215-peter`), one region (`us-central1`), one Artifact Registry repo, one service account per service** | Each person's own project; one shared service account | One project keeps IAM, logs and the budget alert in one place. One service account per service means each gets only the permission it needs (audio/visual: the sessions bucket; interview-rag: Vertex AI; training/pipeline: the ML bucket + the W&B secret). Everything is in `infra/gcp_setup.sh`, idempotent, so it is reproducible and reviewable. |
| **Cloud Storage replaces the shared folder** (`SESSIONS_BUCKET`), local folder kept for compose | Mount a shared disk; send the bytes to each service | Cloud Run instances have no shared disk, so the bucket is the only thing all four services can see. api-service passes a `gs://` address; services download it. The local path mode still works, so `docker compose up` is unchanged for development. |
| **Private services + identity tokens** rather than public URLs or API keys | Public services; a shared secret header | Cloud Run's own IAM: only `api-service@` has `run.invoker` on audio, visual and interview-rag. api-service fetches an identity token for its own service account per audience and caches it (`auth_headers()`); nothing to rotate, nothing in the repo. `http://` addresses (compose) get no token, so the same code runs locally. |
| **Requests carry both `media_uri` and `media_path`** | Rename the field everywhere at once | `media_uri` is the agreed contract (local path or `gs://`); `media_path` is what the MS2 services already read. Sending both let each owner migrate on their own schedule without breaking integration. |
| **One long request, no async job queue** | `POST /analyze` returns a job id, the page polls | Cut from MS3 on purpose: Cloud Run allows 60-minute requests and a clip takes 1–3 minutes, so a queue (Cloud Tasks + worker) would add moving parts without changing what the user sees. The `05_session.json` status design is kept for later. |
| **Graceful partial results** (`status: "partial"`, `unavailable: [...]`) | Fail the whole request if any service fails | Audio and visual are independent; if one is down the user still gets the other. Grading needs the transcript, so it is skipped only when audio failed. This also makes the demo robust to cold starts. |
| **One JSON log line per stage** with `session_id, service, stage, duration_ms, status, error` (+ `request_id`) | Free-text logs | Cloud Logging turns JSON lines into fields, so one query (`jsonPayload.session_id="…"`) shows one answer across all four services. Same format in every service was a day-1 agreement (`templates/README.md` §6). |
| **`MOCK=1` mode** | Deploy only when everything else is deployed | api-service answers from a saved real result without calling anything. It let the front door be deployed and demoed on day 1, and lets the frontend be developed with no other container running. |
| **Deploy = one script per service, image tag = git commit** (`infra/deploy_api_service.sh`, `deploy_visual.sh`) | Click-ops in the console; `latest` tags | Redeploy is "run it again"; the tag tells you exactly which commit is live; Cloud Build builds the image so nobody needs Docker locally. |
| **Consent data: pseudonymous `user_hash` = HMAC(secret salt, browser id)** (`docs/gaze_training_data.md`) | Store the browser id; plain SHA-256 | The classifier's evaluation needs "same person" across sessions, not identity. HMAC with a salt from Secret Manager means the hash cannot be reversed by guessing ids, and the browser id is never stored or logged. Opt-in, unticked by default, withdrawable (`POST /consent/withdraw` deletes the kept features). |
| **Calibration task times are measured from `recorder.onstart`** | Wall-clock timestamps; a fixed schedule | The labels are only as good as the alignment between prompt times and the video. `performance.now()` relative to the moment the recorder actually started is what the training side trims against; the 0.8 s blank gaps keep eye movements between targets out of the labelled ranges. |

## How it ties into the other parts

- **Audio (Elizabeth, Kefan):** api-service sends `{session_id, media_uri, media_path}`; audio reads the
  `gs://` clip and writes its outputs next to it. `delivery_signals` (WPM, fillers, pauses, pitch) come from
  audio's `metrics`. Optional `context_terms` for Whisper is in the contract but not yet filled by api-service.
- **Visual (Elaine):** same request plus, for calibration clips, `keep_features`. Visual's per-window
  `gaze_on_camera_ratio` feeds `delivery_signals`; with consent it writes `calibration_evaluate.parquet`,
  which `src/training/ingest_sessions.py` turns into gaze-classifier training data.
- **RAG (Joy):** `/questions` is proxied to `/v1/questions/select`; `/analyze` calls `/v1/answers/evaluate`
  with the transcript, the question (bank id or free text) and `delivery_signals`; `company_specific`/`company`
  are passed through.
- **Training (Elizabeth):** the `training@` and `pipeline@` service accounts, the ML bucket and the W&B secret
  come from `infra/gcp_setup.sh`; W&B entity `benzyl`.

## Numbers worth knowing

| Item | Value |
|---|---|
| api-service tests | 27 (fakes for the three services, Cloud Storage mode with a fake bucket, identity tokens, mock mode, stage logs, consent/calibration/withdraw) |
| Cloud Run settings | api-service: public, 1 GiB, timeout 3600 s, max 3; visual: 4 GiB / 2 CPU, timeout 900 s, private |
| Budget | $40 alert at 50/90/100 % on the $50 education credit |
| Live URL | https://api-service-ffhi3dlfja-uc.a.run.app (`/health`, `/docs`) |

## Questions the TF may ask, and short answers

- *Why not one service?* Each module has different dependencies (WhisperX ≈ 4 GB image, MediaPipe, ChromaDB
  + Gemini); separate services scale and fail independently, and each owner deploys their own.
- *How do you know which service failed?* `status: "partial"` + `unavailable` in the response, and the
  `session_id` field in every log line across services.
- *What happens on a cold start?* Private services scale to zero; the first call waits (visual ≈ 10 s,
  audio longer). `/health` probes allow 15 s; `/analyze` allows 15 min per service.
- *Is user data protected?* Videos stay in a private bucket readable only by the team's service accounts;
  training uses landmark features, never video; consent is opt-in and withdrawable.
- *What would you do next?* Async jobs with polling (Cloud Tasks), `context_terms` from the JD, a Cloud
  Monitoring dashboard from the log-based metrics, and retention/deletion of session folders.
