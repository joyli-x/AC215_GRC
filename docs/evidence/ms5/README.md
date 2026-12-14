# Milestone 5 evidence

GKE deployment and the 1 → 3 → 1 scaling demo ran live on 2026-12-13: see [gke/release](gke/release/) (tested commit,
image digests, resources, live smoke) and [gke/scaling](gke/scaling/) (commands, pods, requests at each size).
Do not label generated manifests, compiled pipelines or mocked inference as a successful GKE/Vertex run.

Local coverage and uncovered-function inventories are recorded in [local-validation.md](local-validation.md) and
[coverage-gaps.md](coverage-gaps.md). All five service suites passed inside their Linux ARM64 images;
they do not replace the configured GitHub AMD64 CI run. Visual tests decode generated video with controlled
face detections; production MediaPipe and Whisper/Gemini quality are not measured by those tests.

Still to collect after cloud authentication/configuration:

- A GKE deployment started by `deploy.yml` after a merge to `main` (the live one above was started by hand).
- Vertex pipeline graph and terminal status for an automatically triggered real-data run.
- This run's input/source version, evaluation metrics and approved/rejected `release.json`.
- If approved: the visual model rollout and live response carrying the corresponding model version.
- If rejected: evidence that production stayed on its prior model/rule. Do not substitute a synthetic
  approval fixture for real-model promotion evidence.

Artifacts are uploaded by the workflows and written by the scripts under `EVIDENCE_DIR`. No cloud
screenshots or success logs are manufactured in this directory.
