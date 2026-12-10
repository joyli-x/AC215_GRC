#!/usr/bin/env bash
# Real 1 -> 3 -> 1 demonstration, keeping this test's saved answers across all three stages.
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${APP_URL:?}" "${SMOKE_VIDEO:?real speaking clip required}"
NAMESPACE="${NAMESPACE:-grc}"; EVIDENCE_DIR="${EVIDENCE_DIR:-/tmp/grc-scaling}"
mkdir -p "$EVIDENCE_DIR"
trap 'kubectl -n "$NAMESPACE" scale deployment/api-service --replicas=1 >/dev/null' EXIT
for stage in 1-up 3-up 1-down; do
  replicas="${stage%%-*}"
  echo "kubectl -n $NAMESPACE scale deployment/api-service --replicas=$replicas" | tee "$EVIDENCE_DIR/$stage-command.txt"
  kubectl -n "$NAMESPACE" scale deployment/api-service --replicas="$replicas"
  kubectl -n "$NAMESPACE" rollout status deployment/api-service --timeout=600s
  kubectl -n "$NAMESPACE" get pods -l app=api-service -o wide > "$EVIDENCE_DIR/$stage-pods.txt"
  python3 infra/k8s/smoke.py --base-url "$APP_URL" --video "$SMOKE_VIDEO" --state "$EVIDENCE_DIR/smoke-state.json" > "$EVIDENCE_DIR/$stage-requests.json"
done
