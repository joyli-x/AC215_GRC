# Training (Vertex AI custom jobs, tracked in W&B)

MS5 automation is documented in [the delivery runbook](../../docs/MS5.md): `prepare_inputs.py`
creates consent-checked content-addressed inputs; `gaze_pipeline.py --wait --run-info <file>`
waits for training/evaluation; `release.py` writes/verifies this run's approved or rejected release.
The GitHub workflow promotes only approved immutable artifacts and validates actual serving.
The historical real-model results below remain unchanged; synthetic approval tests do not mean a
new real-data model passed the existing gate.

One trainer for every training run in the project, driven by a YAML config. The first run
is the **gaze classifier**: it learns from labelled recordings when a person is looking at
the camera, and is compared with the current fixed rule in
`src/visual/scripts/feature_config.py` (on camera when |gaze yaw error| ≤ 12° and
|gaze pitch error| ≤ 15°).

| File | Purpose |
|---|---|
| `GAZE_RUNBOOK.md` | Step-by-step instructions for everything here: adding people, training, Vertex, the pipeline, shadow mode, troubleshooting |
| `train.py` | Loads data (local or `gs://`), splits by person, trains, scores the model and the baseline rule (overall, confusion matrix, per person, per target, leave-one-person-out, sustained look-away events, operating-point sweep), saves `model.joblib`, `metrics.json`, `errors.csv`, `run_info.json`, logs to W&B |
| `make_gaze_labels.py` | Turns one clip's transcript into a person's labels JSON, from the spoken cues ("top left", "notes", ...) |
| `labels/` | One labels JSON per person (where they looked, and when) |
| `make_gaze_table.py` | Joins visual's per-frame output (`evaluate.parquet`) with the recording script's time ranges into a labelled table |
| `configs/gaze.yaml` | The gaze classifier on head and eye angles: features, label, model, baseline rule, W&B project |
| `configs/gaze_blendshapes_balanced.yaml` | + eye openness and MediaPipe eye blendshapes, every person weighted equally (best overall) |
| `configs/gaze_blendshapes_balanced_targets.yaml` | The same, with every person, class and scripted target weighted equally |
| `configs/gaze_calibrated*.yaml` | The same models on angles relative to each person's calibration (table built with `--calibrate`) |
| `configs/promotion.yaml` | The promotion gate's rules, fixed in advance |
| `configs/demo.yaml` | Synthetic data, to test the whole path before real data exists |
| `configs/gaze_labels.example.csv` | The labels format |
| `Dockerfile`, `pyproject.toml`, `uv.lock` | The training image (pinned with uv) |
| `submit.sh` | Build for amd64, push to Artifact Registry, submit to Vertex AI (refuses uncommitted changes) |
| `gaze_pipeline.py`, `gaze_tasks.py`, `run_pipeline.sh` | The Vertex AI Pipeline: build table → train three configs in parallel → promotion gate |
| `gate.py` | The promotion gate: checks each run against `configs/promotion.yaml`, registers a model only if it passes |
| `compare_runs.py` | Side-by-side tables for several runs: per person, per target, look-away events, operating point |
| `reading_over_time.py` | Whether eye movement over time separates reading from eye contact |
| `ingest_sessions.py` | Consented app sessions → training data (`docs/gaze_training_data.md`) |
| `.dockerignore` | Keeps `.env`, `.venv`, outputs and data out of the image |
| `tests/` | `uv run pytest`: evaluation outputs, labels, table build, the gate, ingest |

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

The full workflow, with every command, is in **`GAZE_RUNBOOK.md`** (sections 1–4). In short:

1. **Record** each person with the gaze script: camera first, then each marked target (top left,
   top right, bottom left, bottom right, notes, screen), saying the target aloud before each look
   and holding it about 5 s, then the camera again. Directions are the person's own left and right.
