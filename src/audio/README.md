# Audio service

Takes one recorded interview answer (webm/mp4) and returns a JSON of speech measurements:
the transcript with word timings, speaking rate, pauses, filler words, pitch and loudness, and
the stretches where the transcription might be unreliable. Every output is checked against
`templates/01_audio_features.schema.json` before it is written.

```
upload ──► s0 prep ──► s1 transcribe ──► s2 timing ──► s4 fillers ──► s3 prosody ──► s5 confidence ──► s6 assemble
           ffmpeg      WhisperX +        pauses,       um / uh /      pitch +         unclear-word       validate +
           16 kHz wav  alignment         WPM           like ...       loudness        spans              write JSON
```

| Stage | File |
|---|---|
| s0 prep | `app/stages/s0_prep.py` |
| s1 transcribe | `app/stages/s1_transcribe.py` |
| s2 timing | `app/stages/s2_timing.py` |
| s3 prosody | `app/stages/s3_prosody.py` |
| s4 fillers | `app/stages/s4_fillers.py` |
| s5 confidence | `app/stages/s5_confidence.py` |
| s6 assemble | `app/stages/s6_assemble.py` |
| Orchestration + API | `app/pipeline.py`, `app/api.py` |
| Evaluation + experiments | `eval/` |

Units, the shared timebase and the definitions behind each number are in `templates/README.md`.

## 1. Prerequisites

- **uv**: `curl -LsSf https://astral.sh/uv/install.sh | sh`
- **ffmpeg**: `brew install ffmpeg` (macOS) or `sudo apt install ffmpeg` (Linux)
- **Python 3.10–3.12** (uv installs it if missing)
- **Docker Desktop**, for section 5
- **DVC** (`uv tool install "dvc[gs]"`) and read access to `gs://ac215_grc`, only for the
  recordings in sections 4 and 7

## 2. Set up

Run everything in sections 2–4 and 7 from this folder:

```bash
cd src/audio
uv sync
```

The first `uv sync` downloads torch and WhisperX (a few GB). If another virtual environment is
active, run `deactivate` first.

## 3. Tests

```bash
uv run pytest
```

Expected: **140 passed, 1 skipped**, in a few seconds. Test inputs are in `tests/testdata/`, so
the suite runs on a fresh clone without `dvc pull`. The skipped test runs the real model on
real recordings and only runs when asked:

```bash
RUN_WHISPERX=1 AUDIO_CLIPS_DIR=../../data/clips uv run pytest tests/test_whisperx_slow.py -s
```

| Test file | What it checks |
|---|---|
| `test_timing.py` | Word cleanup, pauses, speaking rate |
| `test_fillers_prosody.py` | Filler rules; pitch and loudness on a known tone |
| `test_confidence.py` | Low-confidence spans |
| `test_contract.py` | Output matches the schema; invalid output is rejected |
| `test_edge_cases.py` | Messy input, empty answers, NaN, reruns, a missing schema |
| `test_pipeline_api.py` | A real webm through the API to a valid JSON (transcription faked for speed); no work files left behind; the `MAX_MEDIA_S` limit |
| `test_experiments.py` | Experiment logging and data-version tracking |
| `test_whisperx_slow.py` | The real model on real clips (opt-in) |

## 4. Run it locally

The recordings are tracked with DVC, not git. From the repo root run `dvc pull` once; the clips
land in `data/clips/`.

**One clip, from Python:**

```bash
uv run python -c "
import json; from app.pipeline import run_pipeline
print(json.dumps(run_pipeline('long-pause-test', '../../data/clips/long_pause.webm',
                              keep_dir='data/sessions/long-pause-test'), indent=2))"
```

Without `keep_dir` (and always through the API) the work files go to a temporary folder that is
deleted after the run. With it they stay in `src/audio/data/sessions/long-pause-test/` (git-ignored,
and separate from the DVC-tracked `data/` at the repo root):

| File | Contents |
|---|---|
| `01_audio_features.json` | The result other services read |
| `01_audio_frames.parquet` | Pitch and loudness every 10 ms |
| `audio_16k.wav` | The converted audio the model heard |

**As an API** (the same endpoint `api-service` calls):

```bash
uv run uvicorn app.api:app --port 8002
```

Port 8002 is the one Docker Compose publishes for audio. A local api-service must be started with
`AUDIO_URL=http://localhost:8002`: its built-in default (`localhost:8001`) is ChromaDB's port
(`src/api-service/README.md`, "Run without Docker").

Then, in a second terminal:

```bash
curl localhost:8002/health
curl -X POST localhost:8002/analyze -H "Content-Type: application/json" \
     -d '{"session_id": "api-test", "media_path": "../../data/clips/long_pause.webm"}'
```

