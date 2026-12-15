# Milestone 5 evidence

GKE deployment and the 1 → 3 → 1 scaling demo ran live on 2026-12-13: see [gke/release](gke/release/) (tested commit,
image digests, resources, live smoke) and [gke/scaling](gke/scaling/) (commands, pods, requests at each size).
Do not label generated manifests, compiled pipelines or mocked inference as a successful GKE/Vertex run.

Local coverage and uncovered-function inventories are recorded in [local-validation.md](local-validation.md) and
[coverage-gaps.md](coverage-gaps.md). All five service suites passed inside their Linux ARM64 images;
they do not replace the configured GitHub AMD64 CI run. Visual tests decode generated video with controlled
face detections; production MediaPipe and Whisper/Gemini quality are not measured by those tests.

Automatic runs on GitHub Actions after PR #46 merged (`d104a46`, 2026-12-14):

- GKE deployment started by `deploy.yml`: run
  [49220159451](https://github.com/joyli-x/AC215_GRC/actions/runs/49220159451), succeeded.
- Real-data retraining started by `retrain.yml`: run
  [49220159685](https://github.com/joyli-x/AC215_GRC/actions/runs/49220159685) submitted the Vertex pipeline
  `gs://ac215-grc-ml/training/gaze/pipeline_runs/d104a464b18ac4a3fd73622184d78bfe93ba6406-20261214-053420`;
  its `release.json` has `approved=false`, so promotion was skipped and production stayed on the 12°/15° rule.
  The run's `release.json` and input version are in that run's uploaded artifact `gaze-training-decision` (not copied here).

Not collected: a model rollout with a live response carrying a new model version, because no model has passed
the gate. Do not substitute a synthetic approval fixture for real-model promotion evidence.

Artifacts are uploaded by the workflows and written by the scripts under `EVIDENCE_DIR`. No cloud
screenshots or success logs are manufactured in this directory.
