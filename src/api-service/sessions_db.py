"""Saved sessions and progress: one row per analyzed answer.

Every database call in api-service goes through this module, so Milestone 5 can swap the
backend (Cloud SQL ~$51/month idle vs Firestore at a few dollars, lecture 16) without
touching main.py.

Where the rows live:
  DATABASE_URL set    e.g. postgresql+psycopg://user:pw@postgres:5432/db (docker compose)
  DATABASE_URL unset  SQLite file <SESSIONS_DIR>/sessions.db, so a bare `uvicorn main:app`
                      or a test run needs no setup
Tables are created on first use (CREATE TABLE IF NOT EXISTS), so a fresh clone needs no
migration step.

Users have no accounts: the browser's identity cookie (identity.py, the same one practice memory
uses) identifies them. Only its salted HMAC (main.user_hash, the same pseudonym consent.json uses)
is stored.

Endpoints (installed by install()):
  GET    /sessions               this browser's saved answers, newest first
  GET    /sessions/{session_id}  one saved answer: summary row, full result, retry chain
  POST   /sessions/{session_id}/followups  retry goals and an optional new question
  GET    /progress               per-metric series across sessions, first vs latest
  DELETE /sessions               forget this browser's history, and the answers' stored results
The browser is known by its cookie: curl needs a cookie jar (curl -c jar -b jar ...).
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException, Query, Request
from sqlalchemy import (JSON, Column, DateTime, Float, Integer, MetaData, String, Table, Text,
                        create_engine, delete, func, insert, select, tuple_)
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError

from followups import exercises

metadata = MetaData()

practice_sessions = Table(
    "practice_sessions", metadata,
    Column("session_id", String(64), primary_key=True),
    Column("user_hash", String(64), nullable=False, index=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("parent_session_id", String(64), nullable=True, index=True),  # set on a retry
    Column("question_id", String(128)),
    Column("question_text", Text),
    Column("status", String(16)),            # complete | partial
    Column("grading_status", String(16)),    # done | skipped | unavailable
    Column("scores", JSON),                  # rubric dimension -> 1..5
    Column("score_mean", Float),
    Column("weakest_dimension", String(64)),
    Column("duration_s", Float),
    Column("speaking_rate_wpm", Float),
    Column("filler_count", Integer),
    Column("fillers_per_min", Float),
    Column("pause_count", Integer),
    Column("long_pause_count", Integer),
    Column("gaze_on_camera", Float),         # mean share of visible time looking at the camera
    Column("face_visible", Float),           # share of 2 s windows with a face
)

# What the Progress screen plots, and which direction counts as better.
METRICS = {
    "score_mean": "higher",
    "speaking_rate_wpm": "target",           # good range, not a direction (about 120-160)
    "fillers_per_min": "lower",
    "long_pause_count": "lower",
    "gaze_on_camera": "higher",
}

_engine = None
_lock = threading.Lock()


def database_url() -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    if url:
        return url
    folder = Path(os.environ.get("SESSIONS_DIR", "sessions"))
    folder.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{folder / 'sessions.db'}"


CONNECT_TIMEOUT_S = 5          # a database that stops answering fails a call in seconds, not minutes
RETRY_AFTER_S = 10.0           # after a failed first connection, callers fail at once for this long
_failed_at = None


def engine():
    """The shared engine; creates the tables the first time it connects. While the database is
    unreachable every caller fails fast instead of queueing behind one slow attempt."""
    global _engine, _failed_at
    with _lock:
        if _engine is not None:
            return _engine
        if _failed_at is not None and time.monotonic() - _failed_at < RETRY_AFTER_S:
            raise OperationalError("connect", {}, Exception("history database unreachable; retrying shortly"))
        url = database_url()
        # Cloud SQL's smallest tier allows ~25 connections; keep each instance's pool small.
        pool = {} if url.startswith("sqlite") else {
            "pool_size": int(os.environ.get("DB_POOL_SIZE", "3")),
            "max_overflow": int(os.environ.get("DB_MAX_OVERFLOW", "2")), "pool_recycle": 1800,
            "pool_timeout": CONNECT_TIMEOUT_S,
            # Postgres ends a statement (or a wait for a lock) that runs too long, so one can't hold a pool slot.
            "connect_args": {"connect_timeout": CONNECT_TIMEOUT_S,
                             "options": "-c statement_timeout=10000 -c lock_timeout=5000"}}
        eng = create_engine(url, pool_pre_ping=True, **pool)
        try:
            metadata.create_all(eng)          # if this fails we retry after RETRY_AFTER_S
        except Exception:
            _failed_at = time.monotonic()
            eng.dispose()
            raise
        _engine, _failed_at = eng, None
        return _engine


WARM_S = 30.0                  # how long startup waits for the first connection


def warm(deadline_s: float = WARM_S, pause_s: float = 1.0) -> bool:
    """Connect before the first request is taken (startup). A new Cloud Run instance's Cloud SQL socket can take
    seconds to appear: the first connection then fails, every caller fails fast for RETRY_AFTER_S, and the
    request that started the instance would save no history. False if the database still can't be reached."""
    global _failed_at
    end = time.monotonic() + deadline_s
    while True:
        try:
            engine()
            return True
        except Exception as exc:
            if time.monotonic() >= end:
                print(json.dumps({"severity": "WARNING", "service": "api-service", "stage": "history_warm",
                                  "error": f"{type(exc).__name__}: {str(exc).splitlines()[0][:200] if str(exc) else ''}"}),
                      flush=True)
                return False
        with _lock:
            _failed_at = None             # starting up: try again now, not after RETRY_AFTER_S
        time.sleep(pause_s)