2. **Transcribe** each clip with WhisperX, and **write labels** from the spoken cues with
   `make_gaze_labels.py` (one JSON per person in `labels/`). Spot-check looks against the video:
   timestamps can drift after long pauses, and those looks are fixed by hand.
3. **Run visual** on each clip (its output folder contains `evaluate.parquet`), then **build the
   table** with `make_gaze_table.py` (`--calibrate` for the calibrated configs).
4. **Train and compare** locally (`train.py`, `compare_runs.py`, `gate.py`), on Vertex AI
   (`submit.sh`), or all at once with the pipeline (`./run_pipeline.sh v1`). Upload each table to
   a new version folder and commit `labels/` and `data.dvc` first, so every run pins its data.

Test frames come from **people the model never saw** (frames from one clip are near-duplicates,
so a random frame split would overstate accuracy). `metrics.json` reports the model and the
baseline rule on exactly the same frames:

- `model`, `baseline`: accuracy, precision, recall, F1 (and ROC AUC for the model) on the held-out people
- `confusion`: true/false positives and negatives for each, with "positive" = on camera
- `per_person`, `per_target`: the same comparison for each held-out person and each scripted
  target (e.g. how often reading a script on screen is mistaken for eye contact)
- `cv` (with `cv: leave_one_group_out`): every person held out in turn, mean and spread across
  folds. With seven people a single split is noisy, so this is the number to report.
- `cv.events`: the predictions judged as users would see them, sustained look-aways (2 s+, never
  brief glances): how many real look-aways were flagged, and false flags per minute of real eye contact
- `cv.operating_point`: the decision threshold and minimum event length with the best recall within
  a false-flag limit, plus an honest estimate of that choice on someone new (chosen without them)

**Per-person calibration (`configs/gaze_calibrated.yaml`).** Much of the error comes from each
person's own offset (camera position, seating, how MediaPipe reads their face), so "looking at
the camera" rarely measures as exactly 0°. `make_gaze_table.py --calibrate` uses each clip's first
camera look as that person's zero and adds `rel_<angle>` features; those calibration frames are then
dropped, and the clip's last camera look tests whether calibration holds. Build the table once with
`--calibrate` and train both configs on it, so the four results (raw rule, raw model, calibrated
rule, calibrated model) are scored on the same frames. On simulated people with offsets it helped a
lot, but **on the real data it didn't help on average**: on identical frames the calibrated model
scored 0.66 balanced accuracy against 0.72 uncalibrated, helping some people and hurting others. A
5-second camera look gives too noisy a baseline; a longer calibration step at session start is the
fix to test.

`errors.csv` lists the model's most confident mistakes with person, clip, time and target, so each
one can be found in the video. The metrics are logged to W&B as tables; `errors.csv` stays in the run
folder only (not W&B, not the registry), since its rows are single frames of real people and the
withdrawal steps in `docs/gaze_training_data.md` delete it there.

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

## Results (Vertex AI pipeline run `2b7da9b-20261113-231710`, 2026-11-13)

Seven people, 23 clips, 12,490 labelled frames; the rule is the fixed 12°/15° threshold. Every
number below is from **leave-one-person-out cross-validation**: each person is held out in turn and
the model never sees the person it's tested on. Full numbers: `metrics.json` in each run folder under
`gs://ac215-grc-ml/training/gaze/pipeline_runs/2b7da9b-20261113-231710/runs/`, and W&B
`benzyl/grc-training` (`docs/evidence/ms3/training/wnb/run_comparisons.png`).

