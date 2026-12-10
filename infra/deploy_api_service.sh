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
LEARNERS_BUCKET="${LEARNERS_BUCKET:-ac215-grc-learners}"   # résumés/JDs: only api-service can read it
# Saved sessions and progress live in Cloud SQL (Postgres, db-f1-micro; created by infra/gcp_setup.sh).
# DATABASE_URL comes from the secret database-url and connects through the Cloud SQL socket.
SQL_INSTANCE="${SQL_INSTANCE:-$PROJECT:$REGION:grc-pg}"
# The tag names the commit; "-dirty" when the folder has uncommitted changes, so a tag never lies.
TAG="${TAG:-$(git rev-parse --short HEAD)$([ -n "$(git status --porcelain -- src/api-service)" ] && echo -dirty || true)}"
# History is in Postgres and practice memory in GCS (generation-checked writes), so instances can scale.
MAX_INSTANCES="${MAX_INSTANCES:-3}"
IMAGE="$REGION-docker.pkg.dev/$PROJECT/$AR_REPO/$SERVICE:$TAG"

url_of() { gcloud run services describe "$1" --region "$REGION" --project "$PROJECT" --format 'value(status.url)' 2>/dev/null || true; }
AUDIO_URL="${AUDIO_URL:-$(url_of audio)}"
VISUAL_URL="${VISUAL_URL:-$(url_of visual)}"
RAG_URL="${RAG_URL:-$(url_of interview-rag)}"

echo "== build $IMAGE"
gcloud builds submit src/api-service --tag "$IMAGE" --project "$PROJECT" --quiet

# Only URLs that resolved are written, so a failed lookup never blanks a working one on the service.
ENV_VARS="SESSIONS_BUCKET=$SESSIONS_BUCKET,LEARNERS_BUCKET=$LEARNERS_BUCKET,MOCK=${MOCK:-0}"
[ -n "$AUDIO_URL" ] && ENV_VARS="$ENV_VARS,AUDIO_URL=$AUDIO_URL"
[ -n "$VISUAL_URL" ] && ENV_VARS="$ENV_VARS,VISUAL_URL=$VISUAL_URL"
[ -n "$RAG_URL" ] && ENV_VARS="$ENV_VARS,RAG_URL=$RAG_URL"
echo "== deploy $SERVICE (mock=${MOCK:-0}; audio=${AUDIO_URL:-keep} visual=${VISUAL_URL:-keep} rag=${RAG_URL:-keep})"
# --concurrency 10: main.py runs at most RUNNING_PER_INSTANCE (8) analyses per instance, so short calls
# (GET /me, /health, history) still find a slot, and 8 is above Cloud Run's scale-out target (60% of 10): a
# second instance starts before the cap refuses anyone. Change both together.
gcloud run deploy "$SERVICE" --image "$IMAGE" --region "$REGION" --project "$PROJECT" \
  --service-account "api-service@$PROJECT.iam.gserviceaccount.com" \
  --allow-unauthenticated \
  --memory 1Gi --cpu 1 --concurrency 10 --min-instances 0 --max-instances "$MAX_INSTANCES" \
  --timeout 3600 \
  --update-env-vars "$ENV_VARS" \
  --add-cloudsql-instances "$SQL_INSTANCE" \
  --set-secrets "GAZE_USER_HASH_SALT=gaze-user-hash-salt:latest,DATABASE_URL=database-url:latest" \
  --quiet

URL=$(url_of "$SERVICE")
echo "== deployed: $URL"
curl -s "$URL/health"; echo
