#!/usr/bin/env bash
# One-time shared GCP setup (safe to re-run: every step skips what already exists).
# Run as the project owner:  bash infra/gcp_setup.sh
# Teammate access is a separate, explicit step:  GRANT_TEAM=1 bash infra/gcp_setup.sh
set -euo pipefail

PROJECT="${PROJECT:-ac215-peter}"
REGION="${REGION:-us-central1}"
AR_REPO="${AR_REPO:-grc}"                                   # images: $REGION-docker.pkg.dev/$PROJECT/$AR_REPO/<service>
SESSIONS_BUCKET="${SESSIONS_BUCKET:-ac215-grc-sessions}"   # gs://.../sessions/<session_id>/raw.webm + result.json
ML_BUCKET="${ML_BUCKET:-ac215-grc-ml}"                     # training data, models, pipeline root, published question bank
LEARNERS_BUCKET="${LEARNERS_BUCKET:-ac215-grc-learners}"   # practice memory (résumé, JD, rounds): api-service only
SQL_INSTANCE="${SQL_INSTANCE:-grc-pg}"                     # Cloud SQL Postgres: saved sessions and progress
BUDGET_USD="${BUDGET_USD:-40}"
# Teammates who may deploy services and submit Vertex AI jobs.
TEAM=(elizabethijiang@gmail.com ehzhang@berkeley.edu sicjoyli@gmail.com kefan_gu@g.harvard.edu ejiang@g.harvard.edu elainezhang@g.harvard.edu)

gcloud config set project "$PROJECT" >/dev/null

echo "== APIs"
gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
  aiplatform.googleapis.com logging.googleapis.com monitoring.googleapis.com secretmanager.googleapis.com \
  billingbudgets.googleapis.com iamcredentials.googleapis.com storage.googleapis.com sqladmin.googleapis.com

echo "== Artifact Registry: $AR_REPO ($REGION)"
gcloud artifacts repositories describe "$AR_REPO" --location "$REGION" >/dev/null 2>&1 ||
  gcloud artifacts repositories create "$AR_REPO" --location "$REGION" --repository-format docker \
    --description "AC215 GRC service and training images"

echo "== Buckets"
for b in "$SESSIONS_BUCKET" "$ML_BUCKET" "$LEARNERS_BUCKET"; do
  gcloud storage buckets describe "gs://$b" >/dev/null 2>&1 ||
    gcloud storage buckets create "gs://$b" --location "$REGION" --uniform-bucket-level-access
done

echo "== Service accounts (one per service, plus training and pipeline; ids must be 6-30 chars, so audio is audio-service)"
for sa in api-service audio-service visual interview-rag training pipeline; do
  gcloud iam service-accounts describe "$sa@$PROJECT.iam.gserviceaccount.com" >/dev/null 2>&1 ||
    gcloud iam service-accounts create "$sa" --display-name "$sa"
done
sa() { echo "serviceAccount:$1@$PROJECT.iam.gserviceaccount.com"; }
bucket_role() { gcloud storage buckets add-iam-policy-binding "gs://$1" --member "$2" --role "$3" >/dev/null; }
project_role() { gcloud projects add-iam-policy-binding "$PROJECT" --member "$1" --role "$2" --condition=None >/dev/null; }

echo "== Service-account roles"
# api-service: owns the sessions and learners buckets and calls the private services. It signs the
# direct-upload URLs with its own identity (IAM signBlob), so it may create tokens for itself.
bucket_role "$SESSIONS_BUCKET" "$(sa api-service)" roles/storage.objectAdmin
bucket_role "$LEARNERS_BUCKET" "$(sa api-service)" roles/storage.objectAdmin
gcloud iam service-accounts add-iam-policy-binding "api-service@$PROJECT.iam.gserviceaccount.com" \
  --member "$(sa api-service)" --role roles/iam.serviceAccountTokenCreator >/dev/null
project_role "$(sa api-service)" roles/run.invoker
# audio and visual: read the upload, write their outputs next to it.
for s in audio-service visual; do bucket_role "$SESSIONS_BUCKET" "$(sa $s)" roles/storage.objectAdmin; done
# interview-rag: Gemini on Vertex AI + the published question bank.
project_role "$(sa interview-rag)" roles/aiplatform.user
bucket_role "$ML_BUCKET" "$(sa interview-rag)" roles/storage.objectViewer
# training (Vertex AI custom jobs) and pipeline (Vertex AI Pipelines): data in, models out.
for s in training pipeline; do
  project_role "$(sa $s)" roles/aiplatform.user
  project_role "$(sa $s)" roles/artifactregistry.reader
  bucket_role "$ML_BUCKET" "$(sa $s)" roles/storage.objectAdmin
  bucket_role "$SESSIONS_BUCKET" "$(sa $s)" roles/storage.objectViewer
