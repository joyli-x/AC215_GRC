# Milestone 5: Kubernetes, CI/CD and model delivery

This implementation adds a GKE target without removing the existing Compose/Cloud Run setup.
The application runs on Kubernetes; gaze training stays on Vertex AI Pipelines, and Gemini is
accessed as a managed API. No Gemini fine-tuning is claimed.

## Requirement mapping and current evidence

| Requirement | Implementation | Verification |
|---|---|---|
| Deploy application to Kubernetes | `infra/k8s/render.py`, `bootstrap.sh`, `build.sh`, `deploy.sh` | Live on GKE Autopilot cluster `grc-ms5` (us-central1) at https://8-232-135-18.nip.io: `deploy.sh` first rolled out commit 17c0e78 by image digest and its live smoke passed ([release evidence](evidence/ms5/gke/release/)); later releases were rolled out by `deploy.yml` |
| Manual scale up/down | `infra/k8s/scale.sh`, API `/ready` reports pod identity | Run on the live cluster: requests reached all three API pods and the saved retry chain stayed readable at 1, 3 and 1 replicas ([scaling evidence](evidence/ms5/gke/scaling/)) |
| Unit tests across containers | Every PR tests all five Python services in their images, frontend in a Node test image | Green on GitHub Actions (AMD64) on pushes and pull requests to main |
| API integration on every PR | Existing Compose integration/system jobs plus unstubbed result-page and round browser regressions | Local HTTP/browser checks use the real gateway with downstream inference mocked |
| Deploy on main merge | `deploy.yml` consumes successful CI runs from pushes to main | Only the tested SHA is checked out; superseded commits are rejected. Ran automatically and passed its live API check on four merges on 2026-12-14 and 15, e.g. [run 49370499598](https://github.com/joyli-x/AC215_GRC/actions/runs/49370499598) ([all four](evidence/ms5/README.md#automatic-deployment-on-merge-to-main)) |
| API/backend line coverage ≥70% | `infra/ci/unit.sh`, coverage XML and function-level gap inventories | Enforced per first-party backend service; frontend has tests but no mandatory coverage percentage |
| Preprocess/train/evaluate | Existing `gaze_pipeline.py` + `gaze_tasks.py` | Vertex AI pipeline `gaze-classifier-20261214053420` ran all five steps (build table, three training and evaluation steps, promotion gate) on the real data and succeeded ([evidence](evidence/ms5/README.md#automatic-retraining-and-the-promotion-gate)) |
| Automatic retraining | `retrain.yml`, `prepare_inputs.py` | Relevant source changes and current consented, reviewed data are versioned; scheduled detection runs daily. The merge of `d104a46` started a real retraining run ([run 49220159685](https://github.com/joyli-x/AC215_GRC/actions/runs/49220159685)); later merges that changed neither data nor training code skipped training |
| Only passing models deploy | `gate.py`, `release.py`, `serving.py`, `promote.sh` | Tested approval, rejection, stale candidates, checksum/library mismatch and actual model-driven HTTP response. On the real run all three candidates were rejected and the promote job did not run ([gate decision](evidence/ms5/retrain/decision.json)) |

## Runtime architecture

```mermaid
flowchart LR
  Browser -->|HTTPS| Ingress --> Frontend
  Frontend -->|/api| API
  API --> Audio
  API --> Visual
  API --> RAG
  API --> Postgres[(Postgres + PVC)]
  API --> GCS[(GCS sessions and learner memory)]
  Audio --> GCS
  Visual --> GCS
  Visual --> Models[(Immutable model artifacts)]
  RAG --> Chroma[(Chroma + PVC)]
  RAG --> Vertex[Managed Gemini / embeddings]
  Loader[Versioned loader Job] --> Chroma
```

Only the frontend is exposed by Ingress. Audio, visual, RAG, database and vector database use
cluster-internal Services. GKE workloads obtain Google API access through Workload Identity;
service-account keys are not mounted into Pods. Model and code publishers use separate GitHub identities.

Kubernetes API readiness refuses a pod-local SQLite backend, missing GCS storage (the sessions bucket
and the learners bucket) or the default hash salt. History uses Postgres; learner memory uses the
existing generation-checked GCS store in its own bucket, which only api-service can read.
Media files are passed as `gs://` URIs. Audio/visual use request-local temporary workspaces rather
than a cross-node hostPath. Postgres and Chroma are single-instance StatefulSets with PVCs: this
is persistent project infrastructure, not a claim of a highly available database cluster.

The renderer produces a Kubernetes `List` in JSON (accepted by `kubectl apply -f`). Production
deployments use the per-service image digests produced by `build.sh`. A code release preserves the
currently selected gaze model. The question-bank loader is a versioned Job; deployment waits for it.
ConfigMaps and Chroma collections are namespaced by the code version. A new loader therefore does
not reset the collection still used by the previous deployment, and rollback restores its previous
configuration/index. Keep those older collections and ConfigMaps until their rollback window closes.

Public recording requires HTTPS. Configure a DNS name and the GKE managed certificate; certificate
issuance/DNS propagation must finish before the HTTPS smoke test passes. With no domain, use
`kubectl -n grc port-forward service/frontend 3000:3000` for a localhost demo. `file://` is only a
static preview (the independent Pavlos dialog works there); it cannot run the interview application.

## One-time setup

Prerequisites: authenticated Google Cloud CLI, `gke-gcloud-auth-plugin`, kubectl, Docker/buildx,
project/billing access, existing Artifact Registry repository and the two project buckets. Existing
`infra/gcp_setup.sh` documents the original buckets and shared salt. Do not recreate shared data.

```bash
export PROJECT=ac215-peter REGION=us-central1 REPOSITORY=grc CLUSTER=grc-ms5
export GITHUB_REPOSITORY=joyli-x/AC215_GRC
export APP_DOMAIN=<the GKE app's DNS name>   # its https origin is added to the sessions bucket's upload CORS
bash infra/k8s/bootstrap.sh
```

The page uploads answers over 30 MB straight to the sessions bucket, so the bucket's CORS must allow the GKE
app's origin as well as the Cloud Run frontend's. Bootstrap adds `https://$APP_DOMAIN` through
`infra/set_upload_cors.sh`, which keeps origins already allowed, so a later Cloud Run deploy doesn't drop it.

Bootstrap provisions GKE, runtime identities and the GitHub Workload Identity pool. Its GitHub trust
condition is restricted to this repository and `refs/heads/main`. It creates random Postgres credentials
only if absent and reuses the existing `gaze-user-hash-salt` from Secret Manager. Secret values are
passed through stdin, not printed or committed. Existing Secrets are never silently rotated.

Set these GitHub repository/environment variables before enabling production workflows:

Code/model workflows skip cloud execution while `WIF_PROVIDER` or `GCP_PROJECT` is unset; once
configured, main CI and the scheduled data checks activate automatically. A skipped job is not deployment evidence.

| Variable | Value/source |
|---|---|
| `GCP_PROJECT`, `GCP_REGION`, `ARTIFACT_REPOSITORY` | Project, region and registry repository |
| `GKE_CLUSTER`, `GKE_LOCATION` | Cluster name and regional location printed by bootstrap |
| `WIF_PROVIDER` | Provider resource name printed by bootstrap |
| `GKE_DEPLOY_SERVICE_ACCOUNT` | `grc-deployer@<project>.iam.gserviceaccount.com` |
| `TRAINING_AUTOMATION_SERVICE_ACCOUNT` | `grc-automation@<project>.iam.gserviceaccount.com` |
| `PIPELINE_SERVICE_ACCOUNT` | `pipeline@<project>.iam.gserviceaccount.com` |
| `APP_DOMAIN`, `APP_URL` | DNS name pointed at `grc-frontend`, and `https://<name>` |
| `SESSIONS_BUCKET`, `ML_BUCKET` | Existing session and ML buckets |
| `LEARNERS_BUCKET` (optional) | Practice-memory bucket; `infra/k8s/render.py` defaults to `ac215-grc-learners` |
| `SMOKE_VIDEO_URI` | A consented reference clip with audible speech and a visible face, accessible to the deployer |
| `TRAINING_BASE_INPUTS_URI` | Fixed curated team dataset folder with `labels/` and `frames/`; never an earlier app-ingest snapshot |

Optional W&B access uses the existing `wandb-api-key` Secret Manager secret; training gracefully
records W&B unavailability while retaining metrics/artifacts. No cloud credentials are needed on PRs.

## Application deployment and scaling

`deploy.yml` runs only after the exact main push passed CI. All images build from that SHA, are
published to Artifact Registry, then deployed by digest. Readiness and rollout completion precede
an actual speaking-video request and a second graded answer linked to the first. The smoke test
checks backend follow-ups, saved history, retry comparison and progress; mocked inference or a
model-to-rule fallback fails live acceptance. It is not a live four-question-round quality benchmark.

For a manual run after tests:

```bash
export TAG=$(git rev-parse HEAD) IMAGES_JSON=/tmp/grc-images.json
export APP_DOMAIN=your-configured-domain APP_URL=https://your-configured-domain
export SMOKE_VIDEO=/path/to/consented-reference.webm
gcloud auth configure-docker "$REGION-docker.pkg.dev"
bash infra/k8s/build.sh
bash infra/k8s/deploy.sh
EVIDENCE_DIR=/tmp/grc-scaling bash infra/k8s/scale.sh
```

`scale.sh` performs `kubectl -n grc scale deployment/api-service --replicas=1`, then `3`, then `1`.
Each stage records pods and requests. The same test browser ID/session IDs are reused, so losing
history or a retry chain after changing replicas fails the demonstration. Only its own test records
are used. Evidence is written under `EVIDENCE_DIR`; review logs before placing them in the report.

Failed code rollouts restore recorded deployment revisions. Initial deployment has no earlier
revision to restore. Rollback does not reverse database migrations; this change creates the existing
history schema on first use and introduces no destructive schema migration. Back up persistent
data before future schema-changing releases.

## Automated ML workflow

1. After successful main CI, or on the daily scheduled check, prepare the current data snapshot.
   A manual workflow dispatch can force a re-evaluation, but still requires successful CI for HEAD.
2. Fetch the fixed curated base; re-check current calibration consent, completion and quality.
   App sessions count only once a reviewer has approved them in
   `training/gaze/automation/approved_sessions.json` (anyone can send a consented calibration with labels
   of their choosing; without that file, runs train on the curated team data alone; see
   `docs/gaze_training_data.md`). Copy labels/extracted features only, never raw app video. Previously withdrawn app sessions do
   not survive through an older auto-ingest base. New arbitrary DVC clips still need labels and
   feature extraction before inclusion in the curated base; changing `data.dvc` alone is not labelled data.
3. Hash content and ML source version. No effective change means no training. Upload new objects
   under a content-addressed input version and write `COMPLETE.json` last. UI-only commits do not retrain.
4. Build the training image and pin its digest. Submit Vertex preprocessing → training → held-out
   evaluation → promotion gate. Wait for the pipeline to finish; submission alone is not success.
5. Write this run's `release.json`, including run ID, commit, artifact checksums, data hash, operating
   point and gate checks. Rejection writes an explicit rejected manifest; a previous `CANDIDATE.json`
   is never used to decide this run. Registered model folders are content-addressed and immutable.
6. Only an approved manifest matching this run/commit starts the production model rollout. The
   visual service verifies checksums and scikit-learn compatibility before readiness. A live inference
   smoke test checks the returned model version; failure restores the prior visual revision.

Training is serialized separately from production rollouts, so a long training job does not hold
the application deployment lock. Code and model rollout mutations share the production lock.
The training task's four-hour timeout bounds the workflow, but cancelling a workflow does not
implicitly prove Vertex stopped; inspect/cancel the corresponding Vertex job when cleaning up.

### Fixed quality gate

Rules remain in `src/training/configs/promotion.yaml`: at least 5 held-out people; at least 67% of
people with balanced accuracy no worse than the rule; at most 0.2 held-out false flags/minute;
and at least 0.10 absolute held-out recall improvement at the same false-flag budget. Every person
must have an eligible operating point. Invalid/missing metrics and missing artifacts are rejected.

The recorded MS3 real-data candidates did not pass this gate, and neither did the three candidates
from the automatic run on 2026-12-14 (each exceeded the false-flag limit; see
[the evidence](evidence/ms5/README.md#automatic-retraining-and-the-promotion-gate)). This implementation does not lower
the thresholds or claim a new real model passed. Synthetic tests demonstrate approval/rejection and
serving behavior only. Actual successful promotion requires sufficient labelled data and a passing
real evaluation. Default serving remains the rule; shadow mode is still available separately.

## Evidence and cleanup

See `docs/evidence/ms5/README.md` for local checks and remaining cloud evidence. CI uploads coverage
XML plus uncovered-line/function inventories, browser screenshots, and failure logs. Deployment and
retraining workflows upload version, decision and smoke evidence.

After the demonstration, release compute when no longer needed. Inspect ownership first:
deleting a GKE cluster does not guarantee persistent disks, reserved IP addresses or registry images
were deleted. Preserve the team buckets, shared IAM identities and database backups. Cleanup of
shared cloud resources is a separate explicit action, not an automatic post-demo deletion.