| Model | CV F1 (model / rule) | CV balanced accuracy (model / rule) | Beats rule for | Look-aways caught | False flags per min | Gate |
|---|---|---|---|---|---|---|
| Gaze angles only (`gaze.yaml`) | 0.46 / 0.45 | 0.67 / 0.62 | 4 of 7 people | 71% (rule 36%) | 2.86 (rule 0.0) | rejected: share_of_people_beating_rule, held_out_false_flags_per_min, held_out_recall_gain_over_rule |
| + eye features, people weighted equally (`gaze_blendshapes_balanced.yaml`) | **0.58** / 0.45 | **0.73** / 0.62 | **6 of 7** people | 69% (rule 36%) | 2.15 (rule 0.0) | rejected: held_out_false_flags_per_min, people_with_a_held_out_setting |
| + eye features, people and targets weighted equally (`gaze_blendshapes_balanced_targets.yaml`) | 0.50 / 0.45 | 0.66 / 0.62 | 5 of 7 people | 53% (rule 36%) | 1.07 (rule 0.0) | rejected: held_out_false_flags_per_min, people_with_a_held_out_setting |

Balanced accuracy averages how often on-camera and off-camera frames are each recognized. It's a
fairer headline than F1, because only about 15% of frames are on camera. "Look-aways caught" and
"false flags" count sustained (2 s+) look-aways, the way feedback would report them.

**What the models get right:** the rule treats reading as eye contact. The best model recognizes
looking down at notes 98% of the time (rule 17%) and reading a script on screen 65% (rule 2%),
using eye openness and MediaPipe's look-down scores, which the rule never uses.

**Promotion gate** (`configs/promotion.yaml`, decision in `gate/decision.json`, screenshot
`docs/evidence/ms3/training/vertex_ai_gaze_promotion_gate_decision.png`): **no model promoted.**
The models catch far more look-aways than the rule, but also raise false "you looked away" flags
on real eye contact, the costlier mistake for a coaching tool. The gate allows 0.2 per minute.
Choosing a decision setting without the person being tested:

- for the angles-only model, a setting within the limit exists, but only by flagging as little as
  the rule does (0.36 per minute held out, still over the limit, and 6 points more look-aways caught);
- for the two eye-feature models, a setting within the limit exists only when Yide is left out,
  because his clips (mostly reading) contain just 15 seconds of eye contact, where a single false
  flag counts as 4 per minute.

That points to the real limitation: there are only about **3 minutes** of labelled eye contact
across all seven people, so one false flag anywhere already exceeds the limit. Showing a rate
below 0.2 per minute would take about 15 minutes. The next data to collect is the cheapest kind:
people answering a question while looking at the camera. **The rule stays in production** until a
model passes, which is the gate working as designed.

**Shadow mode: on.** The visual service on Cloud Run runs `gaze-blendshapes-balanced-20261113-213722`
next to the rule (a demo model, not promoted by the gate). `/health` reports it as `shadow_model`;
each request logs frame agreement and model-only look-aways as stage `shadow` and saves
`visual_shadow.json` next to the video; users only ever see the rule (`GAZE_RUNBOOK.md` section 5;
`docs/evidence/ms3/logging_visual_shadow_mode.png`). On a clip of Kefan reading his answer from a
script, the rule called 93% of it eye contact and flagged nothing; the model called 9% eye contact
and flagged 5 sustained look-aways.

**Single split, for reference.** The pipeline's saved model per config is trained on five people
and tested on two held-out people (Elaine, Elizabeth). Those numbers are noisier than the
cross-validation above but give precision, recall and ROC AUC:

| Model (config) | F1 | Precision | Recall | Balanced acc. | ROC AUC |
|---|---|---|---|---|---|
| Rule 12°/15° (baseline) | 0.39 | 0.25 | 0.95 | 0.60 | — |
| `gaze.yaml` | 0.48 | 0.36 | 0.75 | 0.70 | 0.73 |
| `gaze_blendshapes_balanced.yaml` | **0.55** | 0.41 | 0.86 | **0.77** | 0.83 |
| `gaze_blendshapes_balanced_targets.yaml` | 0.53 | 0.38 | 0.88 | 0.76 | 0.86 |

More detail (per-target results, the reading-over-time analysis, limitations and next steps):
`docs/ms3_gaze_and_visual.md`.
