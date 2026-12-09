"""Integration tests: the real containers are already running (audio, visual and interview-rag
in MOCK=1, api-service for real), and we only speak HTTP to api-service.

Start the stack from the repo root:
    touch .env
    # interview-rag runs the loader's image (interview-rag:local) and has no build of its own,
    # so build it first or an old local image is used (CI bakes it the same way)
    docker compose -f docker-compose.yml -f docker-compose.ci.yml build interview-rag-loader
    docker compose -f docker-compose.yml -f docker-compose.ci.yml up -d --build \
        postgres api-service audio visual interview-rag frontend
Run:
    cd tests && uv run --with pytest --with httpx pytest integration -m integration -v
"""
import contextlib
import os
import subprocess
import time
import uuid
from pathlib import Path

import httpx
import pytest

API_URL = os.environ.get("API_URL", "http://localhost:8000")
ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ["docker", "compose", "-f", "docker-compose.yml", "-f", "docker-compose.ci.yml"]


PAGE = {"X-GRC-Page": "1"}               # only the page's GET /me gets a new identity cookie (identity.py)


@pytest.fixture(scope="session")
def api():
    # httpx.Client keeps cookies, so this client is one browser (the grc_learner cookie). Like the page,
    # it calls /me first: a request without the cookie is a browser with cookies off, and keeps nothing.
    with httpx.Client(base_url=API_URL, timeout=120) as c:
        c.get("/me", headers=PAGE)
        yield c


@pytest.fixture
def browser():
    """Open a fresh browser: its own cookie jar, so its own identity."""
    opened = []

    def open_one():
        c = httpx.Client(base_url=API_URL, timeout=120)
        opened.append(c)
        c.get("/me", headers=PAGE)         # the page's first call: gets this browser's cookie
        return c
    yield open_one
    for c in opened:
        c.close()


@pytest.fixture
def analyze(api):
    """POST /analyze with a tiny fake clip (the mock services never decode it).

    The id gets a random suffix: a session id belongs to the browser that first used it,
    so a rerun against a stack that kept its data would otherwise get 409."""
    def run(session_id):
        return api.post(
            "/analyze",
            data={"session_id": f"{session_id}-{uuid.uuid4().hex[:8]}", "question_id": "", "question_text": "Tell me about a time you led a team."},
            files={"video": ("clip.webm", b"\x1a\x45\xdf\xa3" + b"0" * 2048, "video/webm")},
        )
    return run


@pytest.fixture
def compose():
    def run(*args, check=True):
        return subprocess.run([*COMPOSE, *args], cwd=ROOT, check=check, capture_output=True, text=True)
    return run


def wait_until_answering(compose, service, timeout_s=120):
    """`compose start` returns before the service listens. Ask its /health from inside the gateway's
    container (audio and visual have no host port in CI) until it answers, so the next test doesn't
    see a half-started service as an outage."""
    probe = f"import urllib.request; urllib.request.urlopen('http://{service}:8000/health', timeout=5)"
    deadline = time.monotonic() + timeout_s
    while True:
        r = compose("exec", "-T", "api-service", "python", "-c", probe, check=False)
        if r.returncode == 0:
            return
        if time.monotonic() > deadline:
            raise AssertionError(f"{service} didn't answer /health {timeout_s} s after compose start: {r.stderr[-300:]}")
        time.sleep(1)


@pytest.fixture
def stopped(compose):
    """`with stopped("visual"):` the service is down inside the block, and up and answering after it."""
    @contextlib.contextmanager
    def stop(service):
        compose("stop", service)
        try:
            yield
        finally:
            compose("start", service)
            wait_until_answering(compose, service)
    return stop
