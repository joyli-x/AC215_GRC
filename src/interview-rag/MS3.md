# Milestone 3: RAG / LLM delivery

Training and training experiment tracking belong to the team's audio/visual work.
This service implements objectives 2–5 using inference plus a preprocessing/evaluation
workflow. Cloud acceptance was completed on November 9, 2026 (ET): real Gemini,
private Cloud Run, a public preview, and a successful three-step Vertex AI Pipeline.
See [cloud validation evidence](../../docs/evidence/ms3/rag/cloud_validation.md).

## Shared resources and access

Use project `ac215-peter`, region `us-central1`, Gemini location `global`, Artifact
Registry repository `grc`, ML bucket `gs://ac215-grc-ml`, and service name `interview-rag`.
These follow the existing `ms3-platform` branch's `infra/README.md`. Have the platform
owner prepare those shared resources; do not recreate them in the old `final215` project.

The deployed `interview-rag@ac215-peter.iam.gserviceaccount.com` needs Vertex AI User,
ML bucket object viewer, and log writer. The pipeline account `pipeline@...` needs
Vertex AI User, ML bucket read/write and log writer; its managed execution/build identities
must be able to pull the image. The submitter needs permission to act as the relevant
service account and create pipeline jobs. The deployer additionally needs Cloud Build,
Artifact Registry, Cloud Run, bucket upload and IAM-binding permissions.

The RAG service is private. `api-service@...` invokes it with an audience-specific
identity token. The gateway changes in this branch add that authentication for HTTPS
and keep plain HTTP for local Compose. Use the platform branch's public gateway and
real audio/visual deployments for the full application. Give teaching staff access to
the public gateway or have the owner grant `roles/run.invoker` to their identities.

## Deploy / redeploy RAG

After authenticating and confirming shared IAM:

```bash
cd src/interview-rag
bash deploy.sh
```

The script uploads the versioned bank under its SHA-256 path, builds through
`cloudbuild.yaml`, deploys a private service with its own account, grants gateway
invocation, and prints the URL and revision. Settings: 1 CPU, 1 GiB, concurrency 4,
0–3 instances, 300-second request timeout. Override PROJECT, REGION, ML_BUCKET, SERVICE,
GENERATION_MODEL or EMBEDDING_MODEL if required. The bank's embedding model/dimension
must agree with the service. Verify that the configured models are available in your
project before claiming real inference works.

Redeploy by running the script again. Tags include commit + timestamp; build metadata
records the source commit and reports record the exact bank/case hashes. For pipelines,
resolve the built image's immutable digest from Artifact Registry:

```bash
gcloud artifacts docker images describe IMAGE_WITH_TAG --project ac215-peter --format='value(image_summary.digest)'
```

Update the platform gateway's `RAG_URL` to the printed URL and redeploy it with `MOCK=0`.
Health returning `mock: true`, or only the RAG `/health` returning 200, is not a live
inference acceptance test. Deployment and run evidence are recorded separately from
the earlier local-only validation.

For an authenticated smoke test (invokes real Gemini):

```bash
GOOGLE_CLOUD_PROJECT=ac215-peter SERVICE_NAME=interview-rag uv run python run_e2e_test.py
GOOGLE_CLOUD_PROJECT=ac215-peter SERVICE_NAME=interview-rag uv run python run_e2e_test.py --company amazon
```

The script starts a local authenticated `gcloud run services proxy`. Repeat company
checks for microsoft and google. Do not make the RAG service public just to test it.

## Vertex AI Pipeline (no training)

`vertex_pipeline.py` compiles three actual artifact-dependent components:

1. Preprocess the base bank and the image's reviewed company catalog; validate IDs,
   exact text duplicates, sources, roles and company references.
2. Reuse matching embeddings, or call Vertex AI for changed embedding inputs;
   validate finite, nonzero vectors and record the new bank artifact.
3. Run **live** profile/query/rerank/grading evaluation and store a JSON report artifact.

Components run the same `pipeline_tasks.py` code shipped in the application image.
The evaluation task has caching disabled; every successful run requires fresh real
model calls. Failures stop the pipeline, and the candidate bank is never auto-promoted.
A human can review the output bank/report and deploy that bank in a later release.

```bash
uv sync --frozen --group pipeline
uv run --group pipeline python vertex_pipeline.py \
  --image 'us-central1-docker.pkg.dev/ac215-peter/grc/interview-rag@sha256:REAL_DIGEST' \
  --output outputs/rag-pipeline.json

# Requires GCP login; submits real billed work:
uv run --group pipeline python vertex_pipeline.py \
  --image 'us-central1-docker.pkg.dev/ac215-peter/grc/interview-rag@sha256:REAL_DIGEST' \
  --output outputs/rag-pipeline.json --submit
```

