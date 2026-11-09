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

Expected: **89 passed, 1 skipped**, in a few seconds. Test inputs are in `tests/testdata/`, so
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
| `test_pipeline_api.py` | A real webm through the API to a valid JSON (transcription faked for speed) |
| `test_experiments.py` | Experiment logging and data-version tracking |
| `test_whisperx_slow.py` | The real model on real clips (opt-in) |

## 4. Run it locally

The recordings are tracked with DVC, not git. From the repo root run `dvc pull` once; the clips
land in `data/clips/`.

**One clip, from Python:**

```bash
SESSIONS_DIR=./data/sessions uv run python -c "
import json; from app.pipeline import run_pipeline
print(json.dumps(run_pipeline('long-pause-test', '../../data/clips/long_pause.webm'), indent=2))"
```

Results go to `src/audio/data/sessions/long-pause-test/` (git-ignored, and separate from the
DVC-tracked `data/` at the repo root):

| File | Contents |
|---|---|
| `01_audio_features.json` | The result other services read |
| `01_audio_frames.parquet` | Pitch and loudness every 10 ms |
| `audio_16k.wav` | The converted audio the model heard |

**As an API** (the same endpoint `api-service` calls):

```bash
SESSIONS_DIR=./data/sessions uv run uvicorn app.api:app --port 8002
```

Then, in a second terminal:

```bash
curl localhost:8002/health
curl -X POST localhost:8002/analyze -H "Content-Type: application/json" \
     -d '{"session_id": "api-test", "media_path": "../../data/clips/long_pause.webm"}'
```

| Response | Meaning |
|---|---|
| `200` | The JSON result (also written to `data/sessions/api-test/`) |
| `422` | Bad input: missing file or no audio track (`detail.stage` is `s0_prep`), or a session id with characters other than letters, numbers, `-` and `_` |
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
(`./sessions` on your machine) and the recordings at `/clips`. The image installs from
`uv.lock` (`uv sync --frozen`) and uses CPU-only torch. The first start downloads the Whisper
and alignment models, which are then kept in the `whisper_cache` volume. To run the whole app
instead, see the root README (`docker compose up -d --build`).

## 6. Configuration

| Setting | Where | Default | Meaning |
|---|---|---|---|
| `SESSIONS_DIR` | env var | `/sessions` | Where session folders are written |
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
from 0% to 73% on our labelled clips, so it stays on in the service.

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

## 8. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `VIRTUAL_ENV=... does not match the project environment` | Another venv is active | `deactivate` (harmless either way) |
| `No such file or directory: 'templates/01_audio_features...'` | Schema not found | Run inside the repo, or set `SCHEMA_DIR` |
| `StageError: s0_prep: FileNotFoundError` | Wrong clip path, or `dvc pull` not run | Run `dvc pull`; relative paths start from where you run the command |
| `StageError: s0_prep: ... '/sessions'` | `SESSIONS_DIR` not set locally | Prefix the command with `SESSIONS_DIR=./data/sessions` |
| Long `torchcodec is not installed correctly` warning | pyannote looks for its own audio decoder | Harmless: audio is decoded with ffmpeg instead |
| VS Code import errors for `app...` | Wrong interpreter | "Python: Select Interpreter" → `src/audio/.venv` |
| `test_experiment_settings_match_the_service` fails | `eval/asr_dump.py` and `s1_transcribe.py` use a different prompt or model | Make them match, so experiments test what the service runs |

## 9. Known limitations

- Filler detection reads the transcript, so it misses fillers Whisper leaves out (recall 0.73
  with the prompt on our clips).
- A word's `score` is the alignment model's match score, not Whisper's confidence that the word
  is right.
- A pause next to a word that couldn't be aligned (often a number) is hidden, because that word's
  timing is estimated across the gap.
- Loudness (dB) depends on the microphone: compare within a recording, not between users.
- The model runs on CPU, which is slow for long recordings.