done
# every service writes logs
for s in api-service audio-service visual interview-rag training pipeline; do project_role "$(sa $s)" roles/logging.logWriter; done

echo "== Sessions bucket: browser uploads (CORS for the page's origins) and cleanup of abandoned ones"
# The page PUTs big answers straight to a signed URL (Cloud Run caps request bodies at 32 MiB). The page's
# URLs exist once the frontend is deployed, so deploy_frontend.sh runs this again after every deploy.
PROJECT="$PROJECT" REGION="$REGION" SESSIONS_BUCKET="$SESSIONS_BUCKET" bash "$(dirname "$0")/set_upload_cors.sh"
LIFECYCLE_FILE=$(mktemp)
# Staged uploads (uploads/...) are moved into a session when analyzed, and each answer's or calibration's video
# is deleted right after the analysis: anything left (a crashed instance) is removed after a day at most.
cat > "$LIFECYCLE_FILE" <<'JSON'
{"rule": [
  {"action": {"type": "Delete"}, "condition": {"age": 1, "matchesPrefix": ["uploads/"]}},
  {"action": {"type": "Delete"}, "condition": {"age": 1, "matchesPrefix": ["sessions/"],
                                               "matchesSuffix": [".webm", ".mp4", ".mov", ".mkv", ".avi"]}}
]}
JSON
gcloud storage buckets update "gs://$SESSIONS_BUCKET" --lifecycle-file "$LIFECYCLE_FILE" >/dev/null
rm -f "$LIFECYCLE_FILE"
# The page says deleted answers, résumés and videos are gone, and withdrawn training features are deleted
# (docs/gaze_training_data.md): no 7-day soft-delete copies of user data in any of the three buckets.
gcloud storage buckets update "gs://$SESSIONS_BUCKET" "gs://$LEARNERS_BUCKET" "gs://$ML_BUCKET" \
  --clear-soft-delete >/dev/null

echo "== Cloud SQL: $SQL_INSTANCE (Postgres 16, db-f1-micro, ~\$9/month) for saved sessions and progress"
if ! gcloud sql instances describe "$SQL_INSTANCE" >/dev/null 2>&1; then
  gcloud sql instances create "$SQL_INSTANCE" --database-version POSTGRES_16 --edition ENTERPRISE \
    --tier db-f1-micro --region "$REGION" --availability-type zonal --storage-type HDD --storage-size 10 \
    --no-storage-auto-increase --backup-start-time 08:00 --retained-backups-count 1
fi
# Like the buckets' soft delete: "Delete my history" removes rows, and backups would keep them. One daily backup
# (the fewest Cloud SQL allows) bounds that to about a day; point-in-time recovery stays off.
if [ "$(gcloud sql instances describe "$SQL_INSTANCE" \
      --format 'value(settings.backupConfiguration.backupRetentionSettings.retainedBackups)')" != 1 ]; then
  gcloud sql instances patch "$SQL_INSTANCE" --retained-backups-count 1 --quiet
fi
gcloud sql databases describe grc --instance "$SQL_INSTANCE" >/dev/null 2>&1 ||
  gcloud sql databases create grc --instance "$SQL_INSTANCE"
# The password exists only in the secret database-url. It is never a command-line argument: gcloud writes
# its arguments to its own log files, so it goes to the Cloud SQL Admin API in a request body (stdin).
# The owner's access token stays off curl's command line too (any local user can read the process list):
# curl reads the header through a pipe (see sql_user).
sql_user() {  # $1 = POST (create) or PUT (change password); password on stdin
  local url="https://sqladmin.googleapis.com/v1/projects/$PROJECT/instances/$SQL_INSTANCE/users" pw tok
  [ "$1" = PUT ] && url="$url?name=grc"
  pw=$(cat)
  if [ -z "$pw" ]; then echo "!! refusing to give the grc user an empty password" >&2; return 1; fi
  tok=$(gcloud auth print-access-token)
  # The token reaches curl through a pipe (process substitution): not on its command line, not in a file.
  printf '%s' "$pw" | python3 -c 'import json,sys; print(json.dumps({"name": "grc", "password": sys.stdin.read()}))' |
    curl -sSf -X "$1" -H @<(printf 'Authorization: Bearer %s\n' "$tok") -H "Content-Type: application/json" \
      --data-binary @- "$url" >/dev/null
}
has_user=$(gcloud sql users list --instance "$SQL_INSTANCE" --format 'value(name)' | grep -cx grc || true)
# The secret is the one source of the password, and every run makes the grc user match it:
# - only a secret that is really missing (NOT_FOUND) counts as missing; any other error (an expired token, a
#   quota) stops here, before anything changes;
# - a secret with no enabled version (a run stopped after creating it) gets a new password, stored first;
# - then the user is created, or set to the stored password, so a run stopped at any point is fixed by the next.
url_version=""
if ! describe=$(gcloud secrets describe database-url 2>&1); then
  grep -q NOT_FOUND <<<"$describe" || { echo "$describe" >&2; exit 1; }
  gcloud secrets create database-url --replication-policy automatic >/dev/null
