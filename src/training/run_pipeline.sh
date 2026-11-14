#!/usr/bin/env bash
# Build the training image (with gaze_tasks.py, gate.py and the configs), push it, and submit the
# gaze pipeline to Vertex AI Pipelines.
#
# Usage (from src/training/):
#   PROJECT=ac215-peter BUCKET=ac215-grc-ml REPO=grc ./run_pipeline.sh v5
#   ... DRY_RUN=1 ./run_pipeline.sh v5        # compile only: no build, no submit
#
# The argument is the inputs version: gs://$BUCKET/training/gaze/inputs/<version>/ must contain
# labels/*_gaze_labels.json and frames/<clip>/evaluate.parquet (see GAZE_RUNBOOK.md, section 4).
# Optional: REGION (us-central1), PIPELINE_SA (pipeline@$PROJECT.iam.gserviceaccount.com),
#           ALLOW_DIRTY=1 (build with uncommitted changes; the commit is tagged -dirty).
set -euo pipefail

INPUTS_VERSION="${1:?usage: ./run_pipeline.sh INPUTS_VERSION (e.g. v5)}"
: "${PROJECT:?set PROJECT}" "${BUCKET:?set BUCKET}" "${REPO:?set REPO}"
REGION="${REGION:-us-central1}"
PIPELINE_SA="${PIPELINE_SA:-pipeline@${PROJECT}.iam.gserviceaccount.com}"

COMMIT="$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
if [ -n "$(git status --porcelain -- . 2>/dev/null)" ]; then
  if [ -z "${ALLOW_DIRTY:-}" ] && [ -z "${DRY_RUN:-}" ]; then
    echo "Uncommitted changes in $(pwd). Commit first, or set ALLOW_DIRTY=1." >&2
    git status --short -- . >&2
    exit 1
  fi
  COMMIT="${COMMIT}-dirty"
fi
TAG="${COMMIT}-$(date +%Y%m%d-%H%M%S)"
IMAGE="${REGION}-docker.pkg.dev/${PROJECT}/${REPO}/grc-training:${TAG}"
PY=(uv run --with kfp --with google-cloud-aiplatform python gaze_pipeline.py
    --image "$IMAGE" --project "$PROJECT" --region "$REGION" --bucket "$BUCKET"
    --inputs-version "$INPUTS_VERSION" --service-account "$PIPELINE_SA" --git-commit "$COMMIT")

if [ -n "${DRY_RUN:-}" ]; then
  "${PY[@]}" --compile-only
  echo "DRY_RUN set: compiled gaze_pipeline.json, nothing built or submitted."
  exit 0
fi

gcloud storage ls "gs://${BUCKET}/training/gaze/inputs/${INPUTS_VERSION}/labels/" >/dev/null ||
  { echo "No inputs at gs://${BUCKET}/training/gaze/inputs/${INPUTS_VERSION}/ (see GAZE_RUNBOOK.md section 4)" >&2; exit 1; }

# amd64: Vertex AI runs Intel/AMD machines, even if this Mac is ARM
docker buildx build --platform linux/amd64 -t "${IMAGE}" --push .
"${PY[@]}" --submit
