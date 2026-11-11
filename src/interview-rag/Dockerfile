# Interview RAG service. Same container for local docker compose and Cloud Run.
FROM python:3.12-slim-bookworm
ARG SOURCE_COMMIT=unknown

ENV PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/.venv \
    PATH="/.venv/bin:$PATH" \
    PORT=8080 \
    SOURCE_COMMIT=${SOURCE_COMMIT}

RUN pip install --no-cache-dir uv==0.11.16 && \
    useradd -ms /bin/bash app -u 1000 && \
    mkdir -p /app /.venv && chown app:app /app /.venv

USER app
WORKDIR /app

# Dependencies first so code edits don't reinstall them.
COPY --chown=app:app pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY --chown=app:app . ./

# Local default: the question bank shipped in data/. Cloud Run overrides this with the gs:// URI.
ENV QUESTION_BANK_URI=/app/data/questions-v2.json.gz

CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT} --workers 1 --threads 4 --timeout 300 main:app"]
