# Local validation — 2026-12-09

These results were executed locally against the working tree. They are not a GitHub Actions run,
a GKE deployment, a scaling demonstration or a successful real-data Vertex model promotion.

## Actual service-container tests

Docker Desktop, Linux ARM64; production service Dockerfiles built with `BAKE_MODELS=0` (no model
weight download). Tests run as root with `infra/ci/unit.sh`; test files, templates and report
folders are bind-mounted. Audio additionally mounts tracked `src/audio/eval/aligned` and the
RAG example job descriptions read-only, since production images exclude those test inputs.
The API suite connects to an isolated real `postgres:16-alpine` test container.

| Service | Passed | Skipped | Covered/total lines | Line coverage |
|---|---:|---:|---:|---:|
| api-service | 78 | 0 | 929/1023 | 90.81% |
| audio | 133 | 1 | 529/567 | 93.30% |
| visual | 28 | 0 | 680/775 | 87.74% |
| interview-rag | 67 | 1 | 646/773 | 83.57% |
| training | 66 | 0 | 805/1046 | 76.96% |

Audio's one skip is opt-in full WhisperX inference with downloaded weights. RAG's one skip is
pipeline compilation when optional `kfp` is absent from the runtime image; that compilation was
exercised separately in the local source environment. Unit tests control external inference calls.
Audio's higher coverage than the host run includes ffmpeg-dependent preprocessing paths present
in its image. No real Whisper/MediaPipe/Gemini model-quality measurement is implied.

The five runtime scopes and the 70% failure threshold are identical to the configured CI runner.
The GitHub runner builds Linux AMD64 images, so its results must still be collected independently.
See [coverage-gaps.md](coverage-gaps.md) for every module/function with uncovered lines. CI
regenerates that inventory from the run's own coverage XML and uploads both as artifacts.

## Other executed checks

- Frontend Node container: 52 tests passed. Production frontend image: `nginx -t` passed.
- Real-gateway local harness: 2 HTTP/backend tests passed; 2 Playwright browser regressions passed.
  The round and results-page retry grading routes reach the real gateway without browser route
  stubs; downstream audio/visual/Gemini inference is deterministic test data. The harness does
  not use GKE, and does not replace the full Compose matrix on GitHub.
- Infrastructure regressions: 3 passed (digest/shared-state configuration, mocked-live-response
  rejection and forcing fresh inference for a model-version smoke check).
- RAG regression verifies that resetting a new release's question collection preserves the old
  release's documents and metadata for rollback.
- Strict Kubernetes v1.34 schema validation: 23 native resources passed. GKE `ManagedCertificate`
  and `BackendConfig` require server-side validation on the target cluster.
- Vertex gaze pipeline compiled locally without submission.
- Whole-repository Ruff, frontend lint, deployment shell syntax and `git diff --check` passed.

Raw local reports were written under `/private/tmp/grc-container-<service>-reports/coverage.xml`.
Reproduce container checks using the test job in `.github/workflows/ci.yml`; it contains the exact
image-build, fixture mounts, Postgres configuration, coverage and report-generation commands.
The offline resource check is `python infra/ci/validate_manifests.py` with
`kubernetes-validate==1.37.0` installed.

## Cloud execution still pending

This workspace has no usable Google application-default credentials and no selected Kubernetes
context. No GKE resources were created or scaled, no Vertex training was submitted, and no
production model was promoted in this validation. The recorded real-data MS3 candidates remain
rejected by the original quality gate. Successful synthetic gate tests do not change that result.

Follow [MS5.md](../../MS5.md) to configure GitHub WIF, cluster/buckets, HTTPS domain and the consented
smoke clip, then collect the checklist in [README.md](README.md). No cloud success evidence is
substituted with generated manifests or local fixture output.
