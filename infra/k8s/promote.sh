#!/usr/bin/env bash
# Called only after verification of THIS run's release.json. A readiness or inference failure rolls back.
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${MODEL_MANIFEST:?immutable release URI required}" "${RELEASE_ID:?run ID required}" "${APP_URL:?}" "${SMOKE_VIDEO:?}"
NAMESPACE="${NAMESPACE:-grc}"
EVIDENCE_DIR="${EVIDENCE_DIR:-/tmp/grc-model-${RELEASE_ID}}"
mkdir -p "$EVIDENCE_DIR"
# The smoke test's state holds its test identity's cookie: kept out of the uploaded evidence.
SMOKE_STATE="$(mktemp -d)/smoke-state.json"
PREVIOUS=$(kubectl -n "$NAMESPACE" get deploy visual -o 'go-template={{index .metadata.annotations "deployment.kubernetes.io/revision"}}')
rollback() {
  local code=$?
  trap - ERR
  kubectl -n "$NAMESPACE" logs -l app=visual --tail=100 > "$EVIDENCE_DIR/visual-on-failure.log" || true
  kubectl -n "$NAMESPACE" rollout undo deployment/visual --to-revision="$PREVIOUS"
  kubectl -n "$NAMESPACE" rollout status deployment/visual --timeout=1200s || true
  exit "$code"
}
trap rollback ERR
# One patch = one rollout; avoid separately updating env and annotations.
PATCH="$(python3 -c 'import json,os; print(json.dumps({"spec":{"template":{"metadata":{"annotations":{"grc/model-release":os.environ["RELEASE_ID"]}},"spec":{"containers":[{"name":"visual","env":[{"name":"GAZE_SERVING_MODE","value":"model"},{"name":"GAZE_MODEL_MANIFEST","value":os.environ["MODEL_MANIFEST"]}]}]}}}}))')"
kubectl -n "$NAMESPACE" patch deployment visual --type=strategic -p "$PATCH"
kubectl -n "$NAMESPACE" rollout status deployment/visual --timeout=1200s
python3 infra/k8s/smoke.py --base-url "$APP_URL" --video "$SMOKE_VIDEO" --state "$SMOKE_STATE" \
  --expected-model "$RELEASE_ID" > "$EVIDENCE_DIR/smoke.json"
kubectl -n "$NAMESPACE" logs -l app=visual --tail=100 > "$EVIDENCE_DIR/visual.log"
trap - ERR
