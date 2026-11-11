#!/usr/bin/env bash
# Build the audio image with Cloud Build and deploy it to Cloud Run.
#
# Run from the REPO ROOT:
#   PROJECT=my-project REGION=us-east1 REPO=my-repo SA=audio-sa@my-project.iam.gserviceaccount.com \
#     bash src/audio/deploy.sh
#
# Redeploy = run it again (the image tag is the current git commit).
# Optional: INVOKER_SA=api-service-sa@... lets that service account call audio.
set -euo pipefail

PROJECT="${PROJECT:?set PROJECT (GCP project id)}"
REGION="${REGION:?set REGION (e.g. us-east1)}"
REPO="${REPO:?set REPO (Artifact Registry repo name)}"
SA="${SA:?set SA (audio service account email)}"
SERVICE="${SERVICE:-audio-service}"
MEMORY="${MEMORY:-4Gi}"
CPU="${CPU:-2}"
TAG="${TAG:-$(git rev-parse --short HEAD)}"
IMAGE="${REGION}-docker.pkg.dev/${PROJECT}/${REPO}/audio:${TAG}"

# The schema lives outside src/audio (the build folder), so copy it in first.
# s6_assemble validates every output against it, so the image must contain it.
mkdir -p src/audio/templates
cp templates/01_audio_features.schema.json src/audio/templates/

echo "Building ${IMAGE} ..."
gcloud builds submit src/audio --project "${PROJECT}" --tag "${IMAGE}" --timeout=30m

echo "Deploying ${SERVICE} ..."
gcloud run deploy "${SERVICE}" \
  --project "${PROJECT}" --region "${REGION}" \
  --image "${IMAGE}" \
  --service-account "${SA}" \
  --memory "${MEMORY}" --cpu "${CPU}" \
  --concurrency 1 --timeout 900 --min-instances 0 \
  --no-allow-unauthenticated

if [[ -n "${INVOKER_SA:-}" ]]; then
  gcloud run services add-iam-policy-binding "${SERVICE}" \
    --project "${PROJECT}" --region "${REGION}" \
    --member "serviceAccount:${INVOKER_SA}" --role roles/run.invoker
fi

URL="$(gcloud run services describe "${SERVICE}" --project "${PROJECT}" --region "${REGION}" --format='value(status.url)')"
echo "Deployed: ${URL}"
echo "Test:  curl -H \"Authorization: Bearer \$(gcloud auth print-identity-token)\" ${URL}/health"