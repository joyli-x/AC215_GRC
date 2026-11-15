#!/usr/bin/env bash
# One-time shared GCP setup for Milestone 3 (safe to re-run: every step skips what already exists).
# Run as the project owner:  bash infra/gcp_setup.sh
# Teammate access is a separate, explicit step:  GRANT_TEAM=1 bash infra/gcp_setup.sh
set -euo pipefail

PROJECT="${PROJECT:-ac215-peter}"
REGION="${REGION:-us-central1}"
AR_REPO="${AR_REPO:-grc}"                                   # images: $REGION-docker.pkg.dev/$PROJECT/$AR_REPO/<service>
SESSIONS_BUCKET="${SESSIONS_BUCKET:-ac215-grc-sessions}"   # gs://.../sessions/<session_id>/raw.webm + result.json
ML_BUCKET="${ML_BUCKET:-ac215-grc-ml}"                     # training data, models, pipeline root, published question bank
BUDGET_USD="${BUDGET_USD:-40}"
# Teammates who may deploy services and submit Vertex AI jobs.
TEAM=(elizabethijiang@gmail.com ehzhang@berkeley.edu sicjoyli@gmail.com kefan_gu@g.harvard.edu ejiang@g.harvard.edu elainezhang@g.harvard.edu)

gcloud config set project "$PROJECT" >/dev/null

echo "== APIs"
gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
  aiplatform.googleapis.com logging.googleapis.com monitoring.googleapis.com secretmanager.googleapis.com \
  billingbudgets.googleapis.com iamcredentials.googleapis.com storage.googleapis.com

echo "== Artifact Registry: $AR_REPO ($REGION)"
gcloud artifacts repositories describe "$AR_REPO" --location "$REGION" >/dev/null 2>&1 ||
  gcloud artifacts repositories create "$AR_REPO" --location "$REGION" --repository-format docker \
    --description "AC215 GRC service and training images"

echo "== Buckets"
for b in "$SESSIONS_BUCKET" "$ML_BUCKET"; do
  gcloud storage buckets describe "gs://$b" >/dev/null 2>&1 ||
    gcloud storage buckets create "gs://$b" --location "$REGION" --uniform-bucket-level-access
done

echo "== Service accounts (one per service, plus training and pipeline; ids must be 6-30 chars, so audio is audio-service)"
for sa in api-service audio-service visual interview-rag training pipeline; do
  gcloud iam service-accounts describe "$sa@$PROJECT.iam.gserviceaccount.com" >/dev/null 2>&1 ||
    gcloud iam service-accounts create "$sa" --display-name "$sa"
done
sa() { echo "serviceAccount:$1@$PROJECT.iam.gserviceaccount.com"; }
bucket_role() { gcloud storage buckets add-iam-policy-binding "gs://$1" --member "$2" --role "$3" >/dev/null; }
project_role() { gcloud projects add-iam-policy-binding "$PROJECT" --member "$1" --role "$2" --condition=None >/dev/null; }

echo "== Service-account roles"
# api-service: owns the sessions bucket and calls the private services.
bucket_role "$SESSIONS_BUCKET" "$(sa api-service)" roles/storage.objectAdmin
project_role "$(sa api-service)" roles/run.invoker
# audio and visual: read the upload, write their outputs next to it.
for s in audio-service visual; do bucket_role "$SESSIONS_BUCKET" "$(sa $s)" roles/storage.objectAdmin; done
# interview-rag: Gemini on Vertex AI + the published question bank.
project_role "$(sa interview-rag)" roles/aiplatform.user
bucket_role "$ML_BUCKET" "$(sa interview-rag)" roles/storage.objectViewer
# training (Vertex AI custom jobs) and pipeline (Vertex AI Pipelines): data in, models out.
for s in training pipeline; do
  project_role "$(sa $s)" roles/aiplatform.user
  project_role "$(sa $s)" roles/artifactregistry.reader
  project_role "$(sa $s)" roles/secretmanager.secretAccessor
  bucket_role "$ML_BUCKET" "$(sa $s)" roles/storage.objectAdmin
  bucket_role "$SESSIONS_BUCKET" "$(sa $s)" roles/storage.objectViewer
done
# every service writes logs
for s in api-service audio-service visual interview-rag training pipeline; do project_role "$(sa $s)" roles/logging.logWriter; done

echo "== Secret: W&B API key (value added by the owner once: see infra/README.md)"
gcloud secrets describe wandb-api-key >/dev/null 2>&1 ||
  gcloud secrets create wandb-api-key --replication-policy automatic

echo "== Secret: salt for the pseudonymous user id in consent.json (docs/gaze_training_data.md)"
if ! gcloud secrets describe gaze-user-hash-salt >/dev/null 2>&1; then
  gcloud secrets create gaze-user-hash-salt --replication-policy automatic
  openssl rand -hex 32 | tr -d '\n' | gcloud secrets versions add gaze-user-hash-salt --data-file=-
fi
gcloud secrets add-iam-policy-binding gaze-user-hash-salt --member "$(sa api-service)" --role roles/secretmanager.secretAccessor >/dev/null

if [[ "${GRANT_TEAM:-0}" == "1" ]]; then
  echo "== Teammates"
  for u in "${TEAM[@]}"; do
    for r in roles/editor roles/iam.serviceAccountUser roles/run.admin roles/secretmanager.secretAccessor; do
      project_role "user:$u" "$r"
    done
  done
else
  echo "== Teammates: skipped (run with GRANT_TEAM=1 to grant ${TEAM[*]})"
fi

echo "== Budget alert ($BUDGET_USD USD, 50/90/100%)"
BA=$(gcloud billing projects describe "$PROJECT" --format 'value(billingAccountName)')
if gcloud billing budgets list --billing-account "$BA" --format 'value(displayName)' 2>/dev/null | grep -qx "ac215-grc"; then
  echo "budget exists"
else
  gcloud billing budgets create --billing-account "$BA" --display-name ac215-grc \
    --budget-amount "${BUDGET_USD}USD" \
    --filter-projects "projects/$(gcloud projects describe "$PROJECT" --format 'value(projectNumber)')" \
    --threshold-rule percent=0.5 --threshold-rule percent=0.9 --threshold-rule percent=1.0 ||
    echo "!! budget not created (needs billing-account permission); set it in the console"
fi

echo "== Done"
echo "images:   $REGION-docker.pkg.dev/$PROJECT/$AR_REPO/<service>:<tag>"
echo "sessions: gs://$SESSIONS_BUCKET    ml: gs://$ML_BUCKET"
