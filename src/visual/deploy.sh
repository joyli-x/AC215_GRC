#!/usr/bin/env bash
# Build the visual service with Cloud Build and deploy (or redeploy) it to Cloud Run.
#
# Usage (from src/visual/):
#   ./deploy.sh
#   SHADOW_MODEL=gs://ac215-grc-ml/training/gaze/registry/CANDIDATE.json ./deploy.sh
#   INVOKERS="user:tf@harvard.edu,user:other@harvard.edu" ./deploy.sh
#   DRY_RUN=1 ./deploy.sh                 # print the commands, run nothing
#
# Optional settings (defaults match infra/gcp_setup.sh):
#   PROJECT (ac215-peter), REGION (us-central1), REPO (grc), SERVICE (visual),
#   SA (visual@$PROJECT.iam.gserviceaccount.com), CALLER_SA (api-service@...: allowed to call it),
#   ML_BUCKET (ac215-grc-ml: where shadow models live), MEMORY (4Gi), CPU (2),
#   SHADOW_MODEL (gs:// CANDIDATE.json or run folder = turn shadow mode on with that model;
#                 off = turn it off; unset = keep whatever the service has now),
#   INVOKERS (extra comma-separated members allowed to call it, e.g. the TF: user:tf@harvard.edu).
set -euo pipefail
cd "$(dirname "$0")"

PROJECT="${PROJECT:-ac215-peter}"
REGION="${REGION:-us-central1}"
REPO="${REPO:-grc}"
SERVICE="${SERVICE:-visual}"
SA="${SA:-visual@${PROJECT}.iam.gserviceaccount.com}"
CALLER_SA="${CALLER_SA:-api-service@${PROJECT}.iam.gserviceaccount.com}"
ML_BUCKET="${ML_BUCKET:-ac215-grc-ml}"
MEMORY="${MEMORY:-4Gi}"
CPU="${CPU:-2}"
COMMIT="$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
[ -n "$(git status --porcelain -- . 2>/dev/null)" ] && COMMIT="${COMMIT}-dirty"
TAG="${COMMIT}-$(date +%Y%m%d-%H%M%S)"
IMAGE="${REGION}-docker.pkg.dev/${PROJECT}/${REPO}/${SERVICE}:${TAG}"

ENV_VARS="GIT_COMMIT=${COMMIT}"
ENV_FLAGS=(--update-env-vars "${ENV_VARS}")
case "${SHADOW_MODEL:-}" in
  "")  ;;                                                     # keep the current GAZE_SHADOW_MODEL (if any)
  off) ENV_FLAGS+=(--remove-env-vars GAZE_SHADOW_MODEL) ;;    # shadow mode off
  *)   ENV_VARS="${ENV_VARS},GAZE_SHADOW_MODEL=${SHADOW_MODEL}"; ENV_FLAGS=(--update-env-vars "${ENV_VARS}") ;;
esac

run() { echo "+ $*" >&2; [ -n "${DRY_RUN:-}" ] || "$@"; }

echo "== build ${IMAGE}"
run gcloud builds submit . --tag "${IMAGE}" --project "${PROJECT}" --quiet

if [ -n "${SHADOW_MODEL:-}" ] && [ "${SHADOW_MODEL}" != "off" ]; then
  # before deploying: the new container loads the shadow model from the ML bucket at startup
  echo "== shadow model access"
  run gcloud storage buckets add-iam-policy-binding "gs://${ML_BUCKET}" \
    --member "serviceAccount:${SA}" --role roles/storage.objectViewer --quiet >/dev/null
fi

echo "== deploy ${SERVICE}"
# concurrency 1: one video per instance (MediaPipe uses the CPUs; temp files count against memory)
# timeout 900: long answers take 1-2x their length to analyze on CPU
# no-allow-unauthenticated: only api-service (and anyone in INVOKERS) may call it
run gcloud run deploy "${SERVICE}" --image "${IMAGE}" --region "${REGION}" --project "${PROJECT}" \
  --service-account "${SA}" --no-allow-unauthenticated \
  --cpu "${CPU}" --memory "${MEMORY}" --cpu-boost --concurrency 1 --timeout 900 \
  --min-instances 0 --max-instances 3 \
  "${ENV_FLAGS[@]}" --quiet
# update-env-vars (not set-env-vars): a redeploy keeps settings it doesn't mention, so shadow mode is
# not switched off by accident; SHADOW_MODEL=off removes GAZE_SHADOW_MODEL explicitly.

echo "== permissions"
run gcloud run services add-iam-policy-binding "${SERVICE}" --region "${REGION}" --project "${PROJECT}" \
  --member "serviceAccount:${CALLER_SA}" --role roles/run.invoker --quiet >/dev/null
if [ -n "${INVOKERS:-}" ]; then
  IFS=',' read -ra MEMBERS <<< "${INVOKERS}"
  for m in "${MEMBERS[@]}"; do
    run gcloud run services add-iam-policy-binding "${SERVICE}" --region "${REGION}" --project "${PROJECT}" \
      --member "${m}" --role roles/run.invoker --quiet >/dev/null
  done
fi

[ -n "${DRY_RUN:-}" ] && { echo "DRY_RUN set: nothing was run."; exit 0; }
URL="$(gcloud run services describe "${SERVICE}" --region "${REGION}" --project "${PROJECT}" --format 'value(status.url)')"
cat <<EOF

Deployed ${SERVICE}: ${URL}   (image ${IMAGE})

Test it (needs roles/run.invoker; you have it if you're in INVOKERS or a project owner):
  TOKEN=\$(gcloud auth print-identity-token)
  curl -H "Authorization: Bearer \$TOKEN" ${URL}/health
  curl -X POST ${URL}/analyze -H "Authorization: Bearer \$TOKEN" -H "Content-Type: application/json" \\
    -d '{"session_id":"demo1","media_uri":"gs://ac215-grc-sessions/sessions/demo1/raw.mp4"}'

Logs:
  gcloud logging read 'resource.labels.service_name="${SERVICE}"' --project ${PROJECT} --limit 50 --format json
EOF
