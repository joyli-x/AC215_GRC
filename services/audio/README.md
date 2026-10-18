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

Expected: **88 passed, 1 skipped** in a few seconds. Test inputs live in `tests/testdata/`
and are committed, so the suite runs on a fresh clone without `dvc pull`.

The skipped test runs the real WhisperX model on the team's recordings and only runs when
asked (see section 4 for `$CLIPS`):

```bash
RUN_WHISPERX=1 AUDIO_CLIPS_DIR="$CLIPS" uv run pytest tests/test_whisperx_slow.py -s
```

It prints each clip's transcript, word count, WPM and filler count. The first run downloads
the Whisper and alignment models.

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

**Get the recordings.** They're versioned with DVC (the repo-root `data/` folder, tracked by
`data.dvc`), not git. From the repo root run `dvc pull`, then set `CLIPS` once per terminal
to the folder inside `data/` holding the `.webm` files:

```bash
export CLIPS="$(cd ../../data/<clips folder> && pwd)"
```

**On one clip, from Python:**

```bash
SESSIONS_DIR=./data/sessions uv run python -c "
import json, os; from app.pipeline import run_pipeline
print(json.dumps(run_pipeline('long-pause-test', os.environ['CLIPS'] + '/long_pause.webm'), indent=2))"
```

Output goes to `services/audio/data/sessions/long-pause-test/` (ignored by git; deliberately
**not** the repo-root `data/` folder, which DVC tracks):

| File | Contents |
|---|---|
| `01_audio_features.json` | The result (the contract other services read) |
| `01_audio_frames.parquet` | Pitch and loudness every 10 ms |
| `audio_16k.wav` | The converted audio WhisperX heard |

**As an API (how the job queue calls it):**

```bash
SESSIONS_DIR=./data/sessions uv run uvicorn app.api:app --port 8001
```

In a second terminal:

```bash
curl localhost:8001/health
curl -X POST localhost:8001/analyze -H "Content-Type: application/json" \
     -d "{\"session_id\": \"api-test\", \"media_path\": \"$CLIPS/long_pause.webm\"}"
```

| Response | Meaning |
|---|---|
| `200` | The JSON result (also written to `services/audio/data/sessions/api-test/`) |
| `422` | Bad input: file missing or no audio track (`detail.stage` is `s0_prep`), or a session id with characters other than letters, numbers, `-` and `_` |
| `500` | A stage failed; `detail.stage` says which |

## 5. Run in Docker

*Requires the Dockerfile to end with a `CMD` that starts uvicorn on port 8000.*

```bash
# build (from services/audio)
docker build -t audio-service .

# run: mount the schema, a sessions folder and the recordings
docker run --rm -p 8001:8000 \
  -v "$(pwd)/../../templates:/app/templates:ro" \
  -v "$(pwd)/data/sessions:/sessions" \
  -v "$CLIPS:/clips:ro" \
  -e SCHEMA_DIR=/app/templates -e SESSIONS_DIR=/sessions \
  audio-service
```

Then call it the same way, but with the clip's path **inside the container**:

```bash
curl -X POST localhost:8001/analyze -H "Content-Type: application/json" \
     -d '{"session_id": "docker-test", "media_path": "/clips/long_pause.webm"}'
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

Recordings and their hand labels are versioned with **DVC**: git stores a small `.dvc`
receipt (with an md5 fingerprint of the data), and the files themselves live in the DVC
remote. Every experiment records each committed `.dvc` file's md5 and the git commit that
last changed it, so `git checkout <commit> && dvc pull` recovers the exact data a result
came from.

```bash
# 0. get the data (repo root), and set CLIPS / LABELS for this terminal
dvc pull
export CLIPS="$(cd ../../data/<clips folder> && pwd)" LABELS="$(cd ../../data/<labels folder> && pwd)"

# 1. transcribe every clip once per setting (needs WhisperX; Colab or this venv)
#    (uses the service's model and prompt by default; add --model small.en to compare sizes)
uv run python eval/asr_dump.py --clips-dir "$CLIPS" --out-dir eval/aligned/base_prompt
uv run python eval/asr_dump.py --clips-dir "$CLIPS" --out-dir eval/aligned/base_noprompt --no-prompt

# 2. grade against hand labels and log the run (seconds, no GPU)
uv run python eval/experiments.py run --name prompt   --aligned-dir eval/aligned/base_prompt   --labels-dir "$LABELS"
uv run python eval/experiments.py run --name noprompt --aligned-dir eval/aligned/base_noprompt --labels-dir "$LABELS"
uv run python eval/experiments.py list
```

Label files are named `CLIP.labels.json`. Only `"clip"` is required; any of `"transcript"`,
`"fillers"`, `"pauses"` left out is reported as not measured. Each run is saved in
`eval/experiments/{run_id}/` (with `data.json` holding the DVC versions) and summarised in
`eval/EXPERIMENTS.md`. After adding or changing recordings or labels, run `dvc add` on the
data folder and commit the updated `.dvc` file before running experiments.

## 8. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `VIRTUAL_ENV=... does not match the project environment` | Another venv is active | `deactivate`; harmless either way |
| `No such file or directory: 'templates/01_audio_features...'` | Schema not found | Run from inside the repo, or set `SCHEMA_DIR` |
| `StageError: s0_prep: FileNotFoundError` | Clip path is wrong, or `dvc pull` not run | Run `dvc pull`; check `echo $CLIPS`; relative paths start from where you run the command |
| Experiment says "no committed .dvc files found" | Data not tracked by DVC yet, or the `.dvc` file isn't committed | `dvc add <data folder>`, then commit the `.dvc` file |
| `StageError: s0_prep: ... '/sessions'` (permission or read-only error) | `SESSIONS_DIR` not set locally, so it tried the container default | Prefix the command with `SESSIONS_DIR=./data/sessions` |
| VS Code shows import errors for `app...` | Wrong interpreter | Cmd/Ctrl+Shift+P, "Python: Select Interpreter", pick `services/audio/.venv` |
| `test_experiment_settings_match_the_service` fails | `eval/asr_dump.py` and `s1_transcribe.py` use a different prompt or model | Make them identical, so experiments test what the service runs |

## 9. Known limitations

- Filler detection matches words in the transcript, so it misses "um"s that Whisper leaves out.
- Each word's `score` is the alignment model's match score, not Whisper's confidence that the word is correct.
- A pause next to a word that couldn't be aligned (often a number) is hidden, because that word's time is estimated across the gap.
- Loudness (dB) depends on the microphone, so compare within one recording, not between users.
- The model runs on CPU, which is slow for long recordings.
