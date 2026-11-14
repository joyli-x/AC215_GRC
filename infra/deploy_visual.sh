#!/usr/bin/env bash
# Build the visual service with Cloud Build and (re)deploy it on Cloud Run, private, with the same
# settings as the live service (deployed 2026-11-13): 4 GiB, 2 CPU, timeout 900 s, max 3 instances,
# service account visual@, callable only by api-service.
#   bash infra/deploy_visual.sh
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT="${PROJECT:-ac215-peter}"
REGION="${REGION:-us-central1}"
AR_REPO="${AR_REPO:-grc}"
TAG="${TAG:-$(git rev-parse --short HEAD)}"
IMAGE="$REGION-docker.pkg.dev/$PROJECT/$AR_REPO/visual:$TAG"

echo "== build $IMAGE"
gcloud builds submit src/visual --tag "$IMAGE" --project "$PROJECT" --quiet

echo "== deploy visual (private)"
gcloud run deploy visual --image "$IMAGE" --region "$REGION" --project "$PROJECT" \
  --service-account "visual@$PROJECT.iam.gserviceaccount.com" \
  --no-allow-unauthenticated \
  --memory 4Gi --cpu 2 --cpu-boost --concurrency 1 --min-instances 0 --max-instances 3 --timeout 900 \
  --set-env-vars "SESSIONS_BUCKET=${SESSIONS_BUCKET:-ac215-grc-sessions}" \
  --quiet
gcloud run services add-iam-policy-binding visual --region "$REGION" --project "$PROJECT" \
  --member "serviceAccount:api-service@$PROJECT.iam.gserviceaccount.com" --role roles/run.invoker --quiet >/dev/null

URL=$(gcloud run services describe visual --region "$REGION" --project "$PROJECT" --format 'value(status.url)')
echo "== deployed: $URL"
curl -s -H "Authorization: Bearer $(gcloud auth print-identity-token)" "$URL/health"; echo
