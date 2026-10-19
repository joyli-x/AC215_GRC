FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

# curl for the model download; the GL/EGL libraries are what MediaPipe and OpenCV load at import time
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl libgl1 libglib2.0-0 libegl1 libgles2 \
    && rm -rf /var/lib/apt/lists/*

RUN pip install mediapipe opencv-python-headless numpy pandas pyarrow fastapi "uvicorn[standard]"

WORKDIR /app

# config.py looks for models/face_landmarker.task relative to /app
RUN mkdir -p /app/models && \
    curl -L -o /app/models/face_landmarker.task \
    https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task

COPY . .

# Starts the HTTP service (api.py). For the CLI instead: docker run <image> python pipeline.py <video>
CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000"]