def reset():
    """Forget the engine (tests point DATABASE_URL somewhere new)."""
    global _engine
    global _failed_at
    with _lock:
        if _engine is not None:
            _engine.dispose()
        _engine, _failed_at = None, None


def ping():
    """Raises unless a query on the history database works right now (for /health)."""
    with engine().connect() as conn:
        conn.execute(select(1))


def backend_name() -> str:
    return "postgres" if database_url().startswith("postgresql") else "sqlite"


# ---- turning an /analyze result into one row ----

def _num(value):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def summarize(result: dict) -> dict:
    """The numbers worth tracking over time, pulled from one /analyze result."""
    audio = result.get("audio") or {}
    metrics = audio.get("metrics") or {}
    signals = result.get("delivery_signals") or {}
    evaluation = result.get("evaluation") or {}
    graded = evaluation.get("evaluation") if isinstance(evaluation.get("evaluation"), dict) else evaluation
    scores = {k: v for k, v in (graded.get("scores") or {}).items() if _num(v) is not None}
    duration = _num(audio.get("duration_s")) or _num(metrics.get("speaking_duration_s"))  # whole clip
    fillers = metrics.get("filler_count")
    question = result.get("question") or {}
    return {
        "question_id": question.get("question_id"),
        "question_text": question.get("question_text"),
        "status": result.get("status"),
        "grading_status": (result.get("grading") or {}).get("status"),
        "scores": scores or None,
        "score_mean": round(sum(scores.values()) / len(scores), 2) if scores else None,
        "weakest_dimension": graded.get("highest_priority_weakness"),
        "duration_s": _num(audio.get("duration_s")),
        "speaking_rate_wpm": _num(metrics.get("speaking_rate_wpm")),
        "filler_count": fillers if isinstance(fillers, int) else None,
        "fillers_per_min": round(fillers / (duration / 60), 2) if isinstance(fillers, int) and duration else None,
        "pause_count": metrics.get("pause_count") if isinstance(metrics.get("pause_count"), int) else None,
        "long_pause_count": metrics.get("long_pause_count") if isinstance(metrics.get("long_pause_count"), int) else None,
        "gaze_on_camera": _num(signals.get("gaze_on_camera_ratio_mean")),
        "face_visible": _num(signals.get("face_visible_ratio")),
    }


def _row(r) -> dict:
    d = dict(r._mapping)
    d.pop("user_hash", None)
    if isinstance(d.get("created_at"), datetime):
        created = d["created_at"]
        if created.tzinfo is None:                    # SQLite drops the zone; we always store UTC
            created = created.replace(tzinfo=timezone.utc)
        else:                                         # Postgres sends it in the connection's time zone
            created = created.astimezone(timezone.utc)
        d["created_at"] = created.strftime("%Y-%m-%dT%H:%M:%SZ")
    return d


