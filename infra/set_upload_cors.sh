#!/usr/bin/env bash
# Let the page PUT big answers straight to the sessions bucket (Cloud Run caps request bodies at 32 MiB):
# CORS allows PUT from every URL the frontend service answers on. Run by gcp_setup.sh and, because those
# URLs exist only once the frontend is deployed, by deploy_frontend.sh after each deploy.
#   bash infra/set_upload_cors.sh            # the deployed frontend service's URLs, added to those already allowed
#   FRONTEND_SERVICE=frontend-staging bash infra/set_upload_cors.sh   # another Cloud Run frontend (deploy_frontend.sh's SERVICE)
#   EXTRA_ORIGINS="https://app.example.org" bash infra/set_upload_cors.sh   # also another frontend (GKE, infra/k8s)
#   FRONTEND_ORIGINS="https://a https://b" bash infra/set_upload_cors.sh    # exactly these, replacing the rest
# Without FRONTEND_ORIGINS, origins already allowed stay: a Cloud Run deploy never drops the GKE app's origin.
set -euo pipefail

PROJECT="${PROJECT:-ac215-peter}"
REGION="${REGION:-us-central1}"
SESSIONS_BUCKET="${SESSIONS_BUCKET:-ac215-grc-sessions}"

# Reading needs only viewer access; changing needs storage admin, which CD's deploy account doesn't have. The URLs
# rarely change, so a deploy normally finds them already allowed and changes nothing.
if ! current=$(gcloud storage buckets describe "gs://$SESSIONS_BUCKET" --project "$PROJECT" --format 'json(cors_config)' 2>/dev/null); then
  if [ -z "${FRONTEND_ORIGINS:-}" ]; then   # unknown is not empty: writing now would drop origins already allowed
    echo "!! couldn't read CORS on gs://$SESSIONS_BUCKET: left unchanged. Check access, then run: bash infra/set_upload_cors.sh" >&2
    exit 0
  fi
  current='{}'                              # FRONTEND_ORIGINS replaces whatever is there anyway
fi
if [ -z "${FRONTEND_ORIGINS:-}" ]; then
  # Cloud Run gives a service two URLs (project-number and hash forms); the annotation lists both.
  urls=$(gcloud run services describe "${FRONTEND_SERVICE:-frontend}" --region "$REGION" --project "$PROJECT" \
    --format 'value(metadata.annotations."run.googleapis.com/urls")' 2>/dev/null || true)
  FRONTEND_ORIGINS=$(python3 - "$urls" "$current" "${EXTRA_ORIGINS:-}" <<'PY'
import json, sys
run = json.loads(sys.argv[1] or "[]")
if not run and not sys.argv[3].split():
    sys.exit(0)                        # nothing deployed and nothing asked for: leave the bucket alone
have = (json.loads(sys.argv[2] or "{}") or {}).get("cors_config") or []
kept = [o for r in have if "PUT" in r.get("method", []) for o in r.get("origin", [])]
print(" ".join(sorted(set(run + kept + sys.argv[3].split()))))
PY
)
fi
if [ -z "$FRONTEND_ORIGINS" ]; then
  echo "!! frontend isn't deployed yet: CORS unchanged. Run this again after infra/deploy_frontend.sh." >&2
  exit 0
fi

CORS_FILE=$(mktemp)
# shellcheck disable=SC2086  # one origin per word
python3 - "$CORS_FILE" $FRONTEND_ORIGINS <<'PY'
import json, sys
json.dump([{"origin": sorted(set(sys.argv[2:])), "method": ["PUT"], "responseHeader": ["Content-Type", "x-goog-content-length-range"],
            "maxAgeSeconds": 3600}], open(sys.argv[1], "w"))
PY
if python3 - "$CORS_FILE" "$current" <<'PY'
import json, sys
wanted = json.load(open(sys.argv[1]))
have = (json.loads(sys.argv[2] or "{}") or {}).get("cors_config") or []
same = lambda a, b: [{**r, "origin": sorted(r.get("origin", []))} for r in a] == [{**r, "origin": sorted(r.get("origin", []))} for r in b]
sys.exit(0 if same(wanted, have) else 1)
PY
then
  echo "== upload CORS for gs://$SESSIONS_BUCKET already allows: $FRONTEND_ORIGINS"
elif gcloud storage buckets update "gs://$SESSIONS_BUCKET" --project "$PROJECT" --cors-file "$CORS_FILE" >/dev/null; then
  echo "== upload CORS for gs://$SESSIONS_BUCKET: $FRONTEND_ORIGINS"
else
  echo "!! couldn't update CORS on gs://$SESSIONS_BUCKET (needs storage admin): videos over 30 MB can't be uploaded" \
       "from a new frontend URL until the project owner runs: bash infra/set_upload_cors.sh" >&2
fi
rm -f "$CORS_FILE"