else
  url_version=$(gcloud secrets versions list database-url --filter 'state=ENABLED' --limit 1 --format 'value(name)')
fi
if [ -z "$url_version" ]; then
  PW=$(openssl rand -hex 24)
  printf 'postgresql+psycopg://grc:%s@/grc?host=/cloudsql/%s:%s:%s' "$PW" "$PROJECT" "$REGION" "$SQL_INSTANCE" |
    gcloud secrets versions add database-url --data-file=- >/dev/null
  unset PW
fi
URL=$(gcloud secrets versions access latest --secret database-url)
if [[ ! "$URL" =~ ^[^:]+://grc:([^@]+)@ ]]; then
  echo "!! secret database-url holds no grc password: delete the secret and re-run this script" >&2; exit 1
fi
if [ "$has_user" = 0 ]; then printf '%s' "${BASH_REMATCH[1]}" | sql_user POST
else printf '%s' "${BASH_REMATCH[1]}" | sql_user PUT; fi
unset URL
gcloud secrets add-iam-policy-binding database-url --member "$(sa api-service)" --role roles/secretmanager.secretAccessor >/dev/null
project_role "$(sa api-service)" roles/cloudsql.client

echo "== Secret: W&B API key (value added by the owner once: see infra/README.md)"
gcloud secrets describe wandb-api-key >/dev/null 2>&1 ||
  gcloud secrets create wandb-api-key --replication-policy automatic
# training and pipeline read this secret only: not database-url, not the pseudonymous-id salt.
for s in training pipeline; do
  gcloud secrets add-iam-policy-binding wandb-api-key --member "$(sa $s)" \
    --role roles/secretmanager.secretAccessor >/dev/null
  gcloud projects remove-iam-policy-binding "$PROJECT" --member "$(sa $s)" \
    --role roles/secretmanager.secretAccessor --condition=None >/dev/null 2>&1 || true   # older setups
done

echo "== Secret: salt for the pseudonymous user id in consent.json (docs/gaze_training_data.md)"
# As database-url: only NOT_FOUND counts as missing, and a secret with no enabled version (a run stopped after
# creating it) gets one, so the next run repairs it. Never a second version while one is enabled: a new salt
# would cut every browser off from its history and consents.
salt_version=""
if ! describe=$(gcloud secrets describe gaze-user-hash-salt 2>&1); then
  grep -q NOT_FOUND <<<"$describe" || { echo "$describe" >&2; exit 1; }
  gcloud secrets create gaze-user-hash-salt --replication-policy automatic >/dev/null
else
  salt_version=$(gcloud secrets versions list gaze-user-hash-salt --filter 'state=ENABLED' --limit 1 --format 'value(name)')
fi
if [ -z "$salt_version" ]; then
  openssl rand -hex 32 | tr -d '\n' | gcloud secrets versions add gaze-user-hash-salt --data-file=- >/dev/null
fi
gcloud secrets add-iam-policy-binding gaze-user-hash-salt --member "$(sa api-service)" --role roles/secretmanager.secretAccessor >/dev/null

if [[ "${GRANT_TEAM:-0}" == "1" ]]; then
  echo "== Teammates"
  for u in "${TEAM[@]}"; do
    for r in roles/editor roles/iam.serviceAccountUser roles/run.admin roles/secretmanager.secretAccessor; do
      project_role "user:$u" "$r"
    done
  done
else
  echo "== Teammates: skipped (run with GRANT_TEAM=1 to grant ${TEAM[*]})"
fi

echo "== Budget alert ($BUDGET_USD USD, 50/90/100%)"
BA=$(gcloud billing projects describe "$PROJECT" --format 'value(billingAccountName)')
if grep -qx "ac215-grc" < <(gcloud billing budgets list --billing-account "$BA" --format 'value(displayName)' 2>/dev/null); then
  echo "budget exists"
else
  gcloud billing budgets create --billing-account "$BA" --display-name ac215-grc \
    --budget-amount "${BUDGET_USD}USD" \
    --filter-projects "projects/$(gcloud projects describe "$PROJECT" --format 'value(projectNumber)')" \
    --threshold-rule percent=0.5 --threshold-rule percent=0.9 --threshold-rule percent=1.0 ||
    echo "!! budget not created (needs billing-account permission); set it in the console"
fi

echo "== Done"
echo "images:   $REGION-docker.pkg.dev/$PROJECT/$AR_REPO/<service>:<tag>"
echo "sessions: gs://$SESSIONS_BUCKET    ml: gs://$ML_BUCKET    learners: gs://$LEARNERS_BUCKET"
echo "history:  Cloud SQL $PROJECT:$REGION:$SQL_INSTANCE (DATABASE_URL in secret database-url)"
