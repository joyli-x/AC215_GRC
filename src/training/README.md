# Training (Vertex AI custom jobs, tracked in W&B)

One trainer for every training run in the project, driven by a YAML config. The first run
is the **gaze classifier**: it learns from labelled recordings when a person is looking at
the camera, and is compared with the current fixed rule in
`src/visual/scripts/feature_config.py` (on camera when |gaze yaw error| ≤ 12° and
|gaze pitch error| ≤ 15°).

| File | Purpose |
|---|---|
| `train.py` | Loads data (local or `gs://`), splits by person, trains, scores the model and the baseline rule (overall, confusion matrix, per person, per target, leave-one-person-out), saves `model.joblib`, `metrics.json`, `errors.csv`, `run_info.json`, logs to W&B |
| `make_gaze_labels.py` | Turns one clip's transcript into a person's labels JSON, from the spoken cues ("top left", "notes", ...) |
| `labels/` | One labels JSON per person (where they looked, and when) |
| `make_gaze_table.py` | Joins visual's per-frame output (`evaluate.parquet`) with the recording script's time ranges into a labelled table |
| `configs/gaze.yaml` | The gaze classifier: features, label, model, baseline rule, W&B project |
| `configs/gaze_calibrated.yaml` | The same, on angles relative to each person's calibration (table built with `--calibrate`) |
| `configs/demo.yaml` | Synthetic data, to test the whole path before real data exists |
| `configs/gaze_labels.example.csv` | The labels format |
| `Dockerfile`, `pyproject.toml`, `uv.lock` | The training image (pinned with uv) |
| `submit.sh` | Build for amd64, push to Artifact Registry, submit to Vertex AI (refuses uncommitted changes) |
| `.dockerignore` | Keeps `.env`, `.venv`, outputs and data out of the image |
| `tests/` | `uv run pytest`; `test_train_metrics.py` covers the evaluation outputs |

## 1. Run locally

```bash
cd src/training
uv sync
uv run pytest
uv run python train.py --config configs/demo.yaml --wandb off
```

## 2. One-time cloud setup

Replace `PROJECT`, `BUCKET` and the region if yours differ.

```bash
gcloud services enable aiplatform.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com
gcloud artifacts repositories create grc --repository-format=docker --location=us-central1
gcloud auth configure-docker us-central1-docker.pkg.dev

# a service account the job runs as, with only what it needs
gcloud iam service-accounts create training
gcloud storage buckets add-iam-policy-binding gs://BUCKET \
  --member=serviceAccount:training@PROJECT.iam.gserviceaccount.com --role=roles/storage.objectAdmin

# the W&B key lives in Secret Manager, never in the repo or the job config
printf %s "$WANDB_API_KEY" | gcloud secrets create wandb-api-key --data-file=-
gcloud secrets add-iam-policy-binding wandb-api-key \
  --member=serviceAccount:training@PROJECT.iam.gserviceaccount.com --role=roles/secretmanager.secretAccessor

# allow yourself to start jobs that run as that account
gcloud iam service-accounts add-iam-policy-binding training@PROJECT.iam.gserviceaccount.com \
  --member=user:YOUR_EMAIL --role=roles/iam.serviceAccountUser
```

## 3. Run on Vertex AI

```bash
export PROJECT=... BUCKET=... REPO=grc SA=training@PROJECT.iam.gserviceaccount.com
export WANDB_ENTITY=...   # the W&B team, so runs land in the team project
DRY_RUN=1 ./submit.sh configs/demo.yaml     # check the generated job config first
./submit.sh configs/demo.yaml               # proves the path end to end
```

Commit first: `submit.sh` refuses to build from uncommitted changes, because the image is built
from your working tree and the run records the commit (`ALLOW_DIRTY=1` overrides this and
tags the commit `-dirty`).

The job writes `model.joblib`, `metrics.json`, `errors.csv` and `run_info.json` to
`gs://BUCKET/training/<config>/runs/<commit>-<time>/model/`, and the run appears in the
W&B project `grc-training`. Follow it with
`gcloud ai custom-jobs stream-logs JOB_ID --project=$PROJECT --region=us-central1`.

## 4. The gaze classifier

1. **Record** clips with the gaze script: look at the camera first, then at each marked target
   (top left, top right, bottom left, bottom right, notes), saying the target aloud just before
   each look and holding it for about 5 s. Directions are the person's own left and right. The
   first camera look doubles as that person's calibration, so it must come first.
