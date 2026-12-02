import os

import pytest
from sqlalchemy import delete

import sessions_db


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