The source bank defaults to the copy inside the immutable image. `--source-uri gs://...`
selects an immutable alternative. Pipeline artifacts go under
`gs://ac215-grc-ml/pipelines/interview-rag`; the successful submission prints the run ID.
Use Vertex AI Pipelines in the console to inspect status, component logs, the embedded
bank artifact, and the report artifact. Compilation alone does not satisfy the run requirement.

## Evaluation and limitations

```bash
uv run python evaluate.py --mode offline --output outputs/offline-evaluation.json
# Requires ADC and incurs Gemini calls:
uv run python evaluate.py --mode live --output outputs/live-evaluation.json
```

Two synthetic cases cover backend engineering and data science. Each runs in general,
Microsoft, Amazon and Google modes; two original-bank runs provide a baseline (10 runs
in total). Reports include source/case hashes, model names, mode, IDs, latency, uniqueness,
role gate, company quota, and recall against a small manually chosen relevance set.
Live runs also report verified vs discarded evidence citations. Offline seed-vector
recall is a mechanics check and must not be presented as semantic retrieval quality.
The v2 evaluation fixtures explicitly list permitted related role families. The evaluator
requires the core expected role in the extracted profile, checks the profile against that
allowlist, and checks every returned question against the exact multi-role retrieval gate.
An unrelated role or a missing core role still fails acceptance.

This is a smoke benchmark, not a statistically representative quality study. Baseline
comparison isolates the bank/catalog change under the same current selection code;
it does not claim an A/B comparison with the entire historical service. Verified evidence
rate checks citations, not grading accuracy. Review actual questions/feedback before
claiming quality improvements. Model reranking fallback is visible in coverage_summary.

## Production monitoring

RAG prints one JSON line per stage: profile, embedding, retrieval, rerank, evaluation
and request. Fields include service, stage, duration_ms, status, request_id, optional
session_id, model, HTTP status and bank version. Error stages log exception **types**,
not model exception bodies. Prompts, resumes, answers and credentials are not logged.
Cloud Run collects stdout into Cloud Logging. X-Cloud-Trace-Context is correlated when
present; X-Request-ID is propagated from the gateway. The gateway adds X-Session-ID for
answer grading so the same session is searchable across services.

[Logs Explorer](https://console.cloud.google.com/logs/query?project=ac215-peter):

```text
resource.type="cloud_run_revision"
resource.labels.service_name="interview-rag"
jsonPayload.request_id="REQUEST_ID"
```

```bash
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="interview-rag" AND severity>=ERROR' --project ac215-peter --limit 50 --format json
gcloud run services logs read interview-rag --project ac215-peter --region us-central1 --limit 100
```

Use request logs / Cloud Run metrics for request counts, errors and latency. Stage logs
show whether time/failure came from profiling, embeddings, retrieval, reranking or grading.
No alerting or custom dashboard is required for the minimum objective; it can be added later.

## Completed cloud acceptance

- Public RAG preview: https://interview-rag-preview-ffhi3dlfja-uc.a.run.app . Its gateway
  account invokes the private service; the existing mock `api-service` remains unchanged.
- Private service: `interview-rag`, revision `interview-rag-00002-9bv`.
- Successful pipeline: `interview-rag-preprocess-evaluate-20261109190943`, three of three
  components succeeded; 10 real-model evaluation cases passed policy checks.
- `cloud_acceptance.py` verified all four modes' real selection and seven-dimension
  grading, denied unauthenticated private access, public company catalog, HTTP 400 for
  invalid input, and propagated request IDs. Run it with authenticated gcloud:

  ```bash
  uv run python cloud_acceptance.py \
    --service-url https://interview-rag-ffhi3dlfja-uc.a.run.app \
    --preview-url https://interview-rag-preview-ffhi3dlfja-uc.a.run.app
  ```

- `docs/evidence/ms3/rag/` contains actual API responses, service/build/IAM metadata,
  structured Cloud Logging entries, pipeline definition/status/report, and real screenshots.
  The initial failed evaluator run is also retained with an explanation.
- The preview covers RAG/LLM, not recorded audio/video analysis. Its health response shows
  audio and visual down until the team deploys those services. Full audio/visual storage
  integration remains shared team work.

To recreate just this preview after deploying RAG:

```bash
bash src/api-service/deploy_rag_preview.sh   # from repo root
```

It uses one maximum instance and preserves private access to the RAG backend. The separate
historical offline report and local screenshot remain explicitly marked as offline.
