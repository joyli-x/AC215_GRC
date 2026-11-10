# RAG/LLM cloud acceptance — November 9, 2026 (ET)

The actual deployment and real-model workflow were verified in GCP project `ac215-peter`,
region `us-central1`; Gemini calls use location `global`.

## Working entry points

- [Public RAG preview](https://interview-rag-preview-ffhi3dlfja-uc.a.run.app): real JD/resume
  question selection, with Microsoft, Amazon and Google practice modes. The gateway
  uses its attached service account to invoke the private RAG service.
- Private API: `https://interview-rag-ffhi3dlfja-uc.a.run.app`; revision
  `interview-rag-00002-9bv`, service account `interview-rag@ac215-peter.iam.gserviceaccount.com`.
- Preview revision: `interview-rag-preview-00002-mbz`. The team's original `api-service`
  remains its existing mock deployment. Audio/video analysis is outside this preview;
  the health response correctly reports audio and visual down and RAG ok.
- Generation: `gemini-3.8-flash`; embedding: `gemini-embedding-001`, 768 dimensions.
  The retired generation default was migrated. No embeddings were changed or retrained.

## Cloud Run acceptance

[cloud_acceptance/summary.json](cloud_acceptance/summary.json) records successful real
selection and answer grading for **general, Google, Microsoft and Amazon**. Each case
returned four unique bank questions and valid seven-dimension scores. Company modes
returned two company questions. Retained evidence quotes were checked against the exact
synthetic answer; discarded quotes and uncertainty remain visible in each grading output.
These checks establish API/policy behavior, not perfect grading accuracy.

The same acceptance command checked:

- unauthenticated access to the private service is rejected (HTTP 403);
- the public preview lists all three company catalogs;
- invalid input returns HTTP 400 without model calls;
- request IDs propagate through the public gateway to RAG;
- the deployed RAG health check is ok.

Full synthetic inputs and outputs: [general](cloud_acceptance/general.json),
[Google](cloud_acceptance/google.json), [Microsoft](cloud_acceptance/microsoft.json),
[Amazon](cloud_acceptance/amazon.json). These are real service responses, unlike the
historical offline seed-vector examples.

## Successful Vertex AI Pipeline

[Open the actual successful run](https://console.cloud.google.com/vertex-ai/locations/us-central1/pipelines/runs/interview-rag-preprocess-evaluate-20261109190943?project=938429744133).

- Run ID: `interview-rag-preprocess-evaluate-20261109190943`.
- State: `PIPELINE_STATE_SUCCEEDED`; preprocess, embeddings and evaluate-bank all succeeded.
- Started: November 9, 2026, 7:09:45 p.m. ET; completed 7:26:40 p.m. ET (16m55s).
- Runtime account: `pipeline@ac215-peter.iam.gserviceaccount.com`.
- Immutable image: `us-central1-docker.pkg.dev/ac215-peter/grc/interview-rag@sha256:9cdef7871e9d06a2ecabe29c04aacbece3596dd783390e549fa827e061effbe0`.
- Image source commit: `9b1ce2d05c21`; build `97d6054e-9b41-49d3-beb8-0ebc7aad5931`.
- [Actual pipeline definition](vertex_pipeline.json), [service status and artifact references](pipeline_run.json),
  [downloaded evaluation report](pipeline_evaluation.json), [component logs](pipeline_logs.json).
- Report artifact:
  `gs://ac215-grc-ml/pipelines/interview-rag/938429744133/interview-rag-preprocess-evaluate-20261109190943/evaluate-bank_250371665366614016/report`.

The cloud report confirms **10/10 real-model cases passed policy checks**, covering two
synthetic roles, four modes, and original-bank baselines. This is a smoke benchmark;
its pass rate is not a general model accuracy estimate. The pipeline reused existing
question embeddings and did not perform model training.

## Monitoring and configuration

[cloud_logging.json](cloud_logging.json) contains 30 actual structured log entries from
`api-service` and `interview-rag`: profile, embedding, retrieval, rerank, evaluation and
request stages. The two ERROR entries are the deliberately invalid-input test at the
RAG and gateway boundaries. Search `jsonPayload.request_id="ms3-cloud-invalid-input"`
or one of the successful request IDs in the acceptance summary.

Deployment/build records: [RAG service](cloud_run_service.json), [preview](cloud_run_preview.json),
[private invocation IAM](cloud_run_iam.json), [RAG build](cloud_build_rag.json),
[preview build](cloud_build_preview.json), [public health](public_health.json).
No credentials, access tokens or service-account keys are included in these files.

## Initial failure and correction

The first local real-model comparison reported 8/10 passes, and the first cloud pipeline
failed its evaluation policy check. Its evaluator compared every returned question
against a single expected role even though profile extraction and retrieval deliberately
support several related roles. A backend engineer's software-engineering code-review
question and a data scientist's data-analysis question were incorrectly rejected.

The corrected fixtures explicitly allow relevant related roles, require the core role in
the profile, and check actual question membership against that profile's retrieval gate.
Tests ensure unrelated roles and missing core roles are still rejected. The corrected
cloud run above passed all checks. The original failed results are retained in
[live_evaluation_initial.json](live_evaluation_initial.json),
[pipeline_run_initial.json](pipeline_run_initial.json) and
[pipeline_initial_logs.json](pipeline_initial_logs.json).

## Screenshots

- [Actual Google selection](cloud_screenshots/google_live.jpg)
- [Actual Microsoft selection](cloud_screenshots/microsoft_live.jpg)
- [Actual Amazon selection](cloud_screenshots/amazon_live.jpg)
- [Console: successful pipeline, 3/3 steps](cloud_screenshots/pipeline_success.jpg)

The earlier `offline_evaluation.json` and `company_ui.png` remain historical local-only
records. They are not used as proof of real cloud inference.
