"""Integration tests: the real containers are already running (audio, visual and interview-rag
in MOCK=1, api-service for real), and we only speak HTTP to api-service.

Start the stack from the repo root:
    touch .env
    docker compose -f docker-compose.yml -f docker-compose.ci.yml up -d --build \
        postgres api-service audio visual interview-rag frontend
Run:
    cd tests && uv run --with pytest --with httpx pytest integration -m integration -v
"""
import os
import subprocess
from pathlib import Path

import httpx
import pytest

API_URL = os.environ.get("API_URL", "http://localhost:8000")
ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ["docker", "compose", "-f", "docker-compose.yml", "-f", "docker-compose.ci.yml"]


@pytest.fixture(scope="session")
def api():
    with httpx.Client(base_url=API_URL, timeout=120) as c:
        yield c


@pytest.fixture
def analyze(api):
    """POST /analyze with a tiny fake clip (the mock services never decode it)."""
    def run(session_id):
        return api.post(
            "/analyze",
            data={"session_id": session_id, "question_id": "", "question_text": "Tell me about a time you led a team."},
            files={"video": ("clip.webm", b"\x1a\x45\xdf\xa3" + b"0" * 2048, "video/webm")},
        )
    return run


@pytest.fixture
def compose():
    def run(*args, check=True):
        return subprocess.run([*COMPOSE, *args], cwd=ROOT, check=check, capture_output=True, text=True)
    return run
