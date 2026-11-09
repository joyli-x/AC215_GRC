#!/usr/bin/env bash
# Build and deploy only interview-rag; shared resources follow ms3-platform/infra.
set -euo pipefail
cd "$(dirname "$0")"
PROJECT="${PROJECT:-ac215-peter}"
REGION="${REGION:-us-central1}"
ML_BUCKET="${ML_BUCKET:-ac215-grc-ml}"
SERVICE="${SERVICE:-interview-rag}"
COMMIT=$(git rev-parse HEAD)
TAG="${TAG:-${COMMIT:0:12}-$(date -u +%Y%m%d%H%M%S)}"
IMAGE="$REGION-docker.pkg.dev/$PROJECT/grc/$SERVICE:$TAG"
BANK_SHA=$(shasum -a 256 data/questions-v2.json.gz | cut -d ' ' -f 1)
BANK_URI="gs://$ML_BUCKET/question-bank/questions-v2/$BANK_SHA/questions-v2.json.gz"
GENERATION_MODEL="${GENERATION_MODEL:-gemini-2.5-flash}"
EMBEDDING_MODEL="${EMBEDDING_MODEL:-gemini-embedding-001}"

# Fail before writing if shared infrastructure/service accounts have not been set up.
gcloud iam service-accounts describe "interview-rag@$PROJECT.iam.gserviceaccount.com" --project "$PROJECT" >/dev/null
gcloud storage cp data/questions-v2.json.gz "$BANK_URI" --project "$PROJECT"
gcloud builds submit . --config cloudbuild.yaml --project "$PROJECT" \
  --substitutions="_SOURCE_COMMIT=$COMMIT,_IMAGE=$IMAGE" --quiet
gcloud run deploy "$SERVICE" --image "$IMAGE" --project "$PROJECT" --region "$REGION" \
  --service-account "interview-rag@$PROJECT.iam.gserviceaccount.com" --no-allow-unauthenticated \
  --memory 1Gi --cpu 1 --concurrency 4 --min-instances 0 --max-instances 3 --timeout 300 \
  --set-env-vars="GOOGLE_CLOUD_PROJECT=$PROJECT,GOOGLE_CLOUD_LOCATION=global,QUESTION_BANK_URI=$BANK_URI,GENERATION_MODEL=$GENERATION_MODEL,EMBEDDING_MODEL=$EMBEDDING_MODEL,EMBEDDING_DIMENSION=768,SOURCE_COMMIT=$COMMIT" \
  --quiet
gcloud run services add-iam-policy-binding "$SERVICE" --project "$PROJECT" --region "$REGION" \
  --member="serviceAccount:api-service@$PROJECT.iam.gserviceaccount.com" --role=roles/run.invoker --quiet
gcloud run services describe "$SERVICE" --project "$PROJECT" --region "$REGION" \
  --format='yaml(status.url,status.latestReadyRevisionName)'
echo "Built image: $IMAGE"
echo "Resolve its sha256 digest in Artifact Registry and use that immutable image with vertex_pipeline.py."
echo "Set api-service RAG_URL to the service URL above and redeploy api-service in real mode (MOCK=0)."