| Response | Meaning |
|---|---|
| `200` | The JSON result (nothing is kept on disk) |
| `422` | Bad input: missing file or no audio track (`detail.stage` is `s0_prep`), audio longer than `MAX_MEDIA_S` (below), or a session id with characters other than letters, numbers, `-` and `_` |
| `500` | A stage failed; `detail.stage` names it |

## 5. Run in Docker

The service is the `audio` entry in the repo's `docker-compose.yml`. From the repo root:

```bash
docker compose up -d --build audio
curl localhost:8002/health
curl -X POST localhost:8002/analyze -H "Content-Type: application/json" \
     -d '{"session_id": "docker-test", "media_path": "/clips/long_pause.webm"}'
```

Inside the container, the schema is mounted at `/app/templates`, sessions at `/sessions`
(`./sessions` on your machine; audio only reads uploads there) and the recordings at `/clips`. The image installs from
`uv.lock` (`uv sync --frozen`) and uses CPU-only torch. The first start downloads the Whisper
and alignment models, which are then kept in the `whisper_cache` volume. To run the whole app
instead, see the root README (`docker compose up -d --build`).

## 6. Configuration

| Setting | Where | Default | Meaning |
|---|---|---|---|
| `MAX_MEDIA_S` | env var | `600` | Longest recording accepted, in whole seconds like the page's check (`src/frontend/logic.js`). ffmpeg stops extracting at `MAX_MEDIA_S + 2` s (timestamps rebuilt from the sample count, so a file with frozen timestamps can't run past it, and the wav capped at that many bytes), and longer audio is refused before transcription with `422` and `{"detail": {"error": "video_too_long", "limit_s": 600, "stage": "s0_prep"}}`, so a video whose length the browser could not read cannot run into the 900 s timeouts. visual has the same limit |
| `SCHEMA_DIR` | env var | nearest `templates/` folder | Where the schema is |
| `WHISPER_MODEL` | env var | `base` | Whisper model size (`base.en`, `small.en`, ...) |
| `HF_TOKEN` | `.env` (never committed) | none | Only if the voice-activity model asks for it |
| Pause, speaking-rate, filler and confidence rules | `app/config.py` | see file | Keep in sync with `templates/README.md` |

## 7. Experiments

Transcription is the slow step, so `asr_dump.py` runs the model once per setting and saves the
result; `experiments.py` then scores those saved transcripts against hand labels in seconds and
logs each run.

```bash
uv run python eval/asr_dump.py --clips-dir ../../data/clips --out-dir eval/aligned/base_prompt
uv run python eval/asr_dump.py --clips-dir ../../data/clips --out-dir eval/aligned/base_noprompt --no-prompt
uv run python eval/experiments.py run --name prompt   --aligned-dir eval/aligned/base_prompt   --labels-dir eval/labels
uv run python eval/experiments.py run --name noprompt --aligned-dir eval/aligned/base_noprompt --labels-dir eval/labels
uv run python eval/experiments.py list
```

Labels are in `eval/labels/` (one `CLIP.labels.json` per recording: the transcript as spoken and
the rough time of each filler). Each run is saved in `eval/experiments/{run_id}/` with its
settings, library versions, git commit and DVC data version (`data@d75ab114`). Results and next
steps are written up in `eval/EXPERIMENTS.md`. So far: the disfluency prompt takes filler recall
from 0% to 62% on our labelled clips (5 clips, 4 speakers), so it stays on in the service.

**Tracking in Weights & Biases.** One-time setup: `uv add --dev wandb`, then `uv run wandb login`
(or put `WANDB_API_KEY` in a git-ignored `.env`). Then:

```bash
uv run python eval/experiments.py sync --all                       # upload saved runs (e.g. the MS2 baseline)
uv run python eval/experiments.py run --name smallen --aligned-dir eval/aligned/smallen_prompt \
    --labels-dir eval/labels --wandb                               # run and log in one step
```

Runs go to the W&B project `grc-audio` (override with `--wandb-project` or `WANDB_PROJECT`), grouped
by experiment name, with every setting, the DVC data version, git commit, seconds per clip and
`asr_dump.py`'s peak memory (useful for sizing the Cloud Run container).

**Do the thresholds hold for other people? (MS3)** Label clips from several speakers, then sweep:

```bash
# 1. Label a clip in Audacity (pauses as ranges "p", fillers as points "um"/"uh"/...), export labels, convert:
uv run python eval/audacity_to_labels.py --audacity ~/Desktop/yide_01.txt --clip yide_01_learn_fast_laptopmic \
    --speaker yide --transcript-file ~/Desktop/yide_01_transcript.txt --terms "random forest, A/B test"
# 2. Transcribe only the labelled clips (once per setting; cached)
uv run python eval/asr_dump.py --clips-dir ../../data/clips --out-dir eval/aligned/base_prompt --only-labelled eval/labels
# 3. Try every threshold combination; check the choice with leave-one-speaker-out; optionally as a W&B Sweep
uv run python eval/sweep.py --aligned-dir eval/aligned/base_prompt --labels-dir eval/labels --wandb
```

