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
# Saved sessions are a SQLite file inside the instance until MS5 picks a managed database
# (Cloud SQL ~$51/month idle vs Firestore). One instance keeps every request on the same file;
# the history still resets when the service scales to zero.
MAX_INSTANCES="${MAX_INSTANCES:-1}"
IMAGE="$REGION-docker.pkg.dev/$PROJECT/$AR_REPO/$SERVICE:$TAG"

url_of() { gcloud run services describe "$1" --region "$REGION" --project "$PROJECT" --format 'value(status.url)' 2>/dev/null || true; }
AUDIO_URL="${AUDIO_URL:-$(url_of audio)}"
VISUAL_URL="${VISUAL_URL:-$(url_of visual)}"
RAG_URL="${RAG_URL:-$(url_of interview-rag)}"

echo "== build $IMAGE"
gcloud builds submit src/api-service --tag "$IMAGE" --project "$PROJECT" --quiet

# Only URLs that resolved are written, so a failed lookup never blanks a working one on the service.
ENV_VARS="SESSIONS_BUCKET=$SESSIONS_BUCKET,MOCK=${MOCK:-0}"
[ -n "$AUDIO_URL" ] && ENV_VARS="$ENV_VARS,AUDIO_URL=$AUDIO_URL"
[ -n "$VISUAL_URL" ] && ENV_VARS="$ENV_VARS,VISUAL_URL=$VISUAL_URL"
[ -n "$RAG_URL" ] && ENV_VARS="$ENV_VARS,RAG_URL=$RAG_URL"
echo "== deploy $SERVICE (mock=${MOCK:-0}; audio=${AUDIO_URL:-keep} visual=${VISUAL_URL:-keep} rag=${RAG_URL:-keep})"
gcloud run deploy "$SERVICE" --image "$IMAGE" --region "$REGION" --project "$PROJECT" \
  --service-account "api-service@$PROJECT.iam.gserviceaccount.com" \
  --allow-unauthenticated \
  --memory 1Gi --cpu 1 --concurrency 10 --min-instances 0 --max-instances "$MAX_INSTANCES" \
  --timeout 3600 \
  --update-env-vars "$ENV_VARS" \
  --set-secrets "GAZE_USER_HASH_SALT=gaze-user-hash-salt:latest" \
  --quiet

URL=$(url_of "$SERVICE")
echo "== deployed: $URL"
curl -s "$URL/health"; echo
