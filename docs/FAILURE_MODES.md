# What happens when something fails

How each part of the system fails, what the user sees, how we notice, and how it recovers.
Principle: **one broken part should cost the user only that part's feedback, never the whole result.**

## During an analysis (`POST /analyze`)

api-service (the gateway) calls audio and visual in parallel, then interview-rag for grading. Each call
that fails (unreachable, error status or timeout) is recorded instead of failing the whole request.

**Grading runs only when all three hold:** a question was chosen, the audio call succeeded, and the
transcript is not blank. The result's `grading` field says what happened:
`{"status": "done" | "skipped" | "unavailable", "reason": null | "no_question" | "audio_unavailable" | "no_speech" | "rag_unavailable"}`.

| What fails | What the user gets | `status` | How we notice | Recovery |
|---|---|---|---|---|
| **audio** (down, error, timeout) | Face and gaze results, plus a notice: speech analysis unavailable. Content grading is skipped (it needs the transcript): `grading.reason` = `audio_unavailable` | `partial` | `"unavailable": [{"service": "audio", ...}]` in the result; api-service logs a `WARNING` line with `"status": "partial"`; the health pill shows audio down | Cloud Run starts a new instance on the next request; `restart: unless-stopped` locally; redeploy with `src/audio/deploy.sh` |
| **visual** | Transcript, speech metrics and content grading, plus a notice: face and gaze analysis unavailable | `partial` | Same, with `"service": "visual"` | Same |
| **interview-rag** during grading | Speech and face results, plus a notice: content grading unavailable (`grading.reason` = `rag_unavailable`) | `partial` | Same, with `"service": "rag"` | Same; Gemini quota or outage shows up here too |
| **audio and visual both** | HTTP 502 naming both services; nothing to show | — | 502 in api-service logs | Same |
| Nothing fails, but the recording is silent or inaudible | Audio **succeeds** with an empty transcript and a `NO_SPEECH` warning; face results as normal; the page says "No speech was found in the recording" and grading is skipped (`grading.reason` = `no_speech`), so a blank answer is never sent to Gemini | `complete` | `NO_SPEECH` in the audio JSON; no WARNING log, because nothing broke | User checks the microphone and records again |
| Pitch measurement inside audio | Everything else from audio; pitch fields `null` | `complete` | `PROSODY_UNAVAILABLE` warning in the audio JSON | Automatic; nothing to do |
| A misheard word (e.g. "Kenya's neighbor") | No error: the transcript is wrong in that place, and grading reads it as said | `complete` | Only by evaluation against hand labels (WER, technical-term recall) | Planned: technical terms as context (`asr_dump.py --context-terms`), Whisper's own word confidence |
| Upload with a bad file type or session id | HTTP 422 with the reason | — | Request log | User fixes the input |

**Blank transcript vs audio failure.** Both end with no transcript and no grade, but they are different:

| | Silent recording | Audio service failed (e.g. HTTP 500), visual worked |
|---|---|---|
| Audio call | Succeeded (HTTP 200) | Failed |
| `status` | `complete` (nothing broke) | `partial` |
| `unavailable` | `[]` | `[{"service": "audio", "detail": "HTTP 500: ..."}]` |
| `audio` in the result | Present: empty transcript, `NO_SPEECH` warning | `null` |
| `grading.reason` | `no_speech` | `audio_unavailable` |
| Page | "No speech was found in the recording…" | "Speech analysis was unavailable for this answer…" + partial-result notice |
| Logs | Normal stage lines | `WARNING` line with `"status": "partial"`, `"unavailable": "audio"` |
| Tests | `test_blank_transcript_is_a_complete_result_not_a_failure` | `test_audio_http_failure_with_visual_is_partial_not_no_speech` |

Find one answer's path through every service: Logs Explorer, `jsonPayload.session_id="<SESSION_ID>"`.
All partial results: `jsonPayload.status="partial"`.

## The gateway itself (api-service) is down

api-service is the only public service and the only one allowed to call audio, visual and
interview-rag (they are private on Cloud Run). So when it is down, **no new analysis can be
dispatched**: nothing reaches the model services, even though they are healthy.

| Situation | What the user gets | How we notice | Recovery |
|---|---|---|---|
| Opening or hard-refreshing the page (MS3) | The page does not load at all: api-service also serves `index.html` | Cloud Run error rate / request logs; `docker compose ps` | Cloud Run starts a new instance on the next request; locally `restart: unless-stopped` |
| A page already open, then submitting an answer | The upload fails with a network error; no job is sent to audio or visual | Browser error; no api-service log line for that session | Same; the user resubmits |
| api-service dies during an analysis | The request is synchronous, so the answer's result is lost. Audio and visual may finish and write their JSON to the session folder, but nobody merges them or calls grading | The session folder has audio/visual JSON but no `result.json` | The user resubmits |

From MS4 the page has its own container, so it still loads when api-service is down and shows
"Can't reach the server" instead of a blank screen, keeping the recording for a retry. Dispatch still needs
the gateway; surviving a gateway restart mid-analysis would need persisted job state (async jobs).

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
