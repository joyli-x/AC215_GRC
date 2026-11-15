#!/usr/bin/env bash
# Build and (re)deploy the visual service on Cloud Run. The real script is src/visual/deploy.sh
# (owner: visual); this wrapper only keeps the documented command working from the repo root and
# checks /health afterwards. Settings and options: see the header of src/visual/deploy.sh
# (SHADOW_MODEL=gs://... turns shadow mode on; a redeploy without it keeps the current one).
#   bash infra/deploy_visual.sh
set -euo pipefail
cd "$(dirname "$0")/.."
bash src/visual/deploy.sh                      # configuration is by environment variables only
[ -n "${DRY_RUN:-}" ] && exit 0
URL=$(gcloud run services describe "${SERVICE:-visual}" --region "${REGION:-us-central1}" --project "${PROJECT:-ac215-peter}" --format 'value(status.url)')
echo "== health: $URL/health"
curl -sf -H "Authorization: Bearer $(gcloud auth print-identity-token)" "$URL/health" || { echo "!! /health failed (HTTP error); check the service logs"; exit 1; }
echo
