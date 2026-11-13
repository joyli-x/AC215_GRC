# What happens when something fails

How each part of the system fails, what the user sees, how we notice, and how it recovers.
Principle: **one broken part should cost the user only that part's feedback, never the whole result.**

## During an analysis (`POST /analyze`)

api-service calls audio and visual in parallel, then interview-rag for grading. Each call that fails
(unreachable, error status or timeout) is recorded instead of failing the whole request.

| What fails | What the user gets | `status` | How we notice | Recovery |
|---|---|---|---|---|
| **audio** (down, error, timeout) | Face and gaze results, plus a notice: speech analysis unavailable. Content grading is skipped (it needs the transcript). | `partial` | `"unavailable": [{"service": "audio", ...}]` in the result; api-service logs a `WARNING` line with `"status": "partial"`; the health pill shows audio down | Cloud Run starts a new instance on the next request; `restart: unless-stopped` locally; redeploy with `src/audio/deploy.sh` |
| **visual** | Transcript, speech metrics and content grading, plus a notice: face and gaze analysis unavailable | `partial` | Same, with `"service": "visual"` | Same |
| **interview-rag** during grading | Speech and face results, plus a notice: content grading unavailable | `partial` | Same, with `"service": "rag"` | Same; Gemini quota or outage shows up here too |
| **audio and visual both** | HTTP 502 naming both services; nothing to show | — | 502 in api-service logs | Same |
| Pitch measurement inside audio | Everything else from audio; pitch fields `null` | `complete` | `PROSODY_UNAVAILABLE` warning in the audio JSON | Automatic; nothing to do |
| A misheard word (e.g. "Kenya's neighbor") | No error: the transcript is wrong in that place, and grading reads it as said | `complete` | Only by evaluation against hand labels (WER, technical-term recall) | Planned: technical terms as context (`asr_dump.py --context-terms`), Whisper's own word confidence |
| Upload with a bad file type or session id | HTTP 422 with the reason | — | Request log | User fixes the input |

Find one answer's path through every service: Logs Explorer, `jsonPayload.session_id="<SESSION_ID>"`.
All partial results: `jsonPayload.status="partial"`.

## Getting questions (`POST /questions`)

| What fails | What the user gets | How we notice |
|---|---|---|
| interview-rag or Gemini | HTTP 502 "RAG service unavailable"; the page shows the error | api-service and interview-rag logs; health pill |

## Startup (Docker Compose)

| What fails | Effect | How we notice |
|---|---|---|
| ChromaDB not healthy | The loader waits; interview-rag never starts (`depends_on`) | `docker compose ps` shows chromadb unhealthy; `docker compose logs chromadb` |
| The loader fails | interview-rag never starts (it waits for the loader to *complete successfully*) | `docker compose ps -a` shows the loader exited with a non-zero code; `docker compose logs interview-rag-loader` has the reason |
| Whisper models can't download or load | audio never becomes healthy (180 s start period) | `docker compose ps` shows audio unhealthy; its logs show the download or load error. In the cloud image the models are baked in |
| Out of memory (Docker Desktop's limit) | A container is killed | `docker compose ps -a` shows exit code 137; `docker inspect --format '{{.State.OOMKilled}}'` |

## Training (Vertex AI)

| What fails | Effect | How we notice | Recovery |
|---|---|---|---|
| W&B unreachable, or the key secret missing/empty | **The model and metrics are still saved** to Cloud Storage; the job logs a warning and reports `wandb_error` | Job logs (`gcloud ai custom-jobs stream-logs`) | Fix the secret, re-run `submit.sh` (same commit + config = same result) |
| The training code or data fails | Job state `JOB_STATE_FAILED` | `gcloud ai custom-jobs list`, then `stream-logs` | Fix, commit, re-run `submit.sh` |
| Uncommitted code | `submit.sh` refuses to build (so every run maps to a commit) | Message in the terminal | Commit first |

**Real example:** our first training job failed with "Secret … not found or has no versions" — the
secret existed but held no value. The job logs named the failing call; adding a secret version fixed
it. Since then, a W&B or secret failure no longer stops the model from being saved.
