import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

import main
import sessions_db


@pytest.fixture(autouse=True)
def fresh_gateway_state():
    """Rate-limit counters and the cached /health probe are per process: start each test clean."""
    main._hits.clear()
    main._running.clear()
    main._health.update(at=-1e9, states=None, task=None)
    main._busy["n"] = 0
    main._consent_index["built_for"] = None
    main._history_check.update(at=None, state=None, task=None, started=None)
    yield


def page_client(**kwargs) -> TestClient:
    """A browser that has opened the page: the page's first call (GET /me with X-GRC-Page: 1) gets the
    identity cookie, so what this browser saves afterwards is kept. A bare TestClient is a browser with
    cookies off."""
    client = TestClient(main.app, **kwargs)
    client.get("/me", headers={"X-GRC-Page": "1"})
    return client


@pytest.fixture(autouse=True)
def history_db(monkeypatch, tmp_path):
    """Every test gets an empty history: its own SQLite file, or, when TEST_DATABASE_URL is set
    (e.g. a throwaway Postgres in CI), that database with the table emptied first."""
    url = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'history.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    sessions_db.reset()
    if os.environ.get("TEST_DATABASE_URL"):
        with sessions_db.engine().begin() as conn:
            conn.execute(delete(sessions_db.practice_sessions))
    yield
    sessions_db.reset()
