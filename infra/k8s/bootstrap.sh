#!/usr/bin/env bash
# One-time GKE + keyless GitHub authentication setup. Run as a project administrator.
# Existing buckets, runtime service accounts and secrets are reused; no credential keys are created.
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${PROJECT:?set PROJECT}" "${GITHUB_REPOSITORY:?owner/repo required}"
REGION="${REGION:-us-central1}"; CLUSTER="${CLUSTER:-grc-ms5}"; NAMESPACE="${NAMESPACE:-grc}"
REPOSITORY="${REPOSITORY:-grc}"; ML_BUCKET="${ML_BUCKET:-ac215-grc-ml}"
SESSIONS_BUCKET="${SESSIONS_BUCKET:-ac215-grc-sessions}"
gcloud services enable container.googleapis.com iamcredentials.googleapis.com sts.googleapis.com \
  artifactregistry.googleapis.com aiplatform.googleapis.com secretmanager.googleapis.com --project "$PROJECT"
NUMBER=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
ensure_sa() {
  gcloud iam service-accounts describe "$1@$PROJECT.iam.gserviceaccount.com" --project "$PROJECT" >/dev/null 2>&1 || \
    gcloud iam service-accounts create "$1" --project "$PROJECT"
}
grant() {
  gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$1@$PROJECT.iam.gserviceaccount.com" --role="$2" --condition=None --quiet >/dev/null
}
bucket_grant() {
  gcloud storage buckets add-iam-policy-binding "gs://$1" --member="serviceAccount:$2@$PROJECT.iam.gserviceaccount.com" --role="$3" --quiet >/dev/null
}
for sa in grc-deployer grc-automation grc-nodes api-service audio-service visual interview-rag pipeline; do ensure_sa "$sa"; done
grant grc-nodes roles/container.defaultNodeServiceAccount
grant grc-nodes roles/artifactregistry.reader
grant grc-deployer roles/container.developer
grant grc-deployer roles/artifactregistry.writer
grant grc-automation roles/artifactregistry.writer
grant grc-automation roles/aiplatform.user
grant pipeline roles/aiplatform.user
grant interview-rag roles/aiplatform.user
bucket_grant "$ML_BUCKET" grc-automation roles/storage.objectAdmin
bucket_grant "$ML_BUCKET" pipeline roles/storage.objectAdmin
bucket_grant "$SESSIONS_BUCKET" grc-automation roles/storage.objectViewer
for sa in grc-deployer visual interview-rag; do bucket_grant "$ML_BUCKET" "$sa" roles/storage.objectViewer; done
for sa in grc-deployer audio-service; do bucket_grant "$SESSIONS_BUCKET" "$sa" roles/storage.objectViewer; done
for sa in api-service visual; do bucket_grant "$SESSIONS_BUCKET" "$sa" roles/storage.objectAdmin; done
gcloud iam service-accounts add-iam-policy-binding "pipeline@$PROJECT.iam.gserviceaccount.com" \
  --member="serviceAccount:grc-automation@$PROJECT.iam.gserviceaccount.com" --role=roles/iam.serviceAccountUser --project "$PROJECT" --quiet >/dev/null

gcloud iam workload-identity-pools describe grc-github --location=global --project "$PROJECT" >/dev/null 2>&1 || \
  gcloud iam workload-identity-pools create grc-github --location=global --project "$PROJECT"
gcloud iam workload-identity-pools providers describe github --location=global --workload-identity-pool=grc-github --project "$PROJECT" >/dev/null 2>&1 || \
  gcloud iam workload-identity-pools providers create-oidc github --project "$PROJECT" --location=global \
    --workload-identity-pool=grc-github --issuer-uri=https://token.actions.githubusercontent.com \
    --attribute-mapping='google.subject=assertion.sub,attribute.repository=assertion.repository' \
    --attribute-condition="assertion.repository=='$GITHUB_REPOSITORY' && assertion.ref=='refs/heads/main'"
for sa in grc-deployer grc-automation; do
  gcloud iam service-accounts add-iam-policy-binding "$sa@$PROJECT.iam.gserviceaccount.com" --project "$PROJECT" \
    --role=roles/iam.workloadIdentityUser \
    --member="principalSet://iam.googleapis.com/projects/$NUMBER/locations/global/workloadIdentityPools/grc-github/attribute.repository/$GITHUB_REPOSITORY" --quiet >/dev/null
done
gcloud container clusters describe "$CLUSTER" --region "$REGION" --project "$PROJECT" >/dev/null 2>&1 || \
  gcloud container clusters create-auto "$CLUSTER" --region "$REGION" --project "$PROJECT" \
    --service-account="grc-nodes@$PROJECT.iam.gserviceaccount.com" --release-channel=regular
gcloud container clusters get-credentials "$CLUSTER" --region "$REGION" --project "$PROJECT"
kubectl create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl apply -f -
for pair in api-service:api-service audio:audio-service visual:visual interview-rag:interview-rag; do
  gcloud iam service-accounts add-iam-policy-binding "${pair##*:}@$PROJECT.iam.gserviceaccount.com" --project "$PROJECT" \
    --role=roles/iam.workloadIdentityUser --member="serviceAccount:$PROJECT.svc.id.goog[$NAMESPACE/${pair%%:*}]" --quiet >/dev/null
done
gcloud compute addresses describe grc-frontend --global --project "$PROJECT" >/dev/null 2>&1 || \
  gcloud compute addresses create grc-frontend --global --project "$PROJECT"
# The page PUTs answers over 30 MB straight to the sessions bucket: its CORS must allow the GKE app's origin too.
if [ -n "${APP_DOMAIN:-}" ]; then
  PROJECT="$PROJECT" REGION="$REGION" SESSIONS_BUCKET="$SESSIONS_BUCKET" EXTRA_ORIGINS="https://$APP_DOMAIN" \
    bash infra/set_upload_cors.sh
else
  echo "!! APP_DOMAIN not set: run again with it (or EXTRA_ORIGINS=https://<APP_DOMAIN> bash infra/set_upload_cors.sh)," \
       "or answers over 30 MB can't be uploaded from the GKE app" >&2
fi
# Secret values travel through stdin to kubectl, never shell arguments or logs.
export PROJECT NAMESPACE
python3 infra/k8s/secrets.py
echo "WIF_PROVIDER=projects/$NUMBER/locations/global/workloadIdentityPools/grc-github/providers/github"
echo "GKE_DEPLOY_SERVICE_ACCOUNT=grc-deployer@$PROJECT.iam.gserviceaccount.com"
echo "TRAINING_AUTOMATION_SERVICE_ACCOUNT=grc-automation@$PROJECT.iam.gserviceaccount.com"
echo "GKE_CLUSTER=$CLUSTER GKE_LOCATION=$REGION"
echo "Point APP_DOMAIN DNS to $(gcloud compute addresses describe grc-frontend --global --project "$PROJECT" --format='value(address)')"
