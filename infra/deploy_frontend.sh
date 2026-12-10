#!/usr/bin/env bash
# Build the frontend (nginx + page) with Cloud Build and deploy it on Cloud Run, forwarding /api/* to api-service.
#   bash infra/deploy_frontend.sh               # API_UPSTREAM = the deployed api-service URL
#   API_UPSTREAM=https://... bash infra/deploy_frontend.sh
# The page is public; it holds no secrets. Its runtime service account has no roles.
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT="${PROJECT:-ac215-peter}"
REGION="${REGION:-us-central1}"
AR_REPO="${AR_REPO:-grc}"
SERVICE="${SERVICE:-frontend}"
SA="$SERVICE@$PROJECT.iam.gserviceaccount.com"          # the account created below, under the same name
TAG="${TAG:-$(git rev-parse --short HEAD)$([ -n "$(git status --porcelain -- src/frontend)" ] && echo -dirty || true)}"
IMAGE="$REGION-docker.pkg.dev/$PROJECT/$AR_REPO/$SERVICE:$TAG"

API_UPSTREAM="${API_UPSTREAM:-$(gcloud run services describe api-service --region "$REGION" --project "$PROJECT" --format 'value(status.url)')}"
[ -n "$API_UPSTREAM" ] || { echo "api-service is not deployed; run infra/deploy_api_service.sh first" >&2; exit 1; }

# A runtime identity with no permissions (instead of the default compute account, which has Editor).
gcloud iam service-accounts describe "$SA" --project "$PROJECT" >/dev/null 2>&1 ||
  gcloud iam service-accounts create "$SERVICE" --project "$PROJECT" --display-name "frontend (nginx, no roles)"

echo "== build $IMAGE"
gcloud builds submit src/frontend --tag "$IMAGE" --project "$PROJECT" --quiet

echo "== deploy $SERVICE (/api -> $API_UPSTREAM)"
gcloud run deploy "$SERVICE" --image "$IMAGE" --region "$REGION" --project "$PROJECT" \
  --service-account "$SA" --allow-unauthenticated --port 3000 \
  --memory 512Mi --cpu 1 --concurrency 80 --min-instances 0 --max-instances 3 \
  --timeout 3600 \
  --set-env-vars "API_UPSTREAM=$API_UPSTREAM" \
  --quiet

URL=$(gcloud run services describe "$SERVICE" --region "$REGION" --project "$PROJECT" --format 'value(status.url)')
echo "== deployed: $URL"
# Big answers are PUT straight to the sessions bucket from this page: allow every URL it answers on.
FRONTEND_SERVICE="$SERVICE" PROJECT="$PROJECT" REGION="$REGION" bash infra/set_upload_cors.sh
curl -s "$URL/api/health"; echo