# ---- reads and writes ----

def record(result: dict, user: str, parent_session_id: str | None = None) -> dict:
    """Save one analyzed answer. A parent that isn't this user's own is dropped, not trusted,
    and so is a parent equal to the answer itself (a retry can't be its own first attempt).
    IntegrityError: another browser's row holds this session id."""
    try:
        return _record(result, user, parent_session_id)
    except IntegrityError:
        # Two answers of this browser under one id at once (Postgres): the other's row went in first.
        with engine().connect() as conn:
            owner = conn.execute(select(practice_sessions.c.user_hash)
                                 .where(practice_sessions.c.session_id == result["session_id"])).scalar()
        if owner != user:
            raise
        return _record(result, user, parent_session_id)


def _record(result: dict, user: str, parent_session_id: str | None) -> dict:
    if parent_session_id == result["session_id"]:
        parent_session_id = None
    with engine().begin() as conn:
        if parent_session_id:
            owner = conn.execute(select(practice_sessions.c.user_hash)
                                 .where(practice_sessions.c.session_id == parent_session_id)).scalar()
            if owner != user:
                parent_session_id = None
        row = {"session_id": result["session_id"], "user_hash": user,
               "created_at": datetime.now(timezone.utc), "parent_session_id": parent_session_id,
               **summarize(result)}
        conn.execute(delete(practice_sessions).where(practice_sessions.c.session_id == row["session_id"],
                                                     practice_sessions.c.user_hash == user))
        conn.execute(insert(practice_sessions).values(**row))
    return {k: v for k, v in row.items() if k != "user_hash"}


PAGE_SIZE = 200
PROGRESS_POINTS = 500       # newest answers /progress plots; its first, latest and counts are over every row
RETRIES_SHOWN = 100         # newest retries of one answer GET /sessions/{id} lists
# History reads per browser in main's rate window. Progress is 2 reads and is loaded again on every Back to it, an
# opened result 2 (the answer, its follow-ups): one Open-and-Back is 4, so 300 is 75 results reviewed in 10 minutes.
HISTORY_PER_BROWSER = 300
HISTORY_PER_INSTANCE = 3000


def list_for(user: str, limit: int | None = PAGE_SIZE, offset: int = 0, conn=None) -> list[dict]:
    if conn is None:
        with engine().connect() as conn:
            return list_for(user, limit, offset, conn)
    query = (select(practice_sessions).where(practice_sessions.c.user_hash == user)
             .order_by(practice_sessions.c.created_at.desc(), practice_sessions.c.session_id.desc()))
    if offset:
        query = query.offset(offset)
    return [_row(r) for r in conn.execute(query.limit(limit) if limit else query)]


def count_for(user: str, conn=None) -> int:
    if conn is None:
        with engine().connect() as conn:
            return count_for(user, conn)
    return conn.execute(select(func.count()).select_from(practice_sessions)
                        .where(practice_sessions.c.user_hash == user)).scalar_one()


def get(session_id: str, user: str) -> dict | None:
    with engine().connect() as conn:
        r = conn.execute(select(practice_sessions).where(practice_sessions.c.session_id == session_id,
                                                         practice_sessions.c.user_hash == user)).first()
        return _row(r) if r else None


def attempt_chain(session_id: str, user: str) -> list[dict]:
    """First attempt → ... → this one, following parent_session_id (at most 20 steps)."""
    chain, seen, current = [], set(), session_id
    while current and current not in seen and len(chain) < 20:
        seen.add(current)
        row = get(current, user)
        if row is None:
            break
        chain.append(row)
        current = row.get("parent_session_id")
    return list(reversed(chain))


def first_attempt(session_id: str, user: str) -> dict | None:
    """The original answer a retry descends from (itself if it is not a retry)."""
    chain = attempt_chain(session_id, user)
    return chain[0] if chain else None


def retries_of(session_id: str, user: str) -> list[dict]:
    """The newest RETRIES_SHOWN retries of one answer, oldest first."""
    with engine().connect() as conn:
        rows = conn.execute(select(practice_sessions).where(practice_sessions.c.parent_session_id == session_id,
                                                            practice_sessions.c.user_hash == user)
                            .order_by(practice_sessions.c.created_at.desc(), practice_sessions.c.session_id.desc())
                            .limit(RETRIES_SHOWN))
        return [_row(r) for r in reversed(list(rows))]


