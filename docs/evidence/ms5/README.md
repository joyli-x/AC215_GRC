# Milestone 5 evidence

GKE deployment and the 1 → 3 → 1 scaling demo ran live on 2026-12-13: see [gke/release](gke/release/) (tested commit,
image digests, resources, live smoke) and [gke/scaling](gke/scaling/) (commands, pods, requests at each size).
Since 2026-12-14 merges to `main` deploy to the cluster automatically and retraining runs automatically; both are
recorded below.
Do not label generated manifests, compiled pipelines or mocked inference as a successful GKE/Vertex run.

Local coverage and uncovered-function inventories are recorded in [local-validation.md](local-validation.md) and
[coverage-gaps.md](coverage-gaps.md). All five service suites passed inside their Linux ARM64 images;
they do not replace the configured GitHub AMD64 CI run. Visual tests decode generated video with controlled
face detections; production MediaPipe and Whisper/Gemini quality are not measured by those tests.

## Automatic deployment on merge to `main`

`deploy.yml` starts by itself when CI passes on a push to `main`. Each run below built the images from the tested
commit, rolled them out to GKE by digest and passed the step "Deploy, wait and exercise the real public API".

| Merge commit | What merged | Started (UTC) | Run |
|---|---|---|---|
| `d104a46` | PR #46, GKE goes live | 2026-12-14 05:32 | [49220159451](https://github.com/joyli-x/AC215_GRC/actions/runs/49220159451) |
| `f7a3cf0` | Remove cached Division50 source pages | 2026-12-14 15:51 | [49327215625](https://github.com/joyli-x/AC215_GRC/actions/runs/49327215625) |
| `55dadd9` | PR #47, frontend review buttons | 2026-12-14 19:16 | [49370499598](https://github.com/joyli-x/AC215_GRC/actions/runs/49370499598) |
| `59be1cb` | Final README | 2026-12-15 04:57 | [49467144395](https://github.com/joyli-x/AC215_GRC/actions/runs/49467144395) |

## Automatic retraining and the promotion gate

`retrain.yml` starts after CI on `main`, on a nightly schedule, or by hand. It trains only when the consented data
or the training code changed.

- **A real automatic run:** [run 49220159685](https://github.com/joyli-x/AC215_GRC/actions/runs/49220159685) was started by the merge of `d104a46`. It built the
  training image and ran the Vertex AI pipeline `gaze-classifier-20261214053420`: build the table, train and
  evaluate three candidates, then the promotion gate. It finished `PIPELINE_STATE_SUCCEEDED` with 5 of 5 steps
  completed, in about 9 minutes (05:34 to 05:43 UTC).

  ![Vertex AI pipeline graph for gaze-classifier-20261214053420: build table, three training steps and the promotion gate, all completed](retrain/pipeline-graph.png)
- **Inputs:** [retrain/inputs.json](retrain/inputs.json) records the input data hash and source version. No app
  sessions were included (0 accepted, 1 awaiting review), so it trained on the curated team data: 7 people.
- **Decision: rejected.** [retrain/release.json](retrain/release.json) is the run's release record and
  [retrain/decision.json](retrain/decision.json) is the gate's full output, copied unchanged from
  `gs://ac215-grc-ml/training/gaze/pipeline_runs/d104a464b18ac4a3fd73622184d78bfe93ba6406-20261214-053420/`.
- **Production stayed on the rule:** the workflow's `promote` job was skipped because nothing was approved, so no
  model rollout happened.
- **Runs that correctly did nothing:** the runs for `f7a3cf0`, `55dadd9` and `59be1cb` (and the nightly run on
  2026-12-15) found no change to data or training code and skipped training, e.g.
  [run 49370499610](https://github.com/joyli-x/AC215_GRC/actions/runs/49370499610).

Gate checks for the three candidates (limits from `src/training/configs/promotion.yaml`; held-out people):

| Candidate | People beating the rule (≥ 0.67) | False flags per minute (≤ 0.2) | Recall gain over the rule (≥ 0.10) | A setting for every person | Passed |
|---|---|---|---|---|---|
| `gaze` | 0.571 ✗ | 0.36 ✗ | 0.06 ✗ | 7 of 7 ✓ | no |
| `gaze_blendshapes_balanced` | 0.857 ✓ | 3.93 ✗ | 0.645 ✓ | 1 of 7 ✗ | no |
| `gaze_blendshapes_balanced_targets` | 0.714 ✓ | 11.78 ✗ | 0.645 ✓ | 1 of 7 ✗ | no |

All three also passed the two data checks (7 people against a minimum of 5; valid metrics for all 7 folds).

Not collected:

- An approved model's rollout. No real model has passed the gate, so there is none to show; do not substitute a
  synthetic approval fixture for real-model promotion evidence.

Artifacts are uploaded by the workflows and written by the scripts under `EVIDENCE_DIR`. No cloud
screenshots or success logs are manufactured in this directory.
