FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

# curl for the model download; the GL/EGL libraries are what MediaPipe and OpenCV load at import time
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl libgl1 libglib2.0-0 libegl1 libgles2 \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv==0.11.16

WORKDIR /app

# config.py looks for models/face_landmarker.task relative to /app
RUN mkdir -p /app/models && \
    curl -L -o /app/models/face_landmarker.task \
    https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task

# dependencies from the lock file first, so code edits don't reinstall them
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY . .

# Starts the HTTP service (api.py). Cloud Run sets $PORT; locally it defaults to 8000.
# For the CLI instead: docker run <image> python pipeline.py <video>
CMD ["sh", "-c", "exec uvicorn api:app --host 0.0.0.0 --port ${PORT:-8000}"]
