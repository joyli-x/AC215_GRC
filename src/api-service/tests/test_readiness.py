"""Kubernetes must never silently serve history from pod-local SQLite."""
import threading
import time

from fastapi.testclient import TestClient
import pytest

import main


@pytest.mark.parametrize("database,bucket,learners,salt", [
    ("", "shared", "learners", "a" * 64), ("sqlite:///local", "shared", "learners", "a" * 64),
    ("postgresql+psycopg://db", "", "learners", "a" * 64),
    ("postgresql+psycopg://db", "shared", "", "a" * 64),
    ("postgresql+psycopg://db", "shared", "learners", "dev-salt-not-for-production"),
])
def test_kubernetes_requires_shared_state(monkeypatch, database, bucket, learners, salt):
    monkeypatch.setenv("RUNTIME_ENV", "kubernetes")
    monkeypatch.setenv("DATABASE_URL", database)
    monkeypatch.setattr(main, "SESSIONS_BUCKET", bucket)
    monkeypatch.setattr(main, "LEARNERS_BUCKET", learners)
    monkeypatch.setattr(main, "GAZE_USER_HASH_SALT", salt)
    client = TestClient(main.app)
    assert client.get("/ready").status_code == 503
    assert client.get("/live").status_code == 200


def test_kubernetes_with_every_shared_store_is_ready(monkeypatch):
    monkeypatch.setenv("RUNTIME_ENV", "kubernetes")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://db")
    monkeypatch.setattr(main, "SESSIONS_BUCKET", "shared")
    monkeypatch.setattr(main, "LEARNERS_BUCKET", "learners")
    monkeypatch.setattr(main, "GAZE_USER_HASH_SALT", "a" * 64)
    monkeypatch.setattr(main, "history_status", lambda: "postgres")
    assert TestClient(main.app).get("/ready").status_code == 200


def test_database_outage_and_pod_identity(monkeypatch):
    """A database blip keeps pods in the Service (answers are analyzed, history says unavailable)."""
    monkeypatch.delenv("RUNTIME_ENV", raising=False)
    monkeypatch.setattr(main, "history_status", lambda: "down")
    client = TestClient(main.app)
    assert client.get("/ready").json()["history"] == "down" and client.get("/ready").status_code == 200
    monkeypatch.setattr(main, "history_status", lambda: "postgres")
    main._history_check.update(at=None, state=None, task=None, started=None)   # past the cached check
    monkeypatch.setenv("HOSTNAME", "api-pod-two")
    assert client.get("/ready").json() == {"ready": True, "history": "postgres", "pod": "api-pod-two"}


def test_ready_answers_within_the_probe_timeout_while_the_database_hangs(monkeypatch):
    """A database that accepts connections but never answers (a dead node's pod IP still in DNS): the probe
    (timeoutSeconds 5) must still get its answer in time, or every pod leaves the Service."""
    gate = threading.Event()
    monkeypatch.delenv("RUNTIME_ENV", raising=False)
    monkeypatch.setattr(main, "history_status", lambda: gate.wait(30) and "postgres")
    try:
        started = time.monotonic()
        r = TestClient(main.app).get("/ready")
        assert r.status_code == 200 and r.json()["history"] in ("checking", "down")
        assert time.monotonic() - started < 4.5
    finally:
        gate.set()
