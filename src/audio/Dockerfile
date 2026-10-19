FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

# ffmpeg for audio conversion; build tools so Parselmouth compiles on ARM
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg git build-essential cmake ninja-build \
    && rm -rf /var/lib/apt/lists/*

# uv itself, pinned to the version that wrote uv.lock (replace X.Y.Z, see below)
COPY --from=ghcr.io/astral-sh/uv:0.12.15 /uv /uvx /bin/

WORKDIR /app

# dependencies from the lock file first, so Docker caches this slow step
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# then the code
COPY . .

ENV PATH="/opt/venv/bin:$PATH"
EXPOSE 8000
CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000"]
