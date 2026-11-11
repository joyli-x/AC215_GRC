#!/usr/bin/env bash
# A separate real-RAG preview; the team's existing api-service deployment is preserved.
set -euo pipefail
cd "$(dirname "$0")"
PROJECT="${PROJECT:-ac215-peter}"
REGION="${REGION:-us-central1}"
SERVICE="${SERVICE:-interview-rag-preview}"
RAG_URL=$(gcloud run services describe interview-rag --project "$PROJECT" --region "$REGION" --format='value(status.url)')
TAG="rag-$(git rev-parse --short HEAD)-$(date -u +%Y%m%d%H%M%S)"
IMAGE="$REGION-docker.pkg.dev/$PROJECT/grc/api-service:$TAG"
gcloud builds submit . --project "$PROJECT" --tag "$IMAGE" --quiet
gcloud run deploy "$SERVICE" --project "$PROJECT" --region "$REGION" --image "$IMAGE" \
  --service-account "api-service@$PROJECT.iam.gserviceaccount.com" \
  --allow-unauthenticated --port 8080 --cpu 1 --memory 512Mi --concurrency 4 \
  --min-instances 0 --max-instances 1 --timeout 300 \
  --set-env-vars="RAG_URL=$RAG_URL,AUDIO_URL=http://127.0.0.1:9,VISUAL_URL=http://127.0.0.1:9" --quiet
gcloud run services describe "$SERVICE" --project "$PROJECT" --region "$REGION" --format='value(status.url)'
