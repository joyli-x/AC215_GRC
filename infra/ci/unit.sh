#!/usr/bin/env bash
# Run inside each service image; mount its tests at /app/tests and an output folder at /reports.
set -euo pipefail
SERVICE="${1:?service name required}"
case "$SERVICE" in
  api-service) SOURCES=(main practice identity learner_store learner_memory sessions_db followups) ;;
  audio) SOURCES=(app) ;;
  visual) SOURCES=(api pipeline config shadow serving mock scripts) ;;
  interview-rag) SOURCES=(main selection vector_store observability mock personalization bank_workflow) ;;
  training) SOURCES=(train gate ingest_sessions gaze_tasks make_gaze_table release prepare_inputs) ;;
  *) echo "Unknown service: $SERVICE" >&2; exit 2 ;;
esac
REPORTS="${REPORTS_DIR:-/reports}"
mkdir -p "$REPORTS"
export COVERAGE_FILE="$REPORTS/.coverage"
export PYTHONPATH="${PWD}${PYTHONPATH:+:$PYTHONPATH}"
ARGS=()
for source in "${SOURCES[@]}"; do ARGS+=("--cov=$source"); done
cat > /tmp/grc-coveragerc <<'EOF'
[run]
omit =
    .venv/*
    tests/*
    */test_*.py
[report]
show_missing = True
EOF
# Preserve the CI lockfile-consistency check inside each service image.
uv run --locked --with pytest-cov pytest -m 'not integration and not system' \
  "${ARGS[@]}" --cov-config=/tmp/grc-coveragerc --cov-report=term-missing \
  "--cov-report=xml:$REPORTS/coverage.xml" --cov-fail-under=70