The sweep chooses settings for each speaker **using only the other speakers' labels**, then tests
them on that speaker. If those choices agree and score close to each person's own best, the
thresholds generalise. Results: `eval/sweeps/<time>/` and the W&B project.

**Technical terms (the "Kenya's neighbor" problem).** Give Whisper a job-description-style
vocabulary and measure technical-term recall (label field `terms`) with and without it:

```bash
uv run python eval/asr_dump.py --clips-dir ../../data/clips --out-dir eval/aligned/base_terms \
    --only-labelled eval/labels --context-terms eval/context_terms_ds.txt
uv run python eval/experiments.py run --name terms --aligned-dir eval/aligned/base_terms --labels-dir eval/labels --wandb
```

The vocabulary simulates what the app would know **before** the answer (the job description), so it
is never copied from the labels. Terms go before the filler examples in the prompt, because Whisper
keeps the end of a prompt that is too long.

**Cost per answer** from the measured runs (Cloud Run request-based pricing; check current rates):

```bash
uv run python eval/cost_estimate.py eval/aligned/base_prompt eval/aligned/smallen_prompt --answer-seconds 90
```

## 8. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `VIRTUAL_ENV=... does not match the project environment` | Another venv is active | `deactivate` (harmless either way) |
| `No such file or directory: 'templates/01_audio_features...'` | Schema not found | Run inside the repo, or set `SCHEMA_DIR` |
| `StageError: s0_prep: FileNotFoundError` | Wrong clip path, or `dvc pull` not run | Run `dvc pull`; relative paths start from where you run the command |
| Long `torchcodec is not installed correctly` warning | pyannote looks for its own audio decoder | Harmless: audio is decoded with ffmpeg instead |
| VS Code import errors for `app...` | Wrong interpreter | "Python: Select Interpreter" → `src/audio/.venv` |
| `test_experiment_settings_match_the_service` fails | `eval/asr_dump.py` and `s1_transcribe.py` use a different prompt or model | Make them match, so experiments test what the service runs |

## 9. Known limitations

- Filler detection reads the transcript, so it misses fillers Whisper leaves out (recall 0.62 across 4 speakers
  with the prompt on our clips).
- A word's `score` is the alignment model's match score, not Whisper's confidence that the word
  is right.
- A pause next to a word that couldn't be aligned (often a number) is hidden, because that word's
  timing is estimated across the gap.
- Loudness (dB) depends on the microphone: compare within a recording, not between users.
- The model runs on CPU, which is slow for long recordings.

## 10. Deploying audio (Cloud Run)

The audio service runs on Cloud Run as a **private** service. The image contains the Whisper and
alignment models (downloaded at build time, so a cold start downloads nothing) and a copy of
`templates/01_audio_features.schema.json`.

### Request and response

```
POST /analyze   {"session_id": "abc123", "media_uri": "gs://ac215-grc-sessions/sessions/abc123/raw.webm"}
```

- `media_uri` is a `gs://` object (cloud) or a local path (Docker Compose, local runs).
  The old field name `media_path` is still accepted.
- Returns the audio-feature JSON (`templates/01_audio_features.schema.json`).
- `422` = bad input (missing field, file or object not found, no audio stream, audio longer than
  `MAX_MEDIA_S`, section 6); `500` = a stage failed. The error body names the stage:
  `{"detail": {"error": "...", "stage": "s1_transcribe"}}`; a too-long recording is
  `{"detail": {"error": "video_too_long", "limit_s": 600, "stage": "s0_prep"}}`.

### One-time setup

1. `gcloud auth login`, then `gcloud config set project ac215-peter`.
2. An Artifact Registry repo `grc` in `us-central1`.
3. A service account for audio, `audio-service@ac215-peter.iam.gserviceaccount.com`, with **Storage Object Viewer** on `gs://ac215-grc-sessions`.
4. api-service's service account needs the **Cloud Run Invoker** role on the audio service.

### Deploy and redeploy

From the repo root:

```bash
PROJECT=ac215-peter REGION=us-central1 REPO=grc SA=audio-service@ac215-peter.iam.gserviceaccount.com \
INVOKER_SA=api-service@ac215-peter.iam.gserviceaccount.com bash src/audio/deploy.sh
```

The script copies the schema into the build folder, builds the image with Cloud Build (tagged with
the git commit), and runs `gcloud run deploy`. **Redeploy = run the same command again** after
merging a change. To roll back, list revisions with `gcloud run revisions list --service
audio --region us-central1` and route traffic to an earlier one with `gcloud run services
update-traffic audio --to-revisions=<REVISION>=100 --region us-central1`.

