# Milestone 3: gaze classifier and visual service

The visual service tells candidates whether they kept eye contact. In Milestone 2 that came from a
fixed rule: a frame counts as eye contact when the gaze is within 12° (sideways) and 15° (up or
down) of the camera. This milestone trained a classifier to replace that rule, evaluated it the way
users would experience it, built the machinery to retrain it and decide automatically whether it
may replace the rule, and deployed the visual service on Cloud Run with the classifier running
next to the rule in **shadow mode**.

**The short version:** the rule treats reading (notes on the desk, a script on screen) as eye
contact. The classifier catches most of that, but still raises too many false "you looked away"
alarms on real eye contact to be shown to users, and there isn't yet enough eye-contact data to
prove otherwise. So the promotion gate keeps the rule live, and the classifier runs in shadow mode
in production, logging where it disagrees.

- [What was built](#what-was-built)
- [Results](#results)
- [How to run each part](#how-to-run-each-part)
- [Where everything is](#where-everything-is)
- [Evidence](#evidence)
- [Limitations and next steps](#limitations-and-next-steps)

## What was built

| Part | What it does | Status |
|---|---|---|
| Labeled data | Seven people recorded a scripted gaze sequence (camera, screen corners, notes on the desk, reading on screen); labels come from the spoken cues, checked against the video | 7 people, 23 clips, 12,490 labeled frames |
| Training (`train.py`) | Config-driven logistic regression / random forest / MLP on MediaPipe features, evaluated with each person held out in turn | used for every result below; tracked in W&B |
| Event evaluation | Judges predictions as users would see them: sustained look-aways (2 s+), never brief glances, with false flags per minute of real eye contact | in every run |
| Operating-point sweep | Tries decision thresholds and minimum event lengths, picks the best one within a false-flag limit, and estimates honestly how that choice does on a new person | in every run |
| Training on Vertex AI (`submit.sh`) | One training run as a Vertex AI custom job | working |
| Pipeline (`gaze_pipeline.py`) | Vertex AI Pipeline: build table → train three configs in parallel → promotion gate | ran on Vertex: 5/5 steps, 8.5 min |
| Promotion gate (`gate.py`) | Fixed rules a model must pass before it may replace the rule; promotes nothing otherwise | rejected all three models (see below) |
| Visual on Cloud Run | The video analysis service, deployed privately with `deploy.sh` | live |
| Shadow mode | The classifier scores every frame next to the rule; users only see the rule; the comparison is logged and saved | live |
| Monitoring | One structured log line per stage per request, queryable in Cloud Logging | live |
| Consented training data | With consent, a guided one-minute calibration task becomes labeled training data automatically | built end to end (app, api-service, visual, training) |

## Results

All numbers: seven people, each held out in turn (the model never sees the person it's tested on).
Balanced accuracy averages how often on-camera and off-camera frames are each recognized.

| | Rule | Gaze angles only | + eye features, people weighted equally |
|---|---|---|---|
| Balanced accuracy | 0.62 | 0.67 | **0.73** (better than the rule for 6 of 7 people) |
| Desk notes recognized as looking away | 17% | 33% | **98%** |
| Screen reading recognized as looking away | 2% | 48% | **65%** |
| Camera frames recognized as eye contact | 98% | 68% | 74% |
| Real look-aways flagged (2 s+) | 36% | 71% | 69% |
| False "you looked away" per minute of eye contact | 0 | 2.9 | 2.2 |

What this means:

1. **The rule is nearly blind to reading.** It treats reading notes or a script as eye contact,
   because for many people reading sits within a few degrees of the camera.
2. **Eye-state features fix most of that.** Eye openness and MediaPipe's look-down scores, which
   the rule never uses, catch notes reliably across every configuration tried.
3. **False alarms are the problem.** The classifier is more willing to say "looked away," and
   that includes some real eye contact. For a coaching tool, wrongly telling someone they looked
   away is the costlier mistake.
4. **We can't measure the false-alarm rate well yet.** There are only about 3 minutes of labeled
   eye contact across all seven people, so one false alarm already counts as 0.3 per minute. To
   show a rate below one per five minutes, we'd need about 15 minutes.

**The gate's decision** (`configs/promotion.yaml`, rules fixed before seeing results): at least
5 people; better than the rule for at least two-thirds of them; at most 0.2 false flags per
minute at an operating point chosen without the test person, and that choice must work for every
person; at least 10 points more look-aways caught than the rule. All three models failed, mainly
on false flags (0.36 to 11.8 per minute). The same decision came out locally and on Vertex AI,
with identical numbers. **Nothing was promoted; the rule stays live.**

**Results of shadow mode on a real clip:** on a recording of Kefan reading her answer from a script, the rule
called 93% of it eye contact and flagged nothing; the classifier called 9% eye contact and
flagged 5 sustained look-aways. (Kefan's other clips were in the classifier's training data,
though not this particular one.)

Other findings worth knowing:

- Per-person calibration from a 5-second camera look didn't help on average: one short look
  gives too noisy a baseline. A longer calibration step is the fix to test.
- Reading moves the eyes 1.2–2.6x more than eye contact for most people, but people differ more
  from each other than reading differs from eye contact, so movement over time is only usable
  relative to each person's own baseline (`reading_over_time.py`).
- Which weighting scheme wins changed as people were added; with this few people, differences
  of about 0.05 are within noise. Report per-person results, not just means.

## How to run each part

Everything assumes the repo root in `ROOT` and the training folder:

```zsh
cd ~/Desktop/grc && ROOT=$(git rev-parse --show-toplevel) && cd "$ROOT/src/training"
```

Full step-by-step instructions, including troubleshooting, are in
**`src/training/GAZE_RUNBOOK.md`**. The short versions:

### Add a new person's recordings (runbook section 1)

Record with the gaze script, transcribe, write labels from the spoken cues, spot-check against
the video, run visual on each clip, rebuild the training table:

```zsh
uv run python make_gaze_labels.py /tmp/gaze_transcripts/NAME_clip_1.json --video NAME_clip_1.mp4 --person NAME --out labels/NAME_gaze_labels.json
(cd ../visual && uv run pipeline.py "$ROOT/data/clips/NAME_clip_1.mp4")
```

### Train and compare locally (runbook section 2)

```zsh
uv run python train.py --config configs/gaze_blendshapes_balanced.yaml --data gaze_frames_raw.csv --wandb on --output-dir outputs/raw_bs_bal
uv run python compare_runs.py outputs/raw outputs/raw_bs_bal outputs/raw_bs_balt
uv run python gate.py --runs outputs/raw outputs/raw_bs_bal outputs/raw_bs_balt --out outputs/gate
```

`compare_runs.py` prints per-person results, per-target results, look-away events, and the
operating point; `gate.py` prints every check for every model.

### Train on Vertex AI (runbook section 3)

```zsh
export PROJECT=ac215-peter BUCKET=ac215-grc-ml REPO=grc SA=training@ac215-peter.iam.gserviceaccount.com WANDB_ENTITY=benzyl
gcloud storage ls gs://$BUCKET/training/gaze/
VER=v2
./submit.sh configs/gaze_blendshapes_balanced.yaml gs://$BUCKET/training/gaze/$VER/gaze_frames_raw.csv
```

Set `VER` to the table version you want (the listing shows which exist; never overwrite one).

### Run the pipeline and promotion gate (runbook section 4)

```zsh
./run_pipeline.sh v1
gcloud storage cat gs://ac215-grc-ml/training/gaze/pipeline_runs/<run folder>/gate/decision.json
```

(Replace `<run folder>` with the folder name, without the angle brackets.) The run appears in the
console under Vertex AI → Pipelines.

### Deploy visual and use its API (visual's README)

```zsh
cd "$ROOT/src/visual"
SHADOW_MODEL=gs://ac215-grc-ml/training/gaze/shadow_demo/raw_bs_bal INVOKERS="user:you@harvard.edu" ./deploy.sh
URL=https://visual-938429744133.us-central1.run.app
TOKEN=$(gcloud auth print-identity-token)
curl -H "Authorization: Bearer $TOKEN" $URL/health
curl -X POST $URL/analyze -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"session_id":"demo1","media_uri":"gs://ac215-grc-sessions/sessions/demo1/raw.mov"}'
```

The service is private: only api-service and people granted `roles/run.invoker` can call it. To
get access, ask the team to add you (`INVOKERS` in `deploy.sh`). The API (`/health`,
`/analyze` and its fields), the deployment settings, and monitoring are documented in
`src/visual/README.md`.

### See shadow mode and the logs (runbook section 5)

- `/health` shows which shadow model is loaded.
- Each analyzed video in the bucket gets `visual_shadow.json` next to it:
  `gcloud storage cat gs://ac215-grc-sessions/sessions/demo1/visual_shadow.json`
- Logs Explorer (project `ac215-peter`), query: `resource.labels.service_name="visual"`, then
  add `jsonPayload.stage="shadow"` or `jsonPayload.session_id="demo1"`.
- Cloud Run → `visual` → Metrics shows requests, latency, and memory.

### Run the tests

```zsh
cd "$ROOT/src/training" && uv run pytest -q
cd "$ROOT/src/visual" && uv run pytest -q
```

Training tests cover the table build, labels, metrics, events, the sweep, the gate, and ingest.
Visual tests cover the API, shadow mode, and keeping features, with a stand-in for the video
pipeline (no MediaPipe or video needed).

## Where everything is

| Path | What |
|---|---|
| `src/training/GAZE_RUNBOOK.md` | Step-by-step instructions for everything below, with troubleshooting |
| `src/training/train.py` | Training and all evaluation (cross-validation, events, sweep) |
| `src/training/configs/` | One config per experiment; `promotion.yaml` holds the gate's rules |
| `src/training/make_gaze_labels.py`, `make_gaze_table.py` | Labels from spoken cues; joins features with labels |
| `src/training/labels/` | One labels file per person |
| `src/training/compare_runs.py`, `reading_over_time.py` | Comparing runs; the eye-movement analysis |
| `src/training/submit.sh` | One training run on Vertex AI |
| `src/training/gaze_pipeline.py`, `gaze_tasks.py`, `gate.py`, `run_pipeline.sh` | The pipeline, its steps, and the promotion gate |
| `src/training/ingest_sessions.py` | Consented app sessions → training data |
| `src/visual/api.py`, `shadow.py`, `deploy.sh` | The HTTP service, shadow mode, deployment |
| `src/visual/README.md` | Deployment settings, API reference, monitoring |
| `docs/gaze_training_data.md` | Consented training data: the contract, and instructions for frontend and api-service |
| `docs/evidence/ms3/` | Screenshots (below) |

Cloud resources (project `ac215-peter`, region `us-central1`):

| Resource | Where |
|---|---|
| Visual service | Cloud Run `visual`, `https://visual-938429744133.us-central1.run.app` (private) |
| Training data and outputs | `gs://ac215-grc-ml/training/gaze/` (`inputs/`, `pipeline_runs/`, `registry/`) |
| Uploaded sessions and shadow results | `gs://ac215-grc-sessions/sessions/<session_id>/` |
| Images | Artifact Registry `grc` (`grc-training`, `visual`) |
| Experiment tracking | W&B team `benzyl` (forge.coreweave.com) |

## Evidence

In `docs/evidence/ms3/`:

| Screenshot | Shows |
|---|---|
| `training/wnb/run_comparisons.png`, `training/wnb/result_blendshapesbalanced_run.png`, `wnb/` (folder) | experiment tracking: the three models compared, and one run's config, commit, data version and tables | `training/vertex_ai_gaze_pipeline_run_graph.png` | the pipeline on Vertex AI, 5/5 steps |
| `training/vertex_ai_gaze_promotion_gate_decision.png` | the gate's checks for all three models |
| `cloud_run_curl_visual.png` | the deployed service answering `/health` (shadow model loaded) and `/analyze` |
| Cloud Run Revisions and Metrics tabs: `cloud_run_revisions_visual.png`, `cloud_run_metrics_visual.png` | the deployed, healthy revision; requests and latency |
| `logging_visual_shadow_mode.png` | Cloud Logging: every stage of one request, and the shadow comparison |

## Limitations and next steps

- **Data:** seven people, mostly teammates, with very different setups (screen corners 6–58°
  from the camera). Results move noticeably with each person added.
- **Eye-contact minutes:** about 3 minutes in total, too few to measure false alarms against the
  gate's limit. Next: everyone records 2–3 minutes of answering a question while looking at the
  camera, which needs no cue labeling.
- **Labels:** from spoken cues, whose timestamps can drift after long pauses; every clip was
  spot-checked against the video and fixed by hand where needed.
- **Brief glances:** the recordings only contain scripted looks of 3 seconds or more, so the
  design choice to never flag brief glances is enforced by the event definition, not tested
  against natural behavior.
- **Fairness:** with seven people we can't test how eye measurements hold up across glasses,
  lighting (one clip was flagged as backlit and underexposed throughout), eye shapes, or
  neurodivergent gaze patterns.
- **Calibration task timing (gaze training data):** the app's calibration task appears to record the
  *planned* step times (exactly 0–10 s, 10.8–25.8 s, ...) rather than measuring when each prompt
  actually appeared relative to the start of the recording. A late recorder start or a slow prompt
  would shift every label by that amount. Trimming 0.75 s from each look and the ingest's quality
  checks absorb small offsets. TODO (frontend): measure `start_s`/`end_s` with `performance.now()`
  after the recorder's `onstart`, as in `docs/gaze_training_data.md`, section 3.
- **Next steps:** a 10-second calibration step at session start; a gate that says "not enough
  evidence" instead of "failed" when eye-contact minutes are too few; and graduated trust, where a
  model that can't yet *tell* users anything may first *ask* them ("were you reading notes
  here?"), with their answers becoming new labels.