def progress(user: str) -> dict:
    """One series per metric, oldest first, of the newest PROGRESS_POINTS answers (never every row: a history can
    be long); first → latest and how many answers measured it, over every row, for the summary line."""
    order = (practice_sessions.c.created_at, practice_sessions.c.session_id)
    out = {}
    with engine().connect() as conn:
        # Its reads are separate statements: on Postgres they share one snapshot, so a "Delete my history" committing
        # meanwhile is seen by all of them or none (SQLite, local only, has no such mode: see the check below).
        if conn.dialect.name == "postgresql":
            conn.execution_options(isolation_level="REPEATABLE READ")
        conn.begin()
        rows = list(reversed(list_for(user, limit=PROGRESS_POINTS, conn=conn)))
        total = count_for(user, conn)
        for name, better in METRICS.items():
            column = practice_sessions.c[name]
            where = (practice_sessions.c.user_hash == user) & column.is_not(None)
            count = conn.execute(select(func.count()).select_from(practice_sessions).where(where)).scalar_one()
            first = conn.execute(select(column).where(where).order_by(*order).limit(1)).scalar()
            latest = conn.execute(select(column).where(where).order_by(*(c.desc() for c in order)).limit(1)).scalar()
            if first is None or latest is None:      # deleted between these reads (no snapshot): nothing to compare
                count, first, latest = 0, None, None
            series = [{"session_id": r["session_id"], "created_at": r["created_at"], "value": r[name]}
                      for r in rows if r.get(name) is not None]
            out[name] = {"better": better, "series": series, "first": first, "latest": latest, "count": count,
                         "change": round(latest - first, 2) if count > 1 else None}
        conn.rollback()                              # it only read
    return {"session_count": total, "metrics": out}


def listed_rows(user: str) -> list[tuple]:
    """(session_id, created_at) of each of this user's rows."""
    with engine().connect() as conn:
        return [tuple(r) for r in conn.execute(select(practice_sessions.c.session_id, practice_sessions.c.created_at)
                                               .where(practice_sessions.c.user_hash == user))]


def forget(user: str, ids: list[str] | None = None, rows: list[tuple] | None = None) -> list[str]:
    """Delete this user's rows (only those in `ids`, or only these exact (session_id, created_at) `rows`,
    if given); returns the session ids deleted. With `rows`, a row an answer replaced since it was listed
    stays: its new files weren't deleted, and the row is the only way back to them."""
    where = practice_sessions.c.user_hash == user
    if ids is not None:
        if not ids:
            return []
        where = where & practice_sessions.c.session_id.in_(ids)
    if rows is not None:
        if not rows:
            return []
        where = where & tuple_(practice_sessions.c.session_id, practice_sessions.c.created_at).in_(rows)
    with engine().begin() as conn:
        gone = [r[0] for r in conn.execute(select(practice_sessions.c.session_id).where(where))]
        conn.execute(delete(practice_sessions).where(where))
    return gone


# ---- HTTP ----

