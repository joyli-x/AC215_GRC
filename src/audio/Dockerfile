FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 UV_LINK_MODE=copy

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg git build-essential cmake ninja-build \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv

WORKDIR /app

# Install exactly what uv.lock says (CPU torch comes from the pytorch-cpu index in pyproject.toml)
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
ENV PATH="/app/.venv/bin:$PATH"

COPY . .

# Bake the models in so a cold start downloads nothing.
# Change WHISPER_MODEL if Elizabeth's comparison picks small.en.
# CI builds with BAKE_MODELS=0 (docker-compose.ci.yml): mock mode needs no models.
ENV WHISPER_MODEL=base
ARG BAKE_MODELS=1
RUN if [ "$BAKE_MODELS" = "1" ]; then python -c "from app.stages import s1_transcribe as s; s.load_models()"; fi

# Cloud Run supplies $PORT. Work files go to a temporary folder under /tmp, deleted after each request.
CMD ["sh", "-c", "uvicorn app.api:app --host 0.0.0.0 --port ${PORT:-8000}"]