#!/usr/bin/env bash
# Real 1 -> 3 -> 1 demonstration, keeping this test's saved answers across all three stages.
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${APP_URL:?}" "${SMOKE_VIDEO:?real speaking clip required}"
NAMESPACE="${NAMESPACE:-grc}"; EVIDENCE_DIR="${EVIDENCE_DIR:-/tmp/grc-scaling}"
mkdir -p "$EVIDENCE_DIR"
# One test identity across the three stages. Its state holds that identity's cookie: private, outside the evidence.
SMOKE_STATE="${SMOKE_STATE:-$(mktemp -d)/smoke-state.json}"
trap 'kubectl -n "$NAMESPACE" scale deployment/api-service --replicas=1 >/dev/null' EXIT
for stage in 1-up 3-up 1-down; do
  replicas="${stage%%-*}"
  echo "kubectl -n $NAMESPACE scale deployment/api-service --replicas=$replicas" | tee "$EVIDENCE_DIR/$stage-command.txt"
  kubectl -n "$NAMESPACE" scale deployment/api-service --replicas="$replicas"
  kubectl -n "$NAMESPACE" rollout status deployment/api-service --timeout=600s
  kubectl -n "$NAMESPACE" get pods -l app=api-service -o wide > "$EVIDENCE_DIR/$stage-pods.txt"
  python3 infra/k8s/smoke.py --base-url "$APP_URL" --video "$SMOKE_VIDEO" --state "$SMOKE_STATE" > "$EVIDENCE_DIR/$stage-requests.json"
done
