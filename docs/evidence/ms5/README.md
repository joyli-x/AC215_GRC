# Milestone 5 evidence

The implementation and local validation are available; live cloud execution is not yet evidenced.
Do not label generated manifests, compiled pipelines or mocked inference as a successful GKE/Vertex run.

Local coverage and uncovered-function inventories are recorded in [local-validation.md](local-validation.md) and
[coverage-gaps.md](coverage-gaps.md). All five service suites passed inside their Linux ARM64 images;
they do not replace the configured GitHub AMD64 CI run. Visual tests decode generated video with controlled
face detections; production MediaPipe and Whisper/Gemini quality are not measured by those tests.

Still to collect after cloud authentication/configuration:

- A successful GitHub PR run covering all service containers, API integration and browser flows.
- Successful `main` CI followed by GKE deployment: tested commit, image digests, ready Pods and live smoke.
- `scale.sh` commands/logs for 1 → 3 → 1 API replicas, with the same saved retry chain readable throughout.
- Vertex pipeline graph and terminal status for an automatically triggered real-data run.
- This run's input/source version, evaluation metrics and approved/rejected `release.json`.
- If approved: the visual model rollout and live response carrying the corresponding model version.
- If rejected: evidence that production stayed on its prior model/rule. Do not substitute a synthetic
  approval fixture for real-model promotion evidence.

Artifacts are uploaded by the workflows and written by the scripts under `EVIDENCE_DIR`. No cloud
screenshots or success logs are manufactured in this directory.
