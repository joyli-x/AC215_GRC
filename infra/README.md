# Cloud setup (Milestone 3)

For the Kubernetes target and automated code/model release workflows, see [MS5](../docs/MS5.md)
and `infra/k8s/`. The Cloud Run instructions below remain available as the earlier deployment target.

Everything the team shares on GCP, created once by `gcp_setup.sh`, and the deploy script for api-service.
Each service owner keeps their own deploy script next to their service and follows the names below.

## Names (decided Nov 5)

| Item | Value |
|---|---|
| GCP project | `ac215-peter` (education billing, $50 credit; budget alert at $40) |
| Region | `us-central1` (Gemini stays at location `global`) |
| Artifact Registry | `us-central1-docker.pkg.dev/ac215-peter/grc/<service>:<git-sha>` |
| Sessions bucket | `gs://ac215-grc-sessions/sessions/<session_id>/` holds `result.json`, `owner.json` and outputs; the video (`raw-<id>.<ext>`) is deleted after analysis. Direct uploads wait in `uploads/` (deleted by `/analyze`, or by a 1-day lifecycle rule; each is analyzed once, marked by `<upload>.taken`; the gateway refuses an upload older than 6 hours, so one the signed URL put back can't outlive its marker). A second lifecycle rule deletes any video left under `sessions/` after a day. `consents/<user_hash>/<session_id>` indexes consent records for withdrawal. CORS allows PUT from both frontend URLs (`infra/set_upload_cors.sh`, run by `gcp_setup.sh` and after every `deploy_frontend.sh`). Soft delete is off for this bucket and the learners bucket: deleted user data is gone, not kept 7 days. |
| Learners bucket | `gs://ac215-grc-learners/learners/<key>/memory.json`: practice memory (résumé, job description, rounds); only api-service can read it |
| History database | Cloud SQL Postgres `grc-pg` (db `grc`, table `practice_sessions`); its URL is the secret `database-url`, attached with `--add-cloudsql-instances`. One daily backup is kept (the fewest Cloud SQL allows), so rows removed by "Delete my history" can stay in a backup for about a day; point-in-time recovery is off. |
| ML bucket | `gs://ac215-grc-ml/` — `data/` (training tables), `models/<name>/<version>/`, `pipelines/` (pipeline root), `question-bank/<version>/` |
| Cloud Run services | `api-service` (public), `audio`, `visual`, `interview-rag` (private: only api-service may call them). Note the audio **service** is `audio`; its service **account** is `audio-service@` (account ids need 6+ characters). |
| Service accounts | `api-service@`, `audio-service@` (ids need 6+ chars), `visual@`, `interview-rag@`, plus `training@` (Vertex AI custom jobs) and `pipeline@` (Vertex AI Pipelines), all `…@ac215-peter.iam.gserviceaccount.com` |
| Secrets | `wandb-api-key` (training), `gaze-user-hash-salt` (api-service, see `docs/gaze_training_data.md`; created with a random value by `gcp_setup.sh`), `database-url` (api-service; created with the Cloud SQL user by `gcp_setup.sh`) |
| W&B | team (entity) `benzyl` (Yide's academic org; the plan allows one team), projects `grc-audio` (audio experiments) and `grc-training` (training, gaze pipeline) → `wandb.init(entity="benzyl", project="grc-training")`; API key in Secret Manager `wandb-api-key` |
| Access | `frontend` and `api-service` are public (anyone with the URL); the other three accept only identity tokens from api-service |

Service-account roles (see the script for the exact bindings): api-service reads/writes the sessions
bucket and may invoke Cloud Run services; audio and visual read/write the sessions bucket; interview-rag
uses Vertex AI and reads the ML bucket; training and pipeline use Vertex AI, read images, read the
W&B secret and read/write the ML bucket. All of them write logs.

## Create everything (owner, once)

```bash
bash infra/gcp_setup.sh                 # APIs, Artifact Registry, buckets, service accounts, roles, secret, budget
GRANT_TEAM=1 bash infra/gcp_setup.sh    # also gives the teammates listed in the script editor + deploy rights
printf '%s' "$WANDB_API_KEY" | gcloud secrets versions add wandb-api-key --data-file=-   # W&B key, once
```

The script is idempotent: re-run it after adding a teammate or a bucket. Re-running also repairs a run
that stopped halfway: a `database-url` secret with no enabled version gets a new password, stored in the
secret first, and every run then sets the `grc` user's password to the one the secret holds. A
`gaze-user-hash-salt` secret with no enabled version gets a random value; one that has a value is never
given another, since a new salt would cut every browser off from its history and consents. Only a
secret that doesn't exist counts as missing; any other error reading it stops the script before anything
changes. The database password and the owner's access token never appear on a command line.

## Deploy api-service and the frontend

```bash
bash infra/deploy_api_service.sh             # builds with Cloud Build, deploys, prints the URL and /health
MOCK=1 bash infra/deploy_api_service.sh      # demo mode: no other service needed
bash infra/deploy_frontend.sh                # the page (nginx), which proxies /api to api-service
```

Redeploy = run it again (the image tag is the git commit, with `-dirty` when the service folder has
uncommitted changes). The other services' URLs are read from Cloud Run by name (`audio`, `visual`,
`interview-rag`); pass `AUDIO_URL=…` etc. to override. Pushes to `main` can deploy both automatically
once the one-time setup in [`docs/CD.md`](../docs/CD.md) is done.

## How a service becomes private, and how api-service calls it

```bash
gcloud run deploy audio ... --no-allow-unauthenticated --service-account audio-service@ac215-peter.iam.gserviceaccount.com
gcloud run services add-iam-policy-binding audio --region us-central1 \
  --member serviceAccount:api-service@ac215-peter.iam.gserviceaccount.com --role roles/run.invoker
```

api-service attaches an identity token for its own service account to every `https://` call
(`auth_headers()` in `src/api-service/main.py`); `http://` addresses (docker compose) get none.
To call a private service yourself:

```bash
curl -H "Authorization: Bearer $(gcloud auth print-identity-token)" https://audio-xxxx-uc.a.run.app/health
```

## Logs

Every service prints one JSON line per stage with the same fields:
`session_id, service, stage, duration_ms, status, error` (plus `severity`). Cloud Logging turns them into
fields, so one session across all services is:

```
jsonPayload.session_id="s20261105T201500_ab12cd"
```

Open Logs Explorer: https://console.cloud.google.com/logs/query?project=ac215-peter, or from a terminal:

```bash
gcloud logging read 'jsonPayload.session_id="<id>"' --project ac215-peter --limit 50 --format json
gcloud run services logs read api-service --region us-central1 --project ac215-peter --limit 100
```
