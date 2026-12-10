#!/usr/bin/env bash
# Publish code-version tags, but deploy by the resulting immutable content digests.
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${PROJECT:?}" "${TAG:?}" "${IMAGES_JSON:?output mapping path required}"
if [ -n "$(git status --porcelain -- .)" ] || [ "$(git rev-parse HEAD)" != "$TAG" ]; then
  echo "Commit changes first and build the tested HEAD SHA; refusing to mislabel a dirty/different checkout." >&2
  exit 1
fi
REGION="${REGION:-us-central1}"; REPOSITORY="${REPOSITORY:-grc}"
BUILD_METADATA=$(mktemp -d)
export BUILD_METADATA PROJECT REGION REPOSITORY IMAGES_JSON
for service in frontend api-service audio visual interview-rag; do
  docker buildx build --platform linux/amd64 --push --build-arg "SOURCE_COMMIT=$TAG" \
    --metadata-file "$BUILD_METADATA/$service.json" \
    -t "${REGION}-docker.pkg.dev/${PROJECT}/${REPOSITORY}/${service}:${TAG}" "src/$service"
done
python3 - <<'PY'
import json, os
from pathlib import Path
mapping = {}
for path in Path(os.environ['BUILD_METADATA']).glob('*.json'):
    digest = json.loads(path.read_text())['containerimage.digest']
    mapping[path.stem] = f"{os.environ['REGION']}-docker.pkg.dev/{os.environ['PROJECT']}/{os.environ['REPOSITORY']}/{path.stem}@{digest}"
Path(os.environ['IMAGES_JSON']).write_text(json.dumps(mapping, indent=2))
PY
