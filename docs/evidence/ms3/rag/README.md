# Local RAG/LLM validation — 2026-11-09

Implemented against main commit 83f4385d8fdf0c13d0b1f5dc5545d3336e79980b.
This is the historical local validation record from before the first push.
The later real cloud acceptance is documented in [cloud_validation.md](cloud_validation.md).

- `src/interview-rag`: `GOOGLE_CLOUD_PROJECT=dummy .venv/bin/python -m pytest -q`
  → 53 passed, including real-bank ChromaDB parity and actual KFP workflow compilation.
- `src/api-service`: `.venv/bin/python -m pytest -q` → 10 passed.
- `python scripts/make_manifest.py --root src/interview-rag/data --check`
  → questions-v2, hash d593f1b6377428af, matches.
- `pipeline_tasks.py prepare` and `pipeline_tasks.py embed` ran locally against v1.
  The resulting bank validates and reuses all 1,000 vectors, with no model calls.
- `vertex_pipeline.py` compiled with a placeholder immutable image digest; this is a
  compilation check, not a deployable production image or a successful cloud run.
- `offline_evaluation.json`: 10 mechanics checks passed. Model calls were mocked/seeded;
  semantic retrieval quality and live answer grading were not evaluated.
- Real local HTTP: gateway `/companies` returned all three companies with 15 questions
  each. Invalid `/questions` input returned HTTP 400 and echoed
  `X-Request-ID: ms3-local-validation`, without calling Gemini.
- `company_ui.png`: actual local page with the company option enabled and Microsoft
  selected. Audio/visual show down because only the gateway and RAG were started.
- Frontend JavaScript syntax, deploy shell syntax and `git diff --check` passed.

No cloud resource was deployed or changed. GCP login is still needed for the real
Gemini checks, Cloud Run acceptance, and successful Vertex AI Pipeline run described
in `src/interview-rag/MS3.md`.