2. **Get word timings** for each clip, from the audio service (`01_audio_features.json`) or the
   WhisperX command line in the audio environment:

   ```bash
   (cd ../audio && uv run whisperx PATH/elaine_1.webm --model small.en --language en \
      --compute_type int8 --output_format json --output_dir /tmp/gaze_transcripts)
   ```

3. **Write the labels**: one JSON file per person in `labels/` (e.g. `labels/yide_gaze_labels.json`),
   with each clip's file name, the looks (start, end, target, on_camera), and a note on how the
   times were found and what counts as on camera. Write it by hand, as for Yide's clips, or from
   the spoken cues (adds the clip, or replaces it if it's already there):

   ```bash
   uv run python make_gaze_labels.py /tmp/gaze_transcripts/zhuoying_clip_1.json \
     --video zhuoying_clip_1.mp4 --person zhuoying --out labels/zhuoying_gaze_labels.json
   ```

   Spot-check a few looks against the video. If a cue was misheard, the script warns; fix that
   look by hand. A clip's id everywhere else (`--frames`) is its file name without extension.
4. **Run visual** on each clip; its output folder contains `evaluate.parquet`.
5. **Build the table once, calibrated, and upload it to a new version folder** (never overwrite
   an earlier version: past runs record the path they trained on):

   ```bash
   uv run python make_gaze_table.py \
     --frames elaine_1=PATH/elaine_1/evaluate.parquet --frames kefan_1=PATH/kefan_1/evaluate.parquet \
     --labels labels/yide_gaze_labels.json --labels labels/zhuoying_gaze_labels.json \
     --out gaze_frames.csv --calibrate
   gcloud storage cp gaze_frames.csv gs://$BUCKET/training/gaze/v2/gaze_frames.csv
   ```

   Commit `labels/` and `data.dvc` with it, so the run's commit pins the videos and labels.
6. **Train both configs on that same table**, so raw and calibrated results are scored on the
   same frames:

   ```bash
   ./submit.sh configs/gaze.yaml            gs://$BUCKET/training/gaze/v2/gaze_frames.csv
   ./submit.sh configs/gaze_calibrated.yaml gs://$BUCKET/training/gaze/v2/gaze_frames.csv
   ```

Test frames come from **people the model never saw** (frames from one clip are near-duplicates,
so a random frame split would overstate accuracy). `metrics.json` reports the model and the
baseline rule on exactly the same frames:

- `model`, `baseline`: accuracy, precision, recall, F1 (and ROC AUC for the model) on the held-out people
- `confusion`: true/false positives and negatives for each, with "positive" = on camera
- `per_person`, `per_target`: the same comparison for each held-out person and each scripted
  target (e.g. whether `screen_center` counts as on camera for the model but not the rule)
- `cv` (with `cv: leave_one_group_out`): every person held out in turn, mean and spread across
  folds. With five people a single split is noisy, so this is the number to report.

**Per-person calibration (`configs/gaze_calibrated.yaml`).** Much of the error comes from each
person's own offset (camera position, seating, how MediaPipe reads their face), so "looking at
the camera" rarely measures as exactly 0°. `make_gaze_table.py --calibrate` uses each clip's first
camera look as that person's zero and adds `rel_<angle>` features; those calibration frames are then
dropped, and the clip's last camera look tests whether calibration holds. Build the table once with
`--calibrate` and train both configs on it, so the four results (raw rule, raw model, calibrated
rule, calibrated model) are scored on the same frames. On simulated people with offsets, the
calibrated rule reached cross-validated F1 0.99 against 0.84 for the raw rule; real data will be
less clean. Using this in the product needs a short "look at the camera" step before the interview.

`errors.csv` lists the model's most confident mistakes with person, clip, time and target, so each
one can be found in the video. All of this is logged to W&B as tables.

**Why `abs_features`:** "on camera" means the gaze error is close to zero *in either direction*.
A linear model on signed angles can't express that band, so on the demo data logistic regression
lost to the rule (F1 0.83 vs 0.98) until `abs_<col>` features were added (then 0.99 vs 0.96 across
folds). `model.type` can also be `random_forest` or `mlp`.

## Reproducing a run

Every run records its config, the data file's SHA-256, row counts, the split, the git commit
and library versions in `run_info.json` and in the W&B run. To repeat it: check out that
commit, use the same data file and config, and run `submit.sh` again. Dependencies are pinned
in `uv.lock`; the seed is in the config.

**Multi-GPU:** not applicable. The models are small scikit-learn classifiers on a few thousand
rows and train in seconds on one CPU machine (`n1-standard-4`).
