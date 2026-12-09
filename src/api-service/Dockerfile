# Front desk API: called by the frontend page (nginx, /api), calls audio, visual and interview-rag.
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/.venv \
    PATH="/.venv/bin:$PATH" \
    PORT=8000

RUN pip install --no-cache-dir uv==0.11.16 && \
    useradd -ms /bin/bash app -u 1000 && \
    mkdir -p /app /.venv /sessions && chown app:app /app /.venv /sessions

USER app
WORKDIR /app

# Dependencies first so code edits don't reinstall them.
COPY --chown=app:app pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY --chown=app:app . ./

ENV SESSIONS_DIR=/sessions
# --forwarded-allow-ips: trust X-Forwarded-Proto from the Cloud Run front end (and nginx), so the
# identity cookie is Secure on https. Only those proxies can reach this port.
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips '*'"]
