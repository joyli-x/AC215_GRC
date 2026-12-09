# Continuous deployment (.github/workflows/cd.yml)

On every push to `main`, and by hand (Actions → CD → Run workflow), GitHub Actions deploys the public app to
Cloud Run in project `ac215-peter`, region `us-central1`:

| Job | Runs | Result |
|---|---|---|
| `api-service` | `bash infra/deploy_api_service.sh` | Cloud Build builds `src/api-service`, pushes `us-central1-docker.pkg.dev/ac215-peter/grc/api-service:<short sha>`, deploys it (history in Cloud SQL `grc-pg`, secrets `gaze-user-hash-salt` and `database-url`) and prints `/health` |
| `frontend` (after `api-service`) | `bash infra/deploy_frontend.sh` | the same for `src/frontend`; nginx forwards `/api` to the api-service URL. Live at https://frontend-ffhi3dlfja-uc.a.run.app |

The runner needs only `gcloud` (`google-github-actions/setup-gcloud`): the images are built by Cloud Build, not
Docker on the runner. GitHub signs in with **Workload Identity Federation**: it exchanges the job's OIDC token for a
short-lived token of a deploy service account. No key file and no GitHub secret exist.

Both jobs are skipped (`if: vars.GCP_WIF_PROVIDER != ''`) until the repository variables below are set, so the
workflow does nothing on forks or before the setup. CD does not wait for CI; a push to `main` should come from a
pull request whose checks passed. audio, visual and interview-rag are still deployed by hand (README, "Deploy and
redeploy").

## One-time setup (project owner)

Run once, from a machine logged in as an owner of `ac215-peter`. It creates a pool and provider that trust only this
repository's `main` branch, and a deploy service account with just what the two scripts use.

```bash
PROJECT=ac215-peter
PROJECT_NUMBER=$(gcloud projects describe $PROJECT --format='value(projectNumber)')
GH_REPO=joyli-x/AC215_GRC
SA=github-deploy@$PROJECT.iam.gserviceaccount.com

gcloud services enable sts.googleapis.com iamcredentials.googleapis.com --project $PROJECT

# 1. Pool + OIDC provider for GitHub, limited to this repo's main branch
gcloud iam workload-identity-pools create github --project $PROJECT --location global \
  --display-name "GitHub Actions"
gcloud iam workload-identity-pools providers create-oidc ac215-grc --project $PROJECT --location global \
  --workload-identity-pool github --display-name "AC215_GRC" \
  --issuer-uri https://token.actions.githubusercontent.com \
  --attribute-mapping "google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref" \
  --attribute-condition "assertion.repository == '$GH_REPO' && assertion.ref == 'refs/heads/main'"

# 2. Deploy service account; GitHub runs from this repo may act as it
gcloud iam service-accounts create github-deploy --project $PROJECT --display-name "GitHub Actions deploy (cd.yml)"
gcloud iam service-accounts add-iam-policy-binding $SA --project $PROJECT --role roles/iam.workloadIdentityUser \
  --member "principalSet://iam.googleapis.com/projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/github/attribute.repository/$GH_REPO"

# 3. What the deploy scripts need
for r in roles/run.admin roles/cloudbuild.builds.editor roles/viewer roles/serviceusage.serviceUsageConsumer; do
  gcloud projects add-iam-policy-binding $PROJECT --member serviceAccount:$SA --role $r --condition=None
done
gcloud storage buckets add-iam-policy-binding gs://${PROJECT}_cloudbuild \
  --member serviceAccount:$SA --role roles/storage.objectAdmin
for runtime in api-service frontend; do
  gcloud iam service-accounts add-iam-policy-binding $runtime@$PROJECT.iam.gserviceaccount.com --project $PROJECT \
    --member serviceAccount:$SA --role roles/iam.serviceAccountUser
done

# 4. Tell the workflow (repository variables, not secrets: none of this is secret)
gh variable set GCP_WIF_PROVIDER --repo $GH_REPO \
  --body "projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/github/providers/ac215-grc"
gh variable set GCP_DEPLOY_SA --repo $GH_REPO --body "$SA"
```

Why each role:

| Role | Where | Needed for |
|---|---|---|
| `roles/run.admin` | project | `gcloud run deploy`, `--allow-unauthenticated` (sets the service's IAM policy), `gcloud run services describe` |
| `roles/cloudbuild.builds.editor` | project | `gcloud builds submit` |
| `roles/viewer` | project | streaming the Cloud Build log (without it `gcloud builds submit` exits with an error even when the build succeeds), describing service accounts |
| `roles/serviceusage.serviceUsageConsumer` | project | calling the Cloud Build and Cloud Run APIs as this account |
| `roles/storage.objectAdmin` | bucket `gs://ac215-peter_cloudbuild` | uploading the source archive for Cloud Build |
| `roles/iam.serviceAccountUser` | service accounts `api-service@`, `frontend@` | deploying a service that runs as them |

Optional repository variables: `GCP_PROJECT` and `GCP_REGION` (defaults `ac215-peter`, `us-central1`).

If the first run fails:

- `Permission 'iam.serviceAccounts.actAs' denied` on the build: grant `roles/iam.serviceAccountUser` on the project's
  Cloud Build service account (`<PROJECT_NUMBER>-compute@developer.gserviceaccount.com` in new projects) as in step 3.
- `couldn't update CORS on gs://ac215-grc-sessions`: the frontend's URLs changed and the deploy account may only read
  the bucket's settings. Run `bash infra/set_upload_cors.sh` once as the project owner (until then, videos over 30 MB
  can't be uploaded from the new URL). The deploy itself still succeeds.
- `frontend@ ... does not exist`: run `bash infra/deploy_frontend.sh` once by hand; it creates the runtime account
  (the deploy account deliberately can't create service accounts).
- An auth error in `google-github-actions/auth`: check that the run is on `main` (the provider only trusts
  `refs/heads/main`) and that both variables are set exactly as above.

To turn CD off, delete the variable `GCP_WIF_PROVIDER` (`gh variable delete GCP_WIF_PROVIDER --repo $GH_REPO`).
