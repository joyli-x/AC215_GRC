#!/usr/bin/env bash
# Images must already be published at TAG. Preserves the currently deployed model during code releases.
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${PROJECT:?set PROJECT}" "${TAG:?set tested commit SHA}" "${APP_URL:?set APP_URL}" "${SMOKE_VIDEO:?set a real speaking clip}" "${IMAGES_JSON:?run build.sh first}"
REGION="${REGION:-us-central1}"; REPOSITORY="${REPOSITORY:-grc}"; NAMESPACE="${NAMESPACE:-grc}"
EVIDENCE_DIR="${EVIDENCE_DIR:-/tmp/grc-deploy-${TAG}}"
mkdir -p "$EVIDENCE_DIR"
# The smoke test's state holds its test identity's cookie: kept out of the uploaded evidence.
SMOKE_STATE="$(mktemp -d)/smoke-state.json"
kubectl create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NAMESPACE" get secret grc-database grc-secrets >/dev/null
kubectl -n "$NAMESPACE" create configmap "grc-schemas-${TAG:0:12}" --from-file=templates/ --dry-run=client -o yaml | kubectl apply -f -
MODEL_MANIFEST="${MODEL_MANIFEST:-$(kubectl -n "$NAMESPACE" get deploy visual -o 'jsonpath={.spec.template.spec.containers[0].env[?(@.name=="GAZE_MODEL_MANIFEST")].value}' 2>/dev/null || true)}"
RELEASE_ID="$(kubectl -n "$NAMESPACE" get deploy visual -o 'go-template={{index .spec.template.metadata.annotations "grc/model-release"}}' 2>/dev/null || true)"
EXISTING=()
for name in frontend api-service audio visual interview-rag; do
  if revision=$(kubectl -n "$NAMESPACE" get deploy "$name" -o 'go-template={{index .metadata.annotations "deployment.kubernetes.io/revision"}}' 2>/dev/null); then EXISTING+=("$name:$revision"); fi
done
rollback() {
  local status=$?
  trap - ERR
  kubectl -n "$NAMESPACE" get pods -o wide > "$EVIDENCE_DIR/pods-on-failure.txt" || true
  kubectl -n "$NAMESPACE" logs -l app=visual --tail=100 > "$EVIDENCE_DIR/visual-on-failure.log" || true
  # ${EXISTING[@]+...}: empty on a first deploy, which bash 3.2 (macOS) calls unbound under set -u
  for previous in ${EXISTING[@]+"${EXISTING[@]}"}; do kubectl -n "$NAMESPACE" rollout undo "deployment/${previous%%:*}" --to-revision="${previous##*:}" || true; done
  exit "$status"
}
trap rollback ERR
python3 infra/k8s/render.py --project "$PROJECT" --region "$REGION" --repository "$REPOSITORY" --tag "$TAG" \
  --namespace "$NAMESPACE" --domain "${APP_DOMAIN:-}" --model-manifest "$MODEL_MANIFEST" --release-id "$RELEASE_ID" \
  --images-json "$IMAGES_JSON" > "$EVIDENCE_DIR/manifests.json"
# A Job is immutable: deploying the same commit again (a retried run) replaces this version's loader; it is idempotent.
kubectl -n "$NAMESPACE" delete job "question-bank-${TAG:0:20}" --ignore-not-found --wait=true
kubectl apply -f "$EVIDENCE_DIR/manifests.json"
kubectl -n "$NAMESPACE" rollout status statefulset/postgres --timeout=600s
kubectl -n "$NAMESPACE" rollout status statefulset/chromadb --timeout=600s
kubectl -n "$NAMESPACE" wait --for=condition=complete "job/question-bank-${TAG:0:20}" --timeout=600s
for name in audio visual interview-rag api-service frontend; do
  kubectl -n "$NAMESPACE" rollout status "deployment/$name" --timeout=1200s
done
curl --fail --silent --show-error --retry 30 --retry-delay 20 --retry-all-errors \
  --connect-timeout 10 --max-time 30 "$APP_URL/api/live" >/dev/null
python3 infra/k8s/smoke.py --base-url "$APP_URL" --video "$SMOKE_VIDEO" --state "$SMOKE_STATE" > "$EVIDENCE_DIR/smoke.json"
kubectl -n "$NAMESPACE" get deployments,pods,services -o wide > "$EVIDENCE_DIR/resources.txt"
trap - ERR
echo "Deployed and verified $TAG. Evidence: $EVIDENCE_DIR"
