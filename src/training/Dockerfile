# Training image for Vertex AI custom jobs. Build for amd64 (Vertex AI machines),
# even on an Apple-chip Mac: submit.sh passes --platform linux/amd64.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

COPY --from=ghcr.io/astral-sh/uv:0.12.15 /uv /uvx /bin/

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY . .
ENV PATH="/opt/venv/bin:$PATH"
ENTRYPOINT ["python", "train.py"]