### Settings and why

| Setting | Value | Why |
|---|---|---|
| Memory / CPU | `4Gi` / `2` | Starting point for the `base` model; adjust from the measured numbers (model size comparison in `eval/EXPERIMENTS.md`). |
| Concurrency | `1` | One answer at a time: each request runs the models on the CPU. |
| Timeout | `900` s | Long enough for a long answer on CPU; recordings over `MAX_MEDIA_S` (10 min) are refused in s0. |
| Min instances | `0` | Scales to zero, so it costs nothing when idle. Cold starts are fast because the models are baked in. |
| Access | private | `--no-allow-unauthenticated`; only api-service's service account may call it. |

### Test the deployed service

```bash
URL=$(gcloud run services describe audio --region us-central1 --format='value(status.url)')
TOKEN=$(gcloud auth print-identity-token)
curl -H "Authorization: Bearer $TOKEN" $URL/health
curl -X POST $URL/analyze -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"session_id":"cloud1","media_uri":"gs://ac215-grc-sessions/sessions/cloud1/raw.webm"}'
```

### Limitations of the deployment

- Every request is processed in a temporary folder (the downloaded video for `gs://`,
  `audio_16k.wav`, the parquet and the JSON) that is deleted after the request, also when a stage
  fails, for local paths (Docker Compose) too: the wav is a copy of the user's voice, and Cloud
  Run's filesystem is held in memory. The result is only in the HTTP reply.
- Requests are synchronous: the caller waits for the whole answer to be processed.

## 11. Monitoring

Every pipeline stage writes **one JSON line to stdout**, and Cloud Logging turns each into a
structured log entry.

```json
{"severity": "INFO", "session_id": "abc123", "service": "audio", "stage": "s1_transcribe",
 "duration_ms": 4237, "status": "ok", "error": null}
```

| Field | Meaning |
|---|---|
| `severity` | `INFO` for a finished stage, `ERROR` for a failed one |
| `session_id` | The id from the request, so one answer can be followed across stages (and services) |
| `service` | Always `audio` |
| `stage` | `s0_prep`, `s1_transcribe`, `s2_timing`, `s4_fillers`, `s3_prosody`, `s5_confidence`, `s6_assemble`, `s6_write` |
| `duration_ms` | Time spent in that stage |
| `status` | `ok` or `error` |
| `error` | `null`, or `ExceptionType: message` |

Other lines (library messages and the `INFO app.pipeline: ...` lines) are plain text. They appear
in Cloud Logging as text entries and cannot be filtered by field. If prosody fails, the request
still succeeds (the JSON carries a `PROSODY_UNAVAILABLE` warning); the failure is logged as a
`s3_prosody` line with `status: error`.

### Open the logs

Console: **Logging → Logs Explorer**, paste a query below. Command line:
`gcloud logging read '<QUERY>' --limit 20 --project ac215-peter`.

| To find | Query |
|---|---|
| All audio logs | `resource.type="cloud_run_revision" resource.labels.service_name="audio"` |
| One session | add `jsonPayload.session_id="<SESSION_ID>"` |
| One session across every service | `jsonPayload.session_id="<SESSION_ID>"` (works for services that use the same log format) |
| Errors | add `severity>=ERROR` |
| Failed stage | add `jsonPayload.status="error" jsonPayload.stage="s1_transcribe"` |
| Slow stages | add `jsonPayload.duration_ms>5000` |

### What to expect

On Cloud Run (2 vCPU, 4 GiB), a 48 s answer took about 25 s end to end: s0_prep about 2 s (including the download from Cloud Storage), s1_transcribe about 23 s, s3_prosody about 0.2 s, and every other stage under 50 ms. On a laptop CPU, a 26 s answer took about 4 to 5 s.

## 12. Changes since MS2 (audio)

- **Cloud input.** `POST /analyze` takes `media_uri`: a `gs://` object (downloaded in `s0_prep`) or
  a local path. `media_path` still works.
- **Models baked into the image.** The Whisper and alignment models are downloaded at build time,
  so a cold start downloads nothing.
- **Cloud Run ready.** The container listens on `$PORT`, works on `gs://` uploads in a temporary
  folder deleted after each request, and is deployed with `src/audio/deploy.sh`.
- **Structured logs.** One JSON line per stage (`session_id`, `service`, `stage`, `duration_ms`,
  `status`, `error`); `s6_assemble` is split into `s6_assemble` and `s6_write`.
- **Docker built with uv.** The image installs from `pyproject.toml` / `uv.lock` (CPU-only torch).
- **Errors.** A missing `gs://` object is a `422`, like a missing local file.
- **Tests.** New: `tests/test_media_uri.py` and `tests/test_cloud_input_and_logs.py` (request
  fields, `gs://` download with a fake client, log format).