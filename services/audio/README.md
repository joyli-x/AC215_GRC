# Audio service (Part 1: Speech & Audio)

Turns one recorded interview answer (webm/mp4) into one validated JSON of speech
measurements: transcript with word timings, speaking rate, pauses, filler words,
pitch and loudness, and spans where the transcription may be unreliable.

```
upload ──► s0 prep ──► s1 transcribe ──► s2 timing ──► s4 fillers ──► s3 prosody ──► s5 confidence ──► s6 assemble
           ffmpeg      WhisperX +        pauses,       um / uh /      pitch +         unclear-word       validate +
           16 kHz wav  alignment         WPM           like ...       loudness        spans              write JSON
```

| Stage | File | Owner |
|---|---|---|
| s0 prep | `app/stages/s0_prep.py` | Person A |
| s1 transcribe | `app/stages/s1_transcribe.py` | Person A |
| s2 timing | `app/stages/s2_timing.py` | Person B |
| s3 prosody | `app/stages/s3_prosody.py` | Person B |
| s4 fillers | `app/stages/s4_fillers.py` | Person B |
| s5 confidence | `app/stages/s5_confidence.py` | Person A |
| s6 assemble | `app/stages/s6_assemble.py` | Person B |
| Orchestration + API | `app/pipeline.py`, `app/api.py` | Person A |
| Evaluation + experiments | `eval/` | Person B |

Output contract: `templates/01_audio_features.schema.json` (repo root). Units, timebase and
definitions: `templates/README.md`.

---

## 1. Prerequisites

- **uv** (Python package manager): `curl -LsSf https://astral.sh/uv/install.sh | sh`
- **ffmpeg** (audio conversion): `brew install ffmpeg` (macOS) or `sudo apt install ffmpeg` (Linux)
- **Python 3.10 to 3.12** (uv installs it automatically if missing)
- **Docker Desktop**, only for the container steps in section 5

## 2. Set up

All commands in sections 2 to 4 run from this folder:

```bash
cd services/audio
deactivate 2>/dev/null   # if another venv is active (e.g. the repo root's), switch it off
uv sync                  # creates services/audio/.venv from pyproject.toml + uv.lock
```

The first `uv sync` downloads torch and WhisperX (a few GB) and takes several minutes.

## 3. Run the tests

```bash
uv run pytest
```

Expected: **82 passed, 2 skipped** in a few seconds. The skipped tests run the real
WhisperX model and only run when asked:

```bash
RUN_WHISPERX=1 uv run pytest tests/test_whisperx_slow.py -s
```

This transcribes every webm in `fixtures/clips/` and prints each transcript, word count,
WPM and filler count. The first run downloads the Whisper and alignment models.

| Test file | What it checks |
|---|---|
| `test_timing.py` | Word cleanup, pauses, speaking rate |
| `test_fillers_prosody.py` | Filler detection rules, pitch and loudness on a known tone |
| `test_confidence.py` | Low-confidence spans (s5) |
| `test_contract.py` | Output matches the schema; invalid output is rejected |
| `test_edge_cases.py` | Messy input, empty answers, NaN, reruns, wrong schema folder |
| `test_pipeline_api.py` | A real webm through the API to a valid JSON (fake s1, so it's fast) |
| `test_experiments.py` | Experiment logging and data-version tracking |
| `test_whisperx_slow.py` | The real model on real clips (opt-in) |

## 4. Run the service locally

**On one clip, from Python:**

```bash
SESSIONS_DIR=../../data/sessions uv run python -c "
import json; from app.pipeline import run_pipeline
print(json.dumps(run_pipeline('long-pause-test', '../../fixtures/clips/long_pause.webm'), indent=2))"
```

Output goes to `data/sessions/long-pause-test/` at the repo root:

| File | Contents |
|---|---|
| `01_audio_features.json` | The result (the contract other services read) |
| `01_audio_frames.parquet` | Pitch and loudness every 10 ms |
| `audio_16k.wav` | The converted audio WhisperX heard |

**As an API (how the job queue calls it):**

```bash
SESSIONS_DIR=../../data/sessions uv run uvicorn app.api:app --port 8001
```

In a second terminal:

```bash
curl localhost:8001/health
curl -X POST localhost:8001/analyze -H "Content-Type: application/json" \
     -d '{"session_id": "api-test", "media_path": "../../fixtures/clips/long_pause.webm"}'
```

| Response | Meaning |
|---|---|
| `200` | The JSON result (also written to `data/sessions/api-test/`) |
| `422` | Bad input: file missing or no audio track (`detail.stage` is `s0_prep`), or a session id with characters other than letters, numbers, `-` and `_` |
| `500` | A stage failed; `detail.stage` says which |

## 5. Run in Docker

*Requires the Dockerfile to end with a `CMD` that starts uvicorn on port 8000.*

```bash
# build (from services/audio)
docker build -t audio-service .

# run: mount the schema, the shared sessions folder and the test clips
docker run --rm -p 8001:8000 \
  -v "$(pwd)/../../templates:/app/templates:ro" \
  -v "$(pwd)/../../data/sessions:/sessions" \
  -v "$(pwd)/../../fixtures:/fixtures:ro" \
  -e SCHEMA_DIR=/app/templates -e SESSIONS_DIR=/sessions \
  audio-service
```

Then call it the same way, but with the clip's path **inside the container**:

```bash
curl -X POST localhost:8001/analyze -H "Content-Type: application/json" \
     -d '{"session_id": "docker-test", "media_path": "/fixtures/clips/long_pause.webm"}'
```

## 6. Configuration

| Setting | Where | Default | Meaning |
|---|---|---|---|
| `SESSIONS_DIR` | environment variable | `/sessions` | Where session folders are written |
| `SCHEMA_DIR` | environment variable | nearest `templates/` or `schemas/` folder | Where the audio schema is |
| `WHISPER_MODEL` | environment variable | `base` | Whisper model size (`base.en`, `small.en`, ...) |
| `HF_TOKEN` | `.env` file (never committed) | none | Only if WhisperX's voice-activity model asks for it |
| `pause_min_s`, `long_pause_s`, `rate_mode`, `min_words_for_rate`, filler switches, `low_conf_score` | `app/config.py` | see file | Measurement rules; keep in sync with `templates/README.md` |

## 7. Experiments and data versioning

```bash
# 1. fingerprint the test data (repo root)
python scripts/make_manifest.py --version v1 --notes "what changed"
python scripts/make_manifest.py --check          # later: has the data changed?

# 2. transcribe every clip once per setting (needs WhisperX; Colab or this venv)
#    (uses the service's model and prompt by default; add --model small.en to compare sizes)
uv run python eval/asr_dump.py --clips-dir ../../fixtures/clips --out-dir eval/aligned/base_prompt
uv run python eval/asr_dump.py --clips-dir ../../fixtures/clips --out-dir eval/aligned/base_noprompt --no-prompt

# 3. grade against hand labels and log the run (seconds, no GPU)
uv run python eval/experiments.py run --name prompt   --aligned-dir eval/aligned/base_prompt
uv run python eval/experiments.py run --name noprompt --aligned-dir eval/aligned/base_noprompt
uv run python eval/experiments.py list
```

Hand labels live in `fixtures/labels/CLIP.labels.json`. Only `"clip"` is required; any of
`"transcript"`, `"fillers"`, `"pauses"` left out is reported as not measured. Each run is
saved in `eval/experiments/{run_id}/` and summarised in `eval/EXPERIMENTS.md`.

## 8. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `VIRTUAL_ENV=... does not match the project environment` | Another venv is active | `deactivate`; harmless either way |
| `No such file or directory: 'templates/01_audio_features...'` | Schema not found | Run from inside the repo, or set `SCHEMA_DIR` |
| `StageError: s0_prep: FileNotFoundError` | Clip path is wrong | Paths are relative to where you run the command |
| `StageError: s0_prep: ... '/sessions'` (permission or read-only error) | `SESSIONS_DIR` not set locally, so it tried the container default | Prefix the command with `SESSIONS_DIR=../../data/sessions` |
| VS Code shows import errors for `app...` | Wrong interpreter | Cmd/Ctrl+Shift+P, "Python: Select Interpreter", pick `services/audio/.venv` |
| `test_experiment_settings_match_the_service` fails | `eval/asr_dump.py` and `s1_transcribe.py` use a different prompt or model | Make them identical, so experiments test what the service runs |

## 9. Known limitations

- Filler detection matches words in the transcript, so it misses "um"s that Whisper leaves out.
- Each word's `score` is the alignment model's match score, not Whisper's confidence that the word is correct.
- A pause next to a word that couldn't be aligned (often a number) is hidden, because that word's time is estimated across the gap.
- Loudness (dB) depends on the microphone, so compare within one recording, not between users.
- The model runs on CPU, which is slow for long recordings.
