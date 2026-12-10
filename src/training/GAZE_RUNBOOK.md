# Gaze classifier runbook

How to add a new person's recordings to the gaze classifier, retrain the models, and run them on
Vertex AI. Every command is copy-pasteable into zsh (macOS) or bash. Code blocks contain no `#`
comments, because zsh doesn't accept them when pasted (or run `setopt interactivecomments` once).

- [Before you start](#before-you-start)
- [1. Add a new person's data](#1-add-a-new-persons-data)
- [2. Retrain and compare locally](#2-retrain-and-compare-locally)
- [3. Train on Vertex AI](#3-train-on-vertex-ai)
- [4. The automated pipeline and promotion gate](#4-the-automated-pipeline-and-promotion-gate)
- [5. Shadow mode in the visual service](#5-shadow-mode-in-the-visual-service)
- [6. Training data from app users (with consent)](#6-training-data-from-app-users-with-consent)
- [Reference](#reference)
- [Troubleshooting](#troubleshooting)

## Before you start

Run this in every new terminal window. Variables don't carry over between windows.

```zsh
cd ~/Desktop/grc
ROOT=$(git rev-parse --show-toplevel)
export PROJECT=ac215-peter BUCKET=ac215-grc-ml REPO=grc SA=training@ac215-peter.iam.gserviceaccount.com WANDB_ENTITY=benzyl
```

One-time setup per laptop:

```zsh
gcloud auth login
gcloud config set project ac215-peter
gcloud auth application-default login
gcloud auth application-default set-quota-project ac215-peter
gcloud auth configure-docker us-central1-docker.pkg.dev
cd "$ROOT/src/training" && uv sync && uv run wandb login
```

Where things live:

| What | Where |
|---|---|
| Videos | `data/clips/` (tracked with DVC: `data.dvc`) |
| Labels, one file per person | `src/training/labels/<person>_gaze_labels.json` |
| Transcripts (temporary) | `/tmp/gaze_transcripts/` (macOS may clear `/tmp` on restart) |
| Visual's per-frame features | `src/visual/out/<video name>/evaluate.parquet` |
| Training tables | `src/training/gaze_frames_raw.csv`, `gaze_frames.csv` (calibrated) |
| Local training outputs | `src/training/outputs/<run>/` |
| Cloud training data and outputs | `gs://ac215-grc-ml/training/gaze/` |

## 1. Add a new person's data

### 1.1 Record

Each person records 1–3 clips following the recording instructions: say the target's name,
then look at it for 5 seconds. Order: **camera**, top left, top right, bottom left, bottom right,
notes (paper on the desk), screen (read a document silently), **camera**, then "done". Camera
must come first *and* last. Left and right are the person's own.

Name the files `<person>_gaze_<n>.mp4` (or `.webm`). The person's name becomes their label in
every result, so pick it once and keep it.

### 1.2 Add the videos to DVC

If you have the files yourself:

```zsh
cp ~/Downloads/kefan_gaze_*.mp4 "$ROOT/data/clips/"
cd "$ROOT"
dvc add data
dvc push
git add data.dvc
git commit -m "Add kefan's gaze clips"
```

If someone else added them, get them with `git pull` and `dvc pull`. If they're on another
branch, take only the pointer file: `git checkout origin/<branch> -- data.dvc`, then `dvc pull`.

### 1.3 Choose the person and their clips

```zsh
NAME=kefan
CLIPS=("$ROOT"/data/clips/kefan_gaze_*.mp4)
print -l $CLIPS
```

### 1.4 Transcribe

```zsh
cd "$ROOT/src/audio"
uv run whisperx "${CLIPS[@]}" --model small.en --language en --compute_type int8 --output_format json --output_dir /tmp/gaze_transcripts
```

Use `uv run whisperx`, not plain `whisperx`, so the pinned version runs. Warnings about
`libtorchcodec` or FFmpeg libraries are harmless if the JSON files appear in `/tmp/gaze_transcripts/`.

### 1.5 Write the labels

```zsh
cd "$ROOT/src/training"
for f in "${CLIPS[@]}"; do s=$(basename "$f"); uv run python make_gaze_labels.py "/tmp/gaze_transcripts/${s%.*}.json" --video "$s" --person "$NAME" --out "labels/${NAME}_gaze_labels.json"; done
```

Each clip should report about eight looks, with `camera` twice. Read every warning.

### 1.6 Spot-check against the video (don't skip)

WhisperX timestamps can drift after long pauses (we found one clip off by 17 seconds). For each
clip, open `labels/<person>_gaze_labels.json`, pick two or three looks, especially the last
ones, jump to those times in the video, and confirm the person is looking at that target.

Fix wrong looks by editing the JSON. **Re-running `make_gaze_labels.py` replaces a clip's
labels**, so do hand fixes last, and redo them if you ever regenerate.

If the clip starts with an interview answer read from the screen, label it as `screen_script`
(off camera), from 1 s to 1 s before the first cue. This is safe to rerun:

```zsh
uv run python - "$NAME" <<'EOF'
import json, sys
from pathlib import Path
MARK = "answering while reading from the screen (added by runbook step 1.6)"
path = Path(f"labels/{sys.argv[1]}_gaze_labels.json")
doc = json.loads(path.read_text())
for clip in doc["clips"]:
    segs = [s for s in clip["segments"] if s.get("note") != MARK]
    first = min(s["start"] for s in segs)
    if first < 10:
        print(clip["file"], "already labelled from the start; left unchanged")
        clip["segments"] = segs
        continue
    answer = {"start": 1.0, "end": round(first - 1.0, 2), "target": "screen_script", "on_camera": False, "note": MARK}
    clip["segments"] = [answer] + sorted(segs, key=lambda s: s["start"])
    print(clip["file"], "screen_script", answer["start"], "->", answer["end"])
path.write_text(json.dumps(doc, indent=1) + "\n")
EOF
```

Only do this if you watched the answer and the person was reading the whole time.

### 1.7 Run visual on the clips

```zsh
cd "$ROOT/src/visual"
for f in "${CLIPS[@]}"; do uv run pipeline.py "$f"; done
```

The MediaPipe `I0000` / `W0000` lines are normal startup messages.

### 1.8 Rebuild both tables with everyone

This picks up every person's labels and every visual output automatically:

```zsh
cd "$ROOT/src/training"
V="$ROOT/src/visual/out"
FRAMES=(); for d in "$V"/*(/); do FRAMES+=(--frames "$(basename "$d")=$d/evaluate.parquet"); done
LABELS=(); for f in labels/*_gaze_labels.json; do LABELS+=(--labels "$f"); done
uv run python make_gaze_table.py "${FRAMES[@]}" "${LABELS[@]}" --out gaze_frames_raw.csv --trim 0.75
uv run python make_gaze_table.py "${FRAMES[@]}" "${LABELS[@]}" --out gaze_frames.csv --calibrate --trim 0.75
```

(`"$V"/*(/)` is zsh for "every folder". In bash, use `"$V"/*/` and strip the trailing slash.)

### 1.9 Sanity-check the new person

```zsh
uv run python -c "import pandas as pd; t=pd.read_csv('gaze_frames_raw.csv'); print(t.groupby(['person','target'])[['gaze_yaw_err','gaze_pitch_err','eye_open']].median().round(2).to_string()); print(t.groupby('person')['on_camera_label'].agg(['size','sum']))"
```

For the new person, check:

- `top_left` / `bottom_left` have **positive** yaw, the right targets **negative** (person's own
  left appears on the image's right). Reversed means a mirrored video or viewer's-side naming.
- `camera` is near zero (within about 10°).
- There are no `screen_center` rows (that's an old label; regenerate with the current script).
- They have a reasonable number of on-camera frames (the `sum` column).

### 1.10 Commit

```zsh
git add labels/
git commit -m "Gaze labels for kefan"
```

## 2. Retrain and compare locally

### 2.1 Train

Commit first, so each run records a clean commit. `--wandb on` logs to W&B
(`uv run wandb login` once per laptop).

```zsh
cd "$ROOT/src/training"
uv run python train.py --config configs/gaze.yaml --data gaze_frames_raw.csv --wandb on --output-dir outputs/raw
uv run python train.py --config configs/gaze_blendshapes_balanced.yaml --data gaze_frames_raw.csv --wandb on --output-dir outputs/raw_bs_bal
uv run python train.py --config configs/gaze_blendshapes_balanced_targets.yaml --data gaze_frames_raw.csv --wandb on --output-dir outputs/raw_bs_balt
```

The configs:

| Config | Table | What it adds |
|---|---|---|
| `gaze.yaml` | raw | Gaze angles only (and their absolute values). The baseline model. |
| `gaze_blendshapes.yaml` | raw | + eye openness and MediaPipe eye blendshapes |
| `gaze_blendshapes_balanced.yaml` | raw | + every person weighted equally |
| `gaze_blendshapes_balanced_targets.yaml` | raw | + every person, class and target weighted equally. **Current best.** |
| `gaze_calibrated*.yaml` | calibrated | The same on angles relative to each clip's first camera look (didn't help on average) |
| `demo.yaml` | synthetic | Tests the whole path without real data |

Calibrated configs need `gaze_frames.csv`; all others use `gaze_frames_raw.csv`.

### 2.2 Compare

```zsh
uv run python compare_runs.py outputs/raw outputs/raw_bs_bal outputs/raw_bs_balt
```

It prints two tables from the leave-one-person-out cross-validation:

- **Per person:** balanced accuracy, `model/rule`, for every held-out person. Balanced accuracy is
  the average of on-camera and off-camera recall, so long reading stretches don't dominate it.
- **Per target:** accuracy per scripted target, averaged over the people who have it.

- **Look-away events:** what users would actually see. Feedback only ever reports *sustained*
  looking away (2 s or more by default), never brief glances, since looking away while thinking
  is normal. Frames are smoothed by majority vote over half a second, then each labelled look is
  checked: `recall` is the share of real look-aways that were flagged, `precision` the share of
  flags that were real, and `false_flags_per_min` how often someone actually looking at the
  camera would be told they looked away. That last one is the most important number: it's the
  mistake that makes a coach feel like surveillance.

Read the per-person table first: "better than the rule for most people" is the claim that
matters. With six people, differences of about 0.05 in the mean are within noise. Then check the
events: a model can lose a little frame accuracy and still produce fewer false flags, if its
mistakes are scattered single frames.

To change the event settings, add to a config (defaults shown):

```yaml
events: {min_s: 2.0, smooth_s: 0.5, max_frame_gap_s: 1.0}
```

### 2.3 Reading analysis (optional)

Whether eye movement over time separates reading from eye contact:

```zsh
uv run --with matplotlib python reading_over_time.py --data gaze_frames_raw.csv --out outputs/reading --jump 10 --plot
uv run python reading_over_time.py --data gaze_frames_raw.csv --out outputs/reading_rel --relative --jump 10
```

### 2.4 Tests (after changing code, not data)

```zsh
uv run pytest -q
```

## 3. Train on Vertex AI

### 3.1 Upload the table to a new version folder

Never overwrite an existing version: earlier runs record the path they trained on.

```zsh
gcloud storage ls gs://$BUCKET/training/gaze/
gcloud storage cp gaze_frames_raw.csv gs://$BUCKET/training/gaze/v5/gaze_frames_raw.csv
gcloud storage cp gaze_frames.csv gs://$BUCKET/training/gaze/v5/gaze_frames.csv
```

Use the next unused `vN` from the listing.

### 3.2 Commit, dry-run, submit

`submit.sh` refuses to run with uncommitted changes in `src/training`, because the image is built
from your working tree and the run records the commit. Also commit `data.dvc` at the repo root.

```zsh
cd "$ROOT/src/training"
git status
DRY_RUN=1 ./submit.sh configs/gaze.yaml gs://$BUCKET/training/gaze/v5/gaze_frames_raw.csv
```

If the dry run's job config looks right (image, data path, `serviceAccount`), submit:

```zsh
./submit.sh configs/gaze.yaml gs://$BUCKET/training/gaze/v5/gaze_frames_raw.csv
./submit.sh configs/gaze_blendshapes_balanced.yaml gs://$BUCKET/training/gaze/v5/gaze_frames_raw.csv
./submit.sh configs/gaze_blendshapes_balanced_targets.yaml gs://$BUCKET/training/gaze/v5/gaze_frames_raw.csv
```

Docker Desktop must be running. The first build takes 10–20 minutes (an Intel image built on a
Mac); later ones are faster.

### 3.3 Check

```zsh
gcloud ai custom-jobs list --region=us-central1 --filter="displayName~grc-gaze" --format="table(displayName,state,createTime)"
gcloud ai custom-jobs stream-logs <JOB_ID> --region=us-central1
```

- **Console:** Vertex AI → Training → Custom jobs (region `us-central1`).
- **Outputs:** `gs://ac215-grc-ml/training/<config>/runs/<commit>-<time>/model/`, containing
  `model.joblib`, `metrics.json`, `errors.csv`, `run_info.json`.
- **W&B:** the runs appear under the `benzyl` team at forge.coreweave.com.

Compare cloud runs the same way, giving the `gs://` folders:

```zsh
uv run python compare_runs.py gs://$BUCKET/training/gaze/runs/<run>/model gs://$BUCKET/training/gaze_blendshapes_balanced_targets/runs/<run>/model
```

## 4. The automated pipeline and promotion gate

`gaze_pipeline.py` runs the whole of section 1.8 to 2.2 on Vertex AI Pipelines, then decides
whether any model may replace the rule:

```
build table ─┬─ train gaze.yaml ──────────────────────────────┐
             ├─ train gaze_blendshapes_balanced.yaml ─────────┼─ promotion gate ─ CANDIDATE.json
             └─ train gaze_blendshapes_balanced_targets.yaml ─┘   (only if a model passes)
```

The gate's rules are in `configs/promotion.yaml`, fixed in advance: enough people, better than
the rule for at least two-thirds of them, at most 0.2 false "you looked away" flags per minute of
eye contact at the held-out operating point, and at least 10 points more look-aways caught than the
rule. Every check for every model is written to `decision.json`. If nothing passes, nothing is
registered and the rule stays: a normal outcome, not a failure.

### 4.1 Upload the inputs

The pipeline reads visual's outputs and the labels from the bucket. Use a new version folder:

```zsh
cd "$ROOT/src/training"
VER=v1
for d in "$ROOT"/src/visual/out/*(/); do gcloud storage cp "$d/evaluate.parquet" "gs://$BUCKET/training/gaze/inputs/$VER/frames/$(basename "$d")/evaluate.parquet"; done
gcloud storage cp labels/*_gaze_labels.json "gs://$BUCKET/training/gaze/inputs/$VER/labels/"
```

### 4.2 Run it

```zsh
git status
DRY_RUN=1 ./run_pipeline.sh $VER
./run_pipeline.sh $VER
```

The dry run only compiles `gaze_pipeline.json`. The real run checks for uncommitted changes,
builds and pushes the training image (as `submit.sh` does), and submits. It prints the run folder
and a console link: Vertex AI → Pipelines shows the graph, each step's logs, and its status.

One-time permissions (ask whoever owns IAM): you need `roles/iam.serviceAccountUser` on
`pipeline@ac215-peter.iam.gserviceaccount.com`; that account needs `roles/storage.objectAdmin` on
`gs://ac215-grc-ml`, and `roles/secretmanager.secretAccessor` on `wandb-api-key` for W&B logging
(without it the runs still complete, with a logged warning, but don't appear in W&B).

### 4.3 Read the result

```zsh
gcloud storage cat gs://$BUCKET/training/gaze/pipeline_runs/<run>/gate/decision.json
gcloud storage cat gs://$BUCKET/training/gaze/registry/CANDIDATE.json
uv run python compare_runs.py gs://$BUCKET/training/gaze/pipeline_runs/<run>/runs/gaze gs://$BUCKET/training/gaze/pipeline_runs/<run>/runs/gaze_blendshapes_balanced_targets
```

To run the gate locally on your own runs: `uv run python gate.py --runs outputs/raw outputs/raw_bs_balt --out outputs/gate`.

## 5. Shadow mode in the visual service

The visual service always returns the rule's answer. With `GAZE_SHADOW_MODEL` set, it also scores
every frame with the promoted model, logs how the two compare (stage `shadow`: frame agreement,
look-away events each would have flagged, events only the model flagged, input feature summaries
for drift), and saves `visual_shadow.json` next to the uploaded video. Users never see the model's
answer. A broken or missing model only disables shadow mode; `/health` reports why.

### 5.1 Turn it on

The visual service account must be able to read the registry (once):

```zsh
gcloud storage buckets add-iam-policy-binding gs://ac215-grc-ml --member=serviceAccount:visual@ac215-peter.iam.gserviceaccount.com --role=roles/storage.objectViewer
gcloud run services update visual --region us-central1 --update-env-vars GAZE_SHADOW_MODEL=gs://ac215-grc-ml/training/gaze/registry/CANDIDATE.json
```

The model loads when a container starts, so after the gate promotes a new model, start a new
revision with the same `update` command. To shadow a specific run that wasn't promoted (for a demo),
point it at that run's folder instead, and say so wherever you show the results.

### 5.2 Check it

```zsh
URL=$(gcloud run services describe visual --region us-central1 --format='value(status.url)')
curl -H "Authorization: Bearer $(gcloud auth print-identity-token)" $URL/health
gcloud logging read 'resource.labels.service_name="visual" AND jsonPayload.stage="shadow"' --limit 20 --format json
```

`/health` shows the loaded model version, or the error that stopped it loading. In Logs Explorer,
`jsonPayload.stage="shadow"` lists every comparison; `jsonPayload.model_only_events` (look-aways
only the model flagged) and `jsonPayload.frame_agreement` are the numbers to chart on the
monitoring dashboard as log-based metrics.

## 6. Training data from app users (with consent)

With consent, the app runs a one-minute guided calibration task, and its measurements (never the
video) become labeled training data automatically. The contract between frontend, api-service,
visual and training, with instructions for each, is in `docs/gaze_training_data.md`.

To turn consented sessions into a new pipeline input version, keeping the team's own data:

```zsh
rm -rf inputs_team_v1 && mkdir inputs_team_v1 &&
  gcloud storage rsync -r gs://$BUCKET/training/gaze/inputs/v1 inputs_team_v1 &&
  gcloud storage cp gs://$BUCKET/training/gaze/automation/approved_sessions.json . &&
  uv run python ingest_sessions.py --sessions gs://ac215-grc-sessions/sessions --base inputs_team_v1 --out inputs_v2 \
    --approved approved_sessions.json &&
  gcloud storage cp -r inputs_v2/* gs://$BUCKET/training/gaze/inputs/v2/ &&
  ./run_pipeline.sh v2
```

`rsync` into a fresh folder puts `frames/` and `labels/` at its top (`cp -r` into an existing folder
nests them one level down; ingest refuses such a `--base` rather than silently leave out the team's data).
The steps are chained with `&&`: if ingest stops partway, nothing is uploaded or trained, and `inputs_v2`
is left as it was (ingest builds `inputs_v2.partial` and swaps it in only once everything worked).

`inputs_v2/ingest_report.json` lists every session: accepted, or skipped and why (no consent,
withdrawn, task not finished, features not kept, face not visible, mirrored video, not reviewed, ...).
Anyone can send a consented calibration with labels of their choosing: train only on sessions you can vouch
for (`--approved`, `--write-approval`; "Review before training" in `docs/gaze_training_data.md`).
App clips copied from `--base` are checked again: if the user has since withdrawn (or the session's
`consent.json` is gone), they are left out of `--out` and listed as `removed`. `--base` is added to what
`--out` already holds, never copied over it: running the same command again keeps the newer label files
(a user's later sessions), adding only the clips and frames `--out` doesn't have. Older input versions
already in the bucket, their uploaded `ingest_report.json` rows (`ingest_sessions.scrub_report`), and earlier
pipeline runs' frame tables and `errors.csv` files (and older copies in their `work/` folders, the registry and W&B), still need the manual steps in `docs/gaze_training_data.md` ("Withdrawal and deletion").

The `inputs_*` folders stay out of the training image (`.dockerignore`: inputs, `.partial` builds, `report.json`,
every CSV and parquet), so `./run_pipeline.sh` right after an ingest in this folder pushes no user data.

## Reference

### Labels

One JSON file per person in `labels/`:

```json
{"person": "elaine", "clips": [{"file": "elaine_clip_1.mp4", "segments": [
  {"start": 1.71, "end": 7.97, "target": "camera", "on_camera": true}]}]}
```

A clip's id everywhere else (`--frames`, the tables) is its file name without the extension.

| Spoken cue | Target | On camera |
|---|---|---|
| camera | `camera` | yes |
| top left / top right / bottom left / bottom right | `top_left`, ... | no |
| notes, desk, (misheard: node, desk node) | `desk_note` | no |
| screen (reading a document on screen) | `screen_script` | no |

Only looking into the lens counts as on camera. To change the rule, edit `ON_CAMERA` and `CUES`
in `make_gaze_labels.py`, then regenerate *everyone's* labels so they agree.

### Rules of thumb

- Commit labels, `data.dvc` and code before any run you'll report.
- Upload tables to a new `vN` folder; never overwrite.
- Compare models only on the same table (raw vs calibrated tables contain different frames).
- Report per-person results, not just the mean; with this few people, one person can move the mean a lot.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `zsh: command not found: #` | zsh doesn't accept pasted comments. `setopt interactivecomments`, or paste without them. |
| `for>` or `quote>` prompt | An unfinished loop or quote. Press Ctrl-C and paste the command as one line. |
| Paths like `/data/clips/...` not found | `$ROOT` is empty in a new window. Rerun [Before you start](#before-you-start). |
| `permission denied: ./submit.sh` | Lost its executable bit: `chmod +x submit.sh`, then commit. |
| `Uncommitted changes ... Commit first` | Commit, or `ALLOW_DIRTY=1` for a dry run only. |
| `"wandb": null` in a local run's output | Use `--wandb on` (after `uv run wandb login`). |
| Vertex job fails at start | Usually permissions: the training account needs the bucket and `roles/secretmanager.secretAccessor` on `wandb-api-key`. Check `stream-logs`. |
| `screen_center` targets appear | Labels from an old `make_gaze_labels.py`. Replace the script, delete that person's JSON, regenerate. |
| A look's times are clearly wrong | Timestamp drift. Fix by hand from the video (section 1.6). |
| `labels mention clips with no --frames file` | Visual hasn't been run on that clip, or the folder name doesn't match the label's file name. |
| `no camera look ... clip dropped` (calibrated table) | The clip's camera looks are too short after trimming. Fine for raw configs. |
| `ImportError: attempted relative import` in visual | Run visual through `uv run pipeline.py <video>` from `src/visual`, not its scripts directly. |
| Merge conflict in a test file | Keep both sides' tests; run `uv run pytest -q` before committing the merge. |
