#!/usr/bin/env bash
# Build api-service with Cloud Build, push it to Artifact Registry and (re)deploy it on Cloud Run.
#   bash infra/deploy_api_service.sh            # real mode: calls the deployed audio/visual/rag services
#   MOCK=1 bash infra/deploy_api_service.sh     # demo mode: answers from static/sample.json, no other service needed
# Service URLs: set AUDIO_URL / VISUAL_URL / RAG_URL to the Cloud Run URLs once those services exist;
# unset ones default to the names below, which the script resolves from Cloud Run (or leaves empty).
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT="${PROJECT:-ac215-peter}"
REGION="${REGION:-us-central1}"
AR_REPO="${AR_REPO:-grc}"
SERVICE="${SERVICE:-api-service}"
SESSIONS_BUCKET="${SESSIONS_BUCKET:-ac215-grc-sessions}"
TAG="${TAG:-$(git rev-parse --short HEAD)}"
IMAGE="$REGION-docker.pkg.dev/$PROJECT/$AR_REPO/$SERVICE:$TAG"

url_of() { gcloud run services describe "$1" --region "$REGION" --project "$PROJECT" --format 'value(status.url)' 2>/dev/null || true; }
AUDIO_URL="${AUDIO_URL:-$(url_of audio-service)}"; AUDIO_URL="${AUDIO_URL:-$(url_of audio)}"
VISUAL_URL="${VISUAL_URL:-$(url_of visual)}"
RAG_URL="${RAG_URL:-$(url_of interview-rag)}"

echo "== build $IMAGE"
gcloud builds submit src/api-service --tag "$IMAGE" --project "$PROJECT" --quiet

echo "== deploy $SERVICE (mock=${MOCK:-0}; audio=$AUDIO_URL visual=$VISUAL_URL rag=$RAG_URL)"
gcloud run deploy "$SERVICE" --image "$IMAGE" --region "$REGION" --project "$PROJECT" \
  --service-account "api-service@$PROJECT.iam.gserviceaccount.com" \
  --allow-unauthenticated \
  --memory 1Gi --cpu 1 --concurrency 10 --min-instances 0 --max-instances 3 \
  --timeout 3600 \
  --set-env-vars "SESSIONS_BUCKET=$SESSIONS_BUCKET,MOCK=${MOCK:-0},AUDIO_URL=$AUDIO_URL,VISUAL_URL=$VISUAL_URL,RAG_URL=$RAG_URL" \
  --set-secrets "GAZE_USER_HASH_SALT=gaze-user-hash-salt:latest" \
  --quiet

URL=$(url_of "$SERVICE")
echo "== deployed: $URL"
curl -s "$URL/health"; echo