def install(app, gateway):
    """Add the history endpoints. `gateway` is main (for the browser's pseudonym and the stored files)."""

    def user_of(request: Request) -> str:
        return gateway.current_user(request)

    def reading(request: Request):
        """History reads have their own budget: a script can't spend the instance on them, and answering many
        questions never blocks the page's Progress."""
        gateway.rate_limit(request, "history", per_browser=HISTORY_PER_BROWSER, per_instance=HISTORY_PER_INSTANCE)

    def owns_files(session_id: str, user: str) -> bool:
        """The folder is still this browser's. After a partial delete (files gone, row kept) another
        browser may have claimed the same typed id: its files are not this row's to show or delete."""
        return gateway.session_owner(session_id) in (None, "?", user)

    def unavailable(exc: Exception):
        print(json.dumps({"severity": "ERROR", "service": "api-service", "stage": "sessions_db",
                          "status": "error", "error": type(exc).__name__}), file=sys.stdout, flush=True)
        return HTTPException(503, "Session history is unavailable right now.")

    @app.get("/sessions")
    def sessions_list(request: Request, offset: int = Query(0, ge=0, le=2**31 - 1)):   # past that: 422, not a DB error
        """This browser's saved answers, newest first: PAGE_SIZE of them from `offset`, and how many there are
        in all (Progress counts every answer, so the page can say so and ask for the older ones)."""
        reading(request)
        user = user_of(request)
        try:
            return {"sessions": list_for(user, offset=offset), "total": count_for(user)}
        except SQLAlchemyError as exc:
            raise unavailable(exc) from exc

    @app.get("/sessions/{session_id}")
    def sessions_get(session_id: str, request: Request):
        """One saved answer: its summary row, the full /analyze result, and its retries."""
        reading(request)
        return saved_answer(session_id, request)

    def saved_answer(session_id: str, request: Request):
        gateway.check_session_id(session_id)
        user = user_of(request)
        try:
            row = get(session_id, user)
            if row is None:
                raise HTTPException(404, "No saved session with that id for this browser.")
            chain, retries = attempt_chain(session_id, user), retries_of(session_id, user)
        except SQLAlchemyError as exc:
            raise unavailable(exc) from exc
        result = gateway.store_read_json(session_id, "result.json") if owns_files(session_id, user) else None
        return {"session": row, "result": result, "attempts": chain, "retries": retries}

    @app.post("/sessions/{session_id}/followups")
    def sessions_followups(session_id: str, request: Request):
        """Exercises and an optional answerable follow-up, private to this browser's saved result."""
        reading(request)
        saved = saved_answer(session_id, request)
        if saved["result"] is None:
            raise HTTPException(404, "The saved analysis for this session is no longer available.")
        return {"followups": exercises(saved["result"], saved["session"])}

    @app.get("/progress")
    def sessions_progress(request: Request):
        """Trends per skill across this browser's sessions."""
        reading(request)
        user = user_of(request)
        try:
            return progress(user)
        except SQLAlchemyError as exc:
            raise unavailable(exc) from exc

    @app.delete("/sessions")
    def sessions_forget(request: Request):
        """Delete this browser's saved history: the rows and each answer's stored result
        (consented calibration measurements have their own withdrawal)."""
        user = user_of(request)
        try:
            rows = listed_rows(user)
        except SQLAlchemyError as exc:
            raise unavailable(exc) from exc
        ids = [sid for sid, _ in rows]

        def drop(session_id) -> bool:
            try:
                if owns_files(session_id, user):      # else only the row goes
                    gateway.delete_session_files(session_id)
                return True
            except Exception as exc:  # keep the row, so deleting again can still reach these files
                print(json.dumps({"severity": "WARNING", "service": "api-service", "stage": "forget_files",
                                  "session_id": session_id, "error": type(exc).__name__}), flush=True)
                return False
        # Files first, then rows: a row is the only way back to its files. Each answer is a few GCS
        # calls; in parallel, a long history still deletes in seconds.
        with ThreadPoolExecutor(max_workers=8) as pool:
            done = [row for row, ok in zip(rows, pool.map(drop, ids)) if ok]
        try:
            gone = forget(user, rows=done)
        except SQLAlchemyError as exc:
            # The files went but the rows stay: each folder must stay this browser's, or another browser
            # could claim a typed id that a row here still names (and its answers could never be saved).
            for sid, _ in done:
                try:
                    gateway.still_ours(sid, user)
                except Exception:
                    pass
            raise unavailable(exc) from exc
        # A row an answer replaced meanwhile stays (forget), and so must its folder's owner: the delete above
        # may have removed owner.json after that answer checked it. Only rows still listed: one another
        # delete (another tab) removed meanwhile has no answer left to own.
        kept = {sid for sid, _ in done} - set(gone)
        if kept:
            try:
                kept &= {sid for sid, _ in listed_rows(user)}
            except SQLAlchemyError:
                pass                    # unsure: keep the owner of each (a stray owner.json is harmless)
        for sid in kept:
            try:
                gateway.still_ours(sid, user)
            except Exception:
                pass
        reply = {"deleted": len(gone)}
        if len(done) < len(ids):
            reply["not_deleted"] = len(ids) - len(done)
        return reply
