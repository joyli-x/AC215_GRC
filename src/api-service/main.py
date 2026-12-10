"""Front desk for the app: serves the web page and calls the audio, visual and RAG services.

The browser only talks to this service. One practice answer is one session:
POST /analyze stores the uploaded video (local sessions folder, or the sessions bucket on
Cloud Run), asks audio and visual to analyze that file, then sends the transcript plus
delivery signals to the RAG evaluator.

Settings (environment variables):
  AUDIO_URL, VISUAL_URL, RAG_URL   where the other services are; https URLs get an identity token
  SESSIONS_DIR                     local folder shared with audio and visual (docker compose)
  SESSIONS_BUCKET                  if set, uploads go to gs://<bucket>/sessions/<id>/raw.<ext> instead
  MOCK=1                           answer from static/sample.json without calling any service
  GAZE_USER_HASH_SALT              secret salt for the pseudonymous user id in consent.json
                                   (Secret Manager on Cloud Run; a fixed dev value in compose)
  DATABASE_URL                     saved sessions (Postgres: compose, and Cloud SQL on Cloud Run);
                                   unset = SQLite in SESSIONS_DIR (tests, bare uvicorn)
  LEARNERS_BUCKET                  practice memory (résumé, JD, rounds); defaults to SESSIONS_BUCKET

Who is who (identity.py): one HttpOnly cookie per browser, set by this service. Saved answers,
progress, practice memory, consent and session-folder ownership all key off it.

Saved sessions and progress (sessions_db.py): every /analyze saves one row per answer;
GET /sessions, GET /sessions/{id}, GET /progress, DELETE /sessions read it back.

Large videos (Cloud Run refuses request bodies over 32 MiB): POST /uploads returns a signed URL,
the page PUTs the video straight into the sessions bucket, then POST /analyze names the upload_id.
Videos are deleted once audio and visual have read them; result.json stays for the history.

Consented gaze training data (docs/gaze_training_data.md): POST /sessions/{id}/consent,
POST /sessions/{id}/calibration and POST /consent/withdraw.
"""
import asyncio
import base64
import collections
import contextlib
import contextvars
import hashlib
import hmac
import json
import math
import os
import re
import shutil
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from google.api_core.exceptions import NotFound, PreconditionFailed

import identity
import learner_store
import practice
import sessions_db
from sqlalchemy.exc import IntegrityError

AUDIO_URL = os.environ.get("AUDIO_URL", "http://localhost:8002")    # the ports the service READMEs use
VISUAL_URL = os.environ.get("VISUAL_URL", "http://localhost:8003")
RAG_URL = os.environ.get("RAG_URL", "http://localhost:8090")
SESSIONS_DIR = Path(os.environ.get("SESSIONS_DIR", "sessions"))
SESSIONS_BUCKET = os.environ.get("SESSIONS_BUCKET", "")
LEARNERS_BUCKET = os.environ.get("LEARNERS_BUCKET", "")
MOCK = os.environ.get("MOCK", "") == "1"
DEV_SALT = "dev-salt-not-for-production"
GAZE_USER_HASH_SALT = os.environ.get("GAZE_USER_HASH_SALT", DEV_SALT)
if os.environ.get("K_SERVICE") and GAZE_USER_HASH_SALT == DEV_SALT:
    # On Cloud Run the pseudonyms must not be computable from a public constant.
    raise RuntimeError("GAZE_USER_HASH_SALT is not set (Secret Manager: gaze-user-hash-salt)")
GAZE_TARGETS = {"camera", "screen_script", "desk_note", "top_left", "top_right", "bottom_left", "bottom_right"}
CONSENT_SCHEMA = 1
STATIC_DIR = Path(__file__).parent / "static"
# Audio and visual on CPU take about 1-2x the clip length, so allow long calls.
TIMEOUT = httpx.Timeout(900, connect=5)
# Always used with fullmatch. No leading "_": locally SESSIONS_DIR/_learners holds every browser's
# practice memory, so a session id must never name it.
SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi"}
UPLOAD_ID = re.compile(r"[a-f0-9]{32}\.(mp4|mov|webm|mkv|avi)")
UPLOAD_MAX_BYTES = 500 * 1024 * 1024
UPLOAD_SIZE_RANGE = f"1,{UPLOAD_MAX_BYTES}"
UPLOAD_TTL_S = 1800
UPLOAD_MAX_AGE_S = 6 * 3600   # a staged upload older than this is refused (refuse_stale); markers live >= 1 day
# Files a session folder keeps after "Delete my history": consented training data has its own withdrawal.
TRAINING_FILES = {"consent.json", "gaze_task.json", "calibration_evaluate.parquet"}
# Requests that cost model time (Gemini, Whisper, MediaPipe), per browser and per instance.
RATE_WINDOW_S = 600
RATE_PER_BROWSER = int(os.environ.get("RATE_PER_BROWSER", "60"))
RATE_PER_INSTANCE = int(os.environ.get("RATE_PER_INSTANCE", "400"))
# Analyses (and calibrations) running at once: one hold a Cloud Run request slot for minutes. Per browser, and
# per instance below its 10-slot concurrency, so short calls (GET /me, /health, history) still find a slot. Above
# Cloud Run's scale-out target (60% of concurrency, 6): at 6 a full instance read as correctly sized, so the next
# analysis was refused while no second instance ever started.
RUNNING_PER_BROWSER = int(os.environ.get("RUNNING_PER_BROWSER", "2"))
RUNNING_PER_INSTANCE = int(os.environ.get("RUNNING_PER_INSTANCE", "8"))
BUSY_RETRY_AFTER_S = 10                # the instance-busy 429's Retry-After: the page tries again (a new instance)
# How long an analysis waits for audio or visual when all their instances are busy (Cloud Run's 429): within
# the request's time, before the half is reported unavailable.
BUSY_WAIT_S = float(os.environ.get("BUSY_WAIT_S", "600"))
MOCK_NO_ROUNDS = "Practice rounds aren't available in this demo (mock mode). Choose or type a question instead."
_sleep = asyncio.sleep                     # tests replace it
HEALTH_TTL_S = 120          # how long an all-"ok" probe is reused
HEALTH_RETRY_S = 15         # a "down" or "starting" answer is re-checked sooner, so a recovered service shows up fast

@contextlib.asynccontextmanager
async def lifespan(_app):
    # Connect to the history database before taking requests (bounded by sessions_db.WARM_S): a new instance's
    # first request would otherwise wait DB_WAIT_S, read history as down and save its answer nowhere.
    await asyncio.get_running_loop().run_in_executor(_db_threads, sessions_db.warm)
    yield


app = FastAPI(title="api-service", description=__doc__, lifespan=lifespan)
MEMORY_TOO_LARGE = ("Your practice memory has grown too large to load or save. Delete it in Settings "
                    "(Delete practice memory) to start fresh.")


@app.exception_handler(learner_store.TooLarge)
async def memory_too_large(_request: Request, _exc: Exception):
    # "reason" tells the page this 413 from a body too large (nginx's limit, with no reason): it says what to do.
    return JSONResponse({"detail": MEMORY_TOO_LARGE, "reason": "memory_too_large"}, status_code=413)
REQUEST_ID = contextvars.ContextVar("request_id", default="")


# ---- logging: one JSON line per stage (Cloud Logging parses these into fields) ----

def log_stage(session_id: str, stage: str, started: float, status: str = "ok", error: str | None = None):
    line = {
        "severity": "INFO" if status == "ok" else "ERROR",
        "session_id": session_id, "service": "api-service", "stage": stage,
        "request_id": REQUEST_ID.get(),
        "duration_ms": int((time.monotonic() - started) * 1000), "status": status, "error": error,
    }
    print(json.dumps(line), file=sys.stdout, flush=True)


# ---- request size: only the two video routes take big bodies ----

MAX_JSON_BODY = 512 * 1024                 # résumé + job description at their limits fit several times over
MULTIPART_SLACK = 1024 * 1024              # a video form's fields and part headers, besides the video itself


def video_body_max() -> int:
    """The largest /analyze or calibration body. FastAPI parses every form field into memory before the route
    runs, so this also bounds what junk fields can hold. With a bucket the page sends a video over 30 MiB by
    signed URL (Cloud Run refuses bodies over 32 MiB anyway); only local compose takes a whole video inline."""
    return 33 * 1024 * 1024 if SESSIONS_BUCKET else UPLOAD_MAX_BYTES + MULTIPART_SLACK


class LimitBodies:
    """413 for a body over MAX_JSON_BODY on every route but /analyze and calibration (multipart, spooled to
    disk; those are capped at video_body_max). The rest is JSON parsed in memory: two 32 MiB bodies could exhaust an instance and kill the
    analyses running on it. A plain ASGI middleware, so it also counts a body sent without Content-Length.
    It reads the (small) body itself before the route runs: FastAPI turns any error raised while it reads a
    model's body into a 400, so a refusal raised from inside the route's reads wouldn't arrive as a 413.
    Added before request_trace, so it runs inside it: a 413 is logged as one, with its X-Request-ID."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        too_large = JSONResponse({"detail": "Request body too large."}, status_code=413)
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if path == "/analyze" or (path.startswith("/sessions/") and path.endswith("/calibration")):
            return await self.video(scope, receive, send, declared, too_large)
        if declared.isdigit() and int(declared) > MAX_JSON_BODY:
            return await too_large(scope, receive, send)
        chunks, seen = [], 0
        while True:
            message = await receive()
            if message["type"] != "http.request":            # the client left: answer anyway, so it logs as a 4xx
                return await JSONResponse({"detail": "The request was closed before its body arrived."},
                                          status_code=400)(scope, receive, send)
            chunks.append(message.get("body", b""))
            seen += len(chunks[-1])
            if seen > MAX_JSON_BODY:
                return await too_large(scope, receive, send)
            if not message.get("more_body", False):
                break
        pending = [{"type": "http.request", "body": b"".join(chunks), "more_body": False}]

        async def replay():
            return pending.pop() if pending else await receive()
        await self.app(scope, replay, send)

    async def video(self, scope, receive, send, declared, too_large):
        """The video routes' bodies stream through (spooled to disk, never held whole), counted as they come: past
        video_body_max the parser is told the client left, and whatever it answers becomes this 413."""
        limit = video_body_max()
        if declared.isdigit() and int(declared) > limit:
            return await too_large(scope, receive, send)
        state = {"seen": 0, "over": False, "replied": False}

        async def counted():
            message = await receive()
            if message["type"] == "http.request":
                state["seen"] += len(message.get("body", b""))
                if state["seen"] > limit:
                    state["over"] = True
                    return {"type": "http.disconnect"}
            return message

        async def reply(message):
            if not state["over"]:
                return await send(message)
            if not state["replied"]:
                state["replied"] = True
                await too_large(scope, receive, send)
        try:
            await self.app(scope, counted, reply)
        except Exception:
            if not state["over"]:
                raise
        if state["over"] and not state["replied"]:
            await too_large(scope, receive, send)


app.add_middleware(LimitBodies)


@app.middleware("http")
async def request_trace(request: Request, call_next):
    supplied = request.headers.get("X-Request-ID", "")
    rid = supplied if SESSION_ID.fullmatch(supplied) else uuid.uuid4().hex
    token = REQUEST_ID.set(rid)
    started = time.monotonic()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = rid
        # Replies carry résumés, transcripts and feedback: none may outlive a delete in the browser's disk cache.
        response.headers.setdefault("Cache-Control", "no-store")
        return response
    finally:
        # A refused request (4xx) is the caller's problem, not an outage: WARNING keeps ERROR alerts meaningful.
        severity = "INFO" if status < 400 else "WARNING" if status < 500 else "ERROR"
        print(json.dumps({"severity": severity, "service": "api-service",
            "stage": "request", "request_id": rid, "endpoint": request.url.path,
            "duration_ms": round((time.monotonic() - started) * 1000),
            "status": "ok" if status < 400 else "error", "http_status": status}), flush=True)
        REQUEST_ID.reset(token)


identity.install(app)


def current_user(request: Request) -> str:
    """The pseudonym of this request's browser (cookie identity.COOKIE)."""
    return user_hash(identity.token(request))


# ---- rate limit: requests that spend model time ----

_hits: dict[str, collections.deque] = {}
_hits_lock = threading.Lock()        # rate_limit also runs in worker threads (sync routes, asyncio.to_thread)
_running: dict[str, int] = {}        # analyses running now, per browser and "*" for this instance (same lock)


def _running_key(request: Request) -> str:
    # Cookieless requests get a new identity each time: like rate_limit, they share one key.
    return "new-browser" if getattr(request.state, "browser_fresh", True) else current_user(request)


def _room(key: str):
    if _running.get(key, 0) >= RUNNING_PER_BROWSER:
        raise HTTPException(429, f"This browser already has {RUNNING_PER_BROWSER} answers being analyzed. "
                                 "Wait for one to finish, then try again.")
    if _running.get("*", 0) >= RUNNING_PER_INSTANCE:
        raise HTTPException(429, "The server is busy analyzing other answers. Try again in a few minutes.",
                            headers={"Retry-After": str(BUSY_RETRY_AFTER_S)})


def check_room(request: Request):
    """429 now, before a direct upload is PUT, if its /analyze would be refused by `running`."""
    with _hits_lock:
        _room(_running_key(request))


@contextlib.contextmanager
def running(request: Request):
    """Hold one of this browser's (and this instance's) analysis places for the request's whole life: a script
    can't fill every request slot with minutes-long analyses and lock everyone else out of the API."""
    key = _running_key(request)
    with _hits_lock:
        _room(key)
        for k in (key, "*"):
            _running[k] = _running.get(k, 0) + 1
    try:
        yield
    finally:
        with _hits_lock:
            for k in (key, "*"):
                _running[k] -= 1
                if not _running[k]:
                    del _running[k]


def rate_limit(request: Request, kind: str = "model", per_browser: int | None = None,
               per_instance: int | None = None, who: str | None = None):
    """429 once a browser (or this instance overall) has made too many requests of one kind in
    RATE_WINDOW_S. The page is public, so this caps what one tab or one script can spend. Kinds have
    separate budgets: answering 60 questions must not stop anyone from withdrawing consent."""
    now = time.monotonic()
    # A request that sent no cookie gets a brand-new identity every time, so its own bucket would never
    # fill: all of them share one, and a cookieless script can't use up the whole instance alone.
    if who is None:
        who = "new-browser" if getattr(request.state, "browser_fresh", True) else current_user(request)
    limits = ((f"{kind}:{who}", per_browser or RATE_PER_BROWSER), (f"{kind}:*", per_instance or RATE_PER_INSTANCE))
    with _hits_lock:
        _count(now, limits)


def _count(now: float, limits):
    """rate_limit's check and count; the caller holds _hits_lock."""
    if len(_hits) > 10000:                                   # forget idle browsers, before any 429 too
        for key in [k for k, q in _hits.items() if not k.endswith(":*") and (not q or now - q[-1] > RATE_WINDOW_S)]:
            del _hits[key]
    for key, limit in limits:
        q = _hits.get(key)                                   # a refused request adds no key
        while q and now - q[0] > RATE_WINDOW_S:
            q.popleft()
        if q is not None and len(q) >= limit:
            if key.endswith(":*"):                           # everyone's budget, not this browser's
                raise HTTPException(429, "The server is handling too many requests right now. Try again in a few minutes.")
            raise HTTPException(429, "Too many requests from this browser right now. Wait a few minutes and try again.")
    for key, _ in limits:
        _hits.setdefault(key, collections.deque()).append(now)


# ---- storage: local folder (compose) or the sessions bucket (Cloud Run) ----

_client_lock = threading.Lock()
_client = None


def storage_client():
    """One storage client per process. Building one asks the metadata server for credentials and the
    project (blocking HTTP), so it isn't done again on every call, or on the event loop each time."""
    global _client
    with _client_lock:
        if _client is None:
            from google.cloud import storage  # imported here so local runs and tests need no GCP library
            _client = storage.Client()
        return _client


def _bucket():
    return storage_client().bucket(SESSIONS_BUCKET)


def bucket_write(name: str, data: bytes):
    _bucket().blob(name).upload_from_string(data)


def bucket_read(name: str) -> bytes | None:
    try:
        return _bucket().blob(name).download_as_bytes()
    except NotFound:
        return None


def bucket_delete(name: str):
    """Deleting what is already gone (another request, or this delete's own retried call) is fine."""
    try:
        _bucket().blob(name).delete()
    except NotFound:
        pass


def bucket_list(prefix: str, match_glob: str | None = None) -> list[str]:
    return [b.name for b in _bucket().list_blobs(prefix=prefix, match_glob=match_glob)]


def bucket_create(name: str, data: bytes) -> bool:
    """Write only if the object doesn't exist yet (generation 0); False if someone else's does. The client
    retries a lost response, and the retry of a write that went through fails its own precondition: an
    object holding exactly our bytes is ours (callers that must tell two writers apart put a nonce in it)."""
    try:
        _bucket().blob(name).upload_from_string(data, if_generation_match=0)
        return True
    except PreconditionFailed:
        return bucket_read(name) == data


def bucket_upload(name: str, fileobj):
    """Stream a file object into the bucket (no full copy in memory: a resumable upload reads one chunk at a
    time, 100 MiB by default, so the chunk is set small)."""
    blob = _bucket().blob(name)
    blob.chunk_size = 8 * 1024 * 1024
    blob.upload_from_file(fileobj, rewind=True)


# The same four operations on a session's folder, whichever storage is configured.

def store_write(session_id: str, name: str, data: bytes) -> str:
    """Write one file into the session's folder and return its address (gs:// or local path)."""
    if SESSIONS_BUCKET:
        key = f"sessions/{session_id}/{name}"
        bucket_write(key, data)
        return f"gs://{SESSIONS_BUCKET}/{key}"
    session_dir = SESSIONS_DIR / session_id
    session_dir.mkdir(parents=True, exist_ok=True)
    (session_dir / name).write_bytes(data)
    return str(session_dir / name)


def store_stream(session_id: str, name: str, fileobj) -> str:
    """store_write for a file object, streamed (an upload's spooled file). A store that fails part-way removes
    what it wrote, as save_upload does: nothing else would ever reach that clip (no row, no media to delete)."""
    if SESSIONS_BUCKET:
        key = f"sessions/{session_id}/{name}"
        try:
            bucket_upload(key, fileobj)
        except BaseException:              # it may have landed all the same
            try:
                bucket_delete(key)
            except Exception:
                pass
            raise
        return f"gs://{SESSIONS_BUCKET}/{key}"
    session_dir = SESSIONS_DIR / session_id
    session_dir.mkdir(parents=True, exist_ok=True)
    fileobj.seek(0)
    try:
        with open(session_dir / name, "wb") as out:
            shutil.copyfileobj(fileobj, out)
    except BaseException:
        (session_dir / name).unlink(missing_ok=True)
        raise
    return str(session_dir / name)


def store_read_json(session_id: str, name: str) -> dict | None:
    if SESSIONS_BUCKET:
        raw = bucket_read(f"sessions/{session_id}/{name}")
    else:
        path = SESSIONS_DIR / session_id / name
        raw = path.read_bytes() if path.exists() else None
    return json.loads(raw) if raw else None


def store_delete(session_id: str, name: str):
    if SESSIONS_BUCKET:
        bucket_delete(f"sessions/{session_id}/{name}")
    else:
        (SESSIONS_DIR / session_id / name).unlink(missing_ok=True)


def store_sessions_with(name: str) -> list[str]:
    """Session ids whose folder holds `name` (e.g. consent.json)."""
    if SESSIONS_BUCKET:
        suffix = "/" + name
        # The glob is applied by GCS, so this doesn't page through every video and result in the bucket.
        keys = bucket_list("sessions/", match_glob=f"sessions/*/{name}")
        return sorted(k.split("/")[1] for k in keys if k.endswith(suffix) and k.count("/") == 2)
    if not SESSIONS_DIR.exists():
        return []
    return sorted(p.name for p in SESSIONS_DIR.iterdir() if (p / name).exists())


def store_files(session_id: str) -> list[str]:
    """Every file in the session's folder, relative to it (e.g. "result.json", "out/frames.parquet")."""
    if SESSIONS_BUCKET:
        prefix = f"sessions/{session_id}/"
        return [k[len(prefix):] for k in bucket_list(prefix)]
    folder = SESSIONS_DIR / session_id
    if not folder.is_dir():
        return []
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*")
                  if p.is_file() and not p.name.startswith(CREATING))


CREATING = ".creating-"                    # store_create_json's file while it is written (local store only)


def store_create_json(session_id: str, name: str, obj: dict) -> bool:
    """Write the file only if it doesn't exist yet; False if someone else already wrote it."""
    data = json.dumps(obj, indent=1).encode()
    if SESSIONS_BUCKET:
        return bucket_create(f"sessions/{session_id}/{name}", data)
    folder = SESSIONS_DIR / session_id
    folder.mkdir(parents=True, exist_ok=True)
    # Written whole first, then linked into place (a link fails if the name exists): an open("xb") file would be
    # visible empty until closed, and a reader then takes a held lock for a crashed one, or an owner.json for none.
    tmp = folder / f"{CREATING}{uuid.uuid4().hex}"
    tmp.write_bytes(data)
    try:
        os.link(tmp, folder / name)
        return True
    except FileExistsError:
        return False
    finally:
        tmp.unlink(missing_ok=True)


def session_owner(session_id: str) -> str | None:
    """The user_hash that owns a session folder, "?" for an older folder with data but no owner
    on record, or None if the id is unused."""
    owner = store_read_json(session_id, "owner.json")
    if owner:
        return owner.get("user_hash") or "?"
    consent = store_read_json(session_id, "consent.json")     # folders from before owner.json
    if consent and consent.get("user_hash"):
        return consent["user_hash"]
    return "?" if store_files(session_id) else None


def claim_session(session_id: str, user: str) -> bool:
    """The first browser to use a session id owns it; anyone else gets 409. A session id typed into
    the page (or reused by a script) can't overwrite, read or re-consent someone else's answer.
    True when this call made the claim (owner.json is new)."""
    owner = session_owner(session_id)
    if owner is None:
        # The nonce makes exactly one of two concurrent claims (the same browser's, say) the claimer: on GCS
        # identical bytes would read as each one's own write (bucket_create).
        if store_create_json(session_id, "owner.json", {"user_hash": user, "claimed_by": uuid.uuid4().hex}):
            return True
        owner = session_owner(session_id)                    # lost a race: whoever won owns it
    if owner != user:
        # The page adds where to change it ("Clear the Session ID under Advanced").
        raise HTTPException(409, "That session ID is already used by another browser.")
    return False


def delete_session_files(session_id: str):
    """Delete an answer's stored files. Consented training data stays (it has its own withdrawal),
    and so does owner.json while any of it does."""
    names = store_files(session_id)
    keep = {n for n in names if n in TRAINING_FILES}
    # owner.json last, so only once the rest is gone: after a partial failure the folder is still this
    # browser's, and both its next delete and its next answer under the same id still work.
    for name in sorted(names, key=lambda n: n == "owner.json"):
        if name in keep or (keep and name == "owner.json"):
            continue
        store_delete(session_id, name)
    if not SESSIONS_BUCKET and not keep:      # empty folders only: an answer may have written one meanwhile
        folder = SESSIONS_DIR / session_id
        for d in sorted((p for p in folder.rglob("*") if p.is_dir()), reverse=True) + [folder]:
            try:
                d.rmdir()
            except OSError:
                pass


def delete_media(uri: str):
    """Delete an uploaded video once audio and visual have read it: the page tells users videos
    aren't kept (index.html), and nothing downstream needs them afterwards."""
    try:
        if uri.startswith("gs://"):
            bucket_delete(uri.split("/", 3)[3])
        else:
            Path(uri).unlink(missing_ok=True)
    except Exception as exc:  # never fail an answer because cleanup failed; the log shows it
        print(json.dumps({"severity": "WARNING", "service": "api-service", "stage": "delete_media",
                          "error": type(exc).__name__}), flush=True)


def save_upload(session_id: str, ext: str, fileobj) -> str:
    """Store the video and return the address audio and visual should read it from."""
    if SESSIONS_BUCKET:
        name = f"sessions/{session_id}/raw-{uuid.uuid4().hex[:8]}{ext}"
        try:
            bucket_upload(name, fileobj)
        except BaseException:              # it may have landed all the same: nothing would ever reach it
            try:
                bucket_delete(name)
            except Exception:
                pass
            raise
        return f"gs://{SESSIONS_BUCKET}/{name}"
    # A name of its own per request, as in the bucket: two runs for one session never share a file.
    session_dir = SESSIONS_DIR / session_id
    session_dir.mkdir(parents=True, exist_ok=True)
    media_path = session_dir / f"raw-{uuid.uuid4().hex[:8]}{ext}"
    try:
        with media_path.open("wb") as f:
            shutil.copyfileobj(fileobj, f)
    except BaseException:                  # a partial file: nothing would ever reach it
        media_path.unlink(missing_ok=True)
        raise
    return str(media_path)


_local_results = threading.Lock()         # local store: a result's compare and delete as one step


def save_result(session_id: str, result: dict) -> str:
    """Write result.json; returns the text written."""
    text = json.dumps(result, indent=1)
    if SESSIONS_BUCKET:
        bucket_write(f"sessions/{session_id}/result.json", text.encode())
    else:
        with _local_results:
            (SESSIONS_DIR / session_id).mkdir(parents=True, exist_ok=True)
            (SESSIONS_DIR / session_id / "result.json").write_text(text)
    return text


def drop_own_result(session_id: str, written: str | None):
    """Delete result.json only while it is the one this run wrote: in a practice folder another run of the same
    attempt may have saved its own since."""
    if written is None:
        return
    try:
        if SESSIONS_BUCKET:                 # the delete names the generation compared, never a newer one
            blob = _bucket().get_blob(f"sessions/{session_id}/result.json")
            if blob is not None and blob.download_as_bytes(if_generation_match=blob.generation) == written.encode():
                blob.delete(if_generation_match=blob.generation)
            return
        with _local_results:
            path = SESSIONS_DIR / session_id / "result.json"
            if path.exists() and path.read_bytes() == written.encode():
                path.unlink(missing_ok=True)
    except (NotFound, PreconditionFailed):
        pass                                # gone, or another run's result is there now: keep it
    except Exception as exc:
        log_stage(session_id, "cleanup", time.monotonic(), "error", type(exc).__name__)


# ---- direct uploads: browser -> signed URL -> uploads/<user>/<upload_id>, then /analyze ----

_signing_creds = None
_signing_lock = threading.Lock()      # requests sign in worker threads: one creates and refreshes the credentials


def staged_key(user: str, upload_id: str) -> str:
    """Where a browser's direct upload waits. The folder comes from the caller's own identity, so a
    browser can only ever analyze its own uploads."""
    return f"uploads/{user[:32]}/{upload_id}"


def signed_put_url(key: str, content_type: str) -> str:
    """A V4 signed URL for one PUT. On Cloud Run the runtime service account has no private key,
    so the signature comes from the IAM signBlob API (roles/iam.serviceAccountTokenCreator on itself)."""
    global _signing_creds
    import google.auth
    import google.auth.transport.requests

    # Create, refresh and read the credentials under one lock, then sign with what was read: another request
    # can't swap in a fresh, unrefreshed object between the refresh and the read (email 'default', no token).
    with _signing_lock:
        if _signing_creds is None:
            _signing_creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        creds = _signing_creds
        if not creds.valid:
            creds.refresh(google.auth.transport.requests.Request())
        extra = {}
        if not hasattr(creds, "sign_bytes"):                # no key file: sign through IAM
            extra = {"service_account_email": creds.service_account_email, "access_token": creds.token}
    # The size range is part of the signature, so GCS itself refuses a bigger body (the page sends
    # exactly the headers POST /uploads returns).
    return _bucket().blob(key).generate_signed_url(version="v4", method="PUT", content_type=content_type,
                                                    headers={"x-goog-content-length-range": UPLOAD_SIZE_RANGE},
                                                    expiration=timedelta(seconds=UPLOAD_TTL_S), **extra)


def take_staged_upload(user: str, upload_id: str, session_id: str) -> tuple[str, str, int]:
    """Move a finished direct upload into the session folder. Returns (gs:// URI, md5, size)."""
    blob = _bucket().blob(staged_key(user, upload_id))
    try:
        blob.reload()
    except NotFound:
        raise HTTPException(422, "That upload wasn't found (it may have expired). Upload the video again.")
    refuse_stale(blob)
    if not blob.size:
        raise HTTPException(422, "That upload is empty. Upload the video again.")
    # The signed URL can't forbid an extra Content-Encoding header: a gzip object 500 MB in the bucket could
    # unpack to far more in audio's and visual's in-memory /tmp. A video is never sent encoded.
    if (blob.content_encoding or "identity").lower() != "identity":
        blob.delete()
        raise HTTPException(422, "That upload was sent compressed. Upload the video file as it is.")
    if blob.size > UPLOAD_MAX_BYTES:
        blob.delete()
        raise HTTPException(413, "That video is larger than 500 MB.")
    # Its ticket was spent when /analyze found it (staged_upload), before anything was claimed or read.
    ext = "." + upload_id.rsplit(".", 1)[1]
    target = f"sessions/{session_id}/raw-{uuid.uuid4().hex[:8]}{ext}"
    bucket = _bucket()
    # Copy exactly the generation whose size was checked: a PUT that replaced it since gets 412.
    # if_generation_match=0 (the target name is new) lets the client retry a copy a transient error broke;
    # a retry whose first try had landed then fails that precondition, and the copy is there: ours.
    try:
        bucket.copy_blob(blob, bucket, target, if_generation_match=0, if_source_generation_match=blob.generation)
    except PreconditionFailed:
        copied = bucket.get_blob(target)
        if copied is None or copied.md5_hash != blob.md5_hash:
            raise HTTPException(409, "That upload changed while it was being read. Upload the video again.")
    except NotFound:                       # taken (and deleted) by another request meanwhile
        raise HTTPException(422, "That upload wasn't found (it may have expired). Upload the video again.")
    except BaseException:
        # Any other failure: the server may have copied it all the same (only the reply was lost). Nothing
        # would ever reach that copy (no row, no media to delete): remove it before giving up.
        try:
            bucket.blob(target).delete()
        except Exception:
            pass
        raise
    # The copy is ours (the marker says so). Gone already: our own retried delete went through. A newer
    # generation: someone PUT again meanwhile; analyze() drops that one too, it is never analyzed. Any other
    # error: the copy is made, so go on; analyze() tries to drop the staged object again at the end.
    try:
        blob.delete(if_generation_match=blob.generation)
    except (NotFound, PreconditionFailed):
        pass
    except Exception as exc:
        print(json.dumps({"severity": "WARNING", "service": "api-service", "stage": "upload_take",
                          "session_id": session_id, "error": type(exc).__name__}), flush=True)
    return f"gs://{SESSIONS_BUCKET}/{target}", blob.md5_hash or "", blob.size


ALREADY_ANALYZED = "That upload was already analyzed."


def ext_of(name: str | None) -> str:
    """A file name's extension, read the way the page reads it: '.mp4' for '.mp4' too (Path('.mp4').suffix is '')."""
    m = re.search(r"\.[^./\\]+$", name or "")
    return m.group(0).lower() if m else ""


def staged_upload(user: str, upload_id: str):
    """This browser's direct upload, not yet analyzed: its blob (metadata loaded), else 409 or 422. Finding it
    spends its ticket. Each upload_id is analyzed once: its signed URL stays valid for UPLOAD_TTL_S and could put a
    video there again, and /analyze doesn't charge a direct upload (POST /uploads did), so an /analyze refused later
    (a round or question that isn't there, a compressed upload) must not leave it reusable, or one ticket would buy
    any number of round lookups and claims. The page uploads anew after any answer (analyze() drops the upload
    however it ends). Whoever creates the marker first wins (the uploads/ lifecycle rule removes markers after a
    day; refuse_stale refuses any upload old enough to outlive its marker)."""
    if upload_taken(user, upload_id):
        raise HTTPException(409, ALREADY_ANALYZED)
    blob = _bucket().blob(staged_key(user, upload_id))
    try:
        blob.reload()
    except NotFound:
        raise HTTPException(422, "That upload wasn't found (it may have expired). Upload the video again.")
    refuse_stale(blob)
    if not bucket_create(staged_key(user, upload_id) + ".taken", uuid.uuid4().hex.encode()):
        raise HTTPException(409, ALREADY_ANALYZED)
    return blob


def refuse_stale(blob):
    """The .taken marker is the only thing that stops a second analysis, and the uploads/ lifecycle removes it
    a day or so after it was made. The signed URL can PUT the same upload again for UPLOAD_TTL_S after the
    ticket, so a copy put back then is at least ~a day old by the time its marker can be gone: refusing any
    upload older than UPLOAD_MAX_AGE_S means one ticket is analyzed once. A real upload is analyzed minutes
    after its PUT."""
    made = blob.time_created
    if made and datetime.now(timezone.utc) - made > timedelta(seconds=UPLOAD_MAX_AGE_S):
        try:
            blob.delete()
        except Exception:
            pass
        raise HTTPException(422, "That upload has expired. Upload the video again.")


def upload_taken(user: str, upload_id: str) -> bool:
    return bucket_read(staged_key(user, upload_id) + ".taken") is not None


def drop_staged_upload(user: str, upload_id: str):
    try:
        bucket_delete(staged_key(user, upload_id))
    except Exception:
        pass


# ---- calling the other services (private on Cloud Run: identity token per call) ----

def fetch_id_token(audience: str) -> str:
    import google.auth.transport.requests
    import google.oauth2.id_token

    return google.oauth2.id_token.fetch_id_token(google.auth.transport.requests.Request(), audience)


_tokens: dict[str, tuple[str, float]] = {}


async def auth_headers(url: str, session_id: str = "") -> dict:
    """Request/session ids for tracing, plus an identity token for api-service's own
    service account when the target is an https (private Cloud Run) service."""
    headers = {"X-Request-ID": REQUEST_ID.get()}
    if session_id:
        headers["X-Session-ID"] = session_id
    if url.startswith("https://"):
        audience = "https://" + url.split("/", 3)[2]
        token, expires = _tokens.get(audience, ("", 0.0))
        if time.monotonic() >= expires:
            token = await asyncio.to_thread(fetch_id_token, audience)
            _tokens[audience] = (token, time.monotonic() + 50 * 60)  # tokens last 60 min
        headers["Authorization"] = f"Bearer {token}"
    return headers


class ServiceError(Exception):
    def __init__(self, service: str, detail: str, status_code: int | None = None, payload=None):
        super().__init__(f"{service} service failed: {detail}")
        self.service = service
        self.status_code = status_code
        self.payload = payload


async def post_json(service: str, url: str, payload: dict) -> dict:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            r = await client.post(url, json=payload, headers=await auth_headers(url, payload.get("session_id", "")))
    except Exception as e:  # httpx errors, or no identity token available
        raise ServiceError(service, f"unreachable ({type(e).__name__})") from e
    if r.status_code != 200:
        try:
            body = r.json()
        except ValueError:
            body = None
        raise ServiceError(service, f"HTTP {r.status_code}", r.status_code, body)
    try:
        body = r.json()
        if not isinstance(body, dict):
            raise ValueError("Expected object")
        return body
    except ValueError as exc:
        raise ServiceError(service, "Invalid JSON response") from exc


def unknown_question(e: ServiceError) -> bool:
    """RAG's 404 for a question_id its bank doesn't have."""
    return e.status_code == 404 and isinstance(e.payload, dict) and e.payload.get("error") == "Unknown question_id"


async def call(service: str, session_id: str, url: str, payload: dict) -> dict:
    """post_json with a stage log line. Audio and visual answering 429 are waited for (see BUSY_WAIT_S)."""
    started, delay = time.monotonic(), 2.0
    while True:
        try:
            result = await post_json(service, url, payload)
            break
        except ServiceError as e:
            # Cloud Run's 429: every instance of that service is busy (visual runs 3 videos at once, while up
            # to 18 analyses may run here). The request never reached it, so send it again a little later rather
            # than lose that half of the answer; within BUSY_WAIT_S.
            if (service in ("audio", "visual") and e.status_code == 429
                    and time.monotonic() - started + delay <= BUSY_WAIT_S):
                await _sleep(delay)
                delay = min(delay * 2, 30.0)
                continue
            log_stage(session_id, service, started, "error", str(e))
            raise
    log_stage(session_id, service, started)
    return result


async def service_status(url: str) -> str:
    try:
        # Private Cloud Run services scale to zero; a cold start of audio/visual can take ~30 s.
        async with httpx.AsyncClient(timeout=httpx.Timeout(40, connect=10)) as client:
            r = await client.get(f"{url}/health", headers=await auth_headers(url))
        if r.status_code == 429:           # Cloud Run: every instance is busy (visual takes one video each)
            return "busy"
        return "ok" if r.status_code == 200 else f"HTTP {r.status_code}"
    except httpx.TimeoutException:
        return "starting"
    except Exception:
        return "down"


# /health is polled by every open page. Audio and visual take one request per instance, so a probe
# during an analysis would start a second 4 GiB instance: probe at most every HEALTH_TTL_S, never
# while this instance is analyzing, and share one probe between concurrent callers.
_health = {"at": -1e9, "states": None, "task": None}
_busy = {"n": 0}


HEALTH_WAIT_S = 4.0                 # /health answers within this; a slow probe or check goes on behind it


async def downstream_states() -> tuple:
    states = _health["states"]
    ttl = HEALTH_TTL_S if states and all(x == "ok" for x in states) else HEALTH_RETRY_S
    fresh = time.monotonic() - _health["at"] < ttl
    if states is not None and fresh:
        return states
    if _busy["n"] > 0:
        # No probe while analyzing: it would wake concurrency-1 services. A stale "ok" stays; anything else
        # may be long over (this instance's own calls are going through), so it reads "busy".
        return tuple(x if x == "ok" else "busy" for x in states) if states else ("busy",) * 3
    task = _health["task"]
    if task is None:
        async def probe():
            try:
                states = await asyncio.gather(*(service_status(u) for u in (AUDIO_URL, VISUAL_URL, RAG_URL)))
                _health.update(at=time.monotonic(), states=tuple(states))
            finally:
                _health["task"] = None
        task = _health["task"] = asyncio.ensure_future(probe())
    try:
        await asyncio.wait_for(asyncio.shield(task), HEALTH_WAIT_S)
    except asyncio.TimeoutError:          # a cold service can take 40 s to answer: say so now, not then
        return states or ("starting",) * 3
    return _health["states"] or ("down",) * 3


def delivery_signals(audio: dict, visual: dict) -> dict:
    """The measured numbers the evaluator may talk about under delivery feedback."""
    m = audio.get("metrics", {})
    windows = visual.get("windows", [])
    visible = [w for w in windows if w["face_visible"] and w["gaze_on_camera_ratio"] is not None]
    gaze = sum(w["gaze_on_camera_ratio"] for w in visible) / len(visible) if visible else None
    return {
        "speaking_rate_wpm": m.get("speaking_rate_wpm"),
        "filler_count": m.get("filler_count"),
        "pause_count": m.get("pause_count"),
        "long_pause_count": m.get("long_pause_count"),
        "pitch_std_semitones": m.get("pitch_std_semitones"),
        "gaze_on_camera_ratio_mean": round(gaze, 2) if gaze is not None else None,
        "face_visible_ratio": round(len(visible) / len(windows), 2) if windows else None,
        "video_quality_flags": visual.get("quality_flags", []),
    }


def new_session_id() -> str:
    return datetime.now(timezone.utc).strftime("s%Y%m%dT%H%M%S_") + uuid.uuid4().hex[:6]


def sample_result() -> dict:
    return json.loads((STATIC_DIR / "sample.json").read_text())


# ---- endpoints ----

# Until 2 Dec 2026 a page was served here. Its consents are filed under its random id (localStorage
# grc_client_id, on this origin only) and it never showed a withdraw code: a browser opening this URL gets a
# small page that can still withdraw them. That id grants withdrawal only.
LEGACY_WITHDRAW_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>InterviewLens API</title></head>
<body style="font: 16px/1.5 system-ui, sans-serif; max-width: 40rem; margin: 3rem auto; padding: 0 1rem">
<h1>InterviewLens API</h1>
<p>This is the app's API. The app itself is the frontend service: open its URL.</p>
<h2>Consent given on the earlier page here</h2>
<p id="none">This browser gave no training consent on the earlier page served at this address.</p>
<p id="some" hidden>This browser used the earlier page served here (before 2 December 2026).
If it gave consent for its eye-contact measurements to be used for training, you can withdraw it:
<button id="go" type="button">Withdraw that consent</button></p>
<p id="status" role="status"></p>
<script>
const id = localStorage.getItem("grc_client_id");
if (id) { document.getElementById("none").hidden = true; document.getElementById("some").hidden = false; }
document.getElementById("go").addEventListener("click", async () => {
  const status = document.getElementById("status");
  status.textContent = "Withdrawing…";
  try {
    const r = await fetch("consent/withdraw", { method: "POST", headers: { "content-type": "application/json" },
                                                body: JSON.stringify({ client_id: id }) });
    const j = await r.json();
    status.textContent = r.ok ? "Done: consent withdrawn for " + j.withdrawn_sessions + " session(s), and their "
      + "measurements deleted." : (j.detail || "That didn't work. Try again later.");
  } catch { status.textContent = "That didn't work. Try again later."; }
});
</script></body></html>"""


LEGACY_CLIENT_ID = re.compile(r"[A-Za-z0-9-]{1,200}")


@app.get("/")
def index(request: Request):
    """This is the API. The page is the frontend service (src/frontend), which forwards /api here. A browser
    gets a small page that withdraws consent given on the page that used to be served here."""
    if "text/html" in request.headers.get("accept", ""):
        return HTMLResponse(LEGACY_WITHDRAW_PAGE, headers={
            "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                                       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
            "Cache-Control": "no-cache"})
    return {"service": "api-service", "docs": "/docs", "health": "/health",
            "page": "Open the frontend service's URL (src/frontend); it calls this API under /api."}


@app.get("/health")
async def health():
    """Liveness of this service, its history database, and (cached) reachability of the services behind it."""
    names = ("audio", "visual", "rag")
    if MOCK:
        states, history = ("mock",) * 3, await cached_history_status(HEALTH_WAIT_S)
    else:
        states, history = await asyncio.gather(downstream_states(), cached_history_status(HEALTH_WAIT_S))
    return {"ok": True, "mock": MOCK, "storage": f"gs://{SESSIONS_BUCKET}" if SESSIONS_BUCKET else str(SESSIONS_DIR),
            "history": history, "services": dict(zip(names, states))}


HISTORY_CHECK_S = 30.0
DB_WAIT_S = 8.0                    # longest a request waits on the history database before going on without it
_history_check = {"at": None, "state": None, "task": None, "started": None}
# History database calls from /health and /analyze run here, not on asyncio's default threads: a database
# that stops answering can then hold only these, never the threads uploads and storage use.
_db_threads = ThreadPoolExecutor(max_workers=4, thread_name_prefix="history-db")


async def cached_history_status(wait: float = DB_WAIT_S) -> str:
    """history_status at most every HISTORY_CHECK_S and one check at a time (every open tab polls /health).
    A check still running after `wait` reads as the last state (or "checking"), and as "down" once it has
    run DB_WAIT_S."""
    now = time.monotonic()
    if _history_check["at"] is not None and now - _history_check["at"] < HISTORY_CHECK_S:
        return _history_check["state"]
    task = _history_check["task"]
    if task is None or task.done():
        task = asyncio.get_running_loop().run_in_executor(_db_threads, history_status)
        _history_check.update(task=task, started=now)
        # A check that ends after every caller stopped waiting still counts (the next poll reads it).
        task.add_done_callback(lambda t: _history_check.update(
            at=time.monotonic(), state="down" if t.cancelled() or t.exception() else t.result()))
    try:
        state = await asyncio.wait_for(asyncio.shield(task), wait)
    except asyncio.TimeoutError:
        if time.monotonic() - _history_check["started"] < DB_WAIT_S:
            return _history_check["state"] or "checking"
        state = "down"
    _history_check.update(at=time.monotonic(), state=state)
    return state


@app.get("/live")
async def live():                         # on the event loop: never waits for a worker thread
    return {"ok": True}


@app.get("/ready")
async def ready():
    if os.environ.get("RUNTIME_ENV") == "kubernetes":
        # LEARNERS_BUCKET too: without it practice memory (résumés, JDs) would go to the sessions bucket,
        # which audio and visual can read
        if (not os.environ.get("DATABASE_URL", "").startswith("postgresql") or not SESSIONS_BUCKET or not LEARNERS_BUCKET
                or GAZE_USER_HASH_SALT == "dev-salt-not-for-production"):
            raise HTTPException(503, "Kubernetes requires Postgres, shared GCS storage (sessions and learners) and a shared non-default salt")
    # The database's state is reported, never a reason to leave the Service: answers are still analyzed while it
    # is down (their history says history_unavailable), as on Cloud Run. Failing here would take every pod out,
    # and so would a probe that outlasts its 5 s timeout: the check /health uses answers within HEALTH_WAIT_S,
    # one at a time on the database's own threads, cached HISTORY_CHECK_S.
    return {"ready": True, "history": await cached_history_status(HEALTH_WAIT_S), "pod": os.environ.get("HOSTNAME", "local")}


def history_status() -> str:
    """"postgres" or "sqlite" when a query on the history database works right now, else "down"."""
    try:
        sessions_db.ping()
        return sessions_db.backend_name()
    except Exception as exc:
        print(json.dumps({"severity": "WARNING", "service": "api-service", "stage": "history_check",
                          "error": type(exc).__name__}), flush=True)
        return "down"


@app.get("/me")
def me(request: Request):
    """A short form of this browser's pseudonym, for the Settings page."""
    return {"id": current_user(request)[:8]}


@app.get("/sample")
def sample():
    """A saved real result, for demos without uploading."""
    result = sample_result()
    result["sample"] = True
    return result


@app.post("/questions")
async def questions(request: Request):
    """Forward JD + résumé to the RAG service, which picks questions from the bank."""
    try:
        payload = await request.json()
    except (ValueError, RecursionError):   # RecursionError: JSON nested too deep
        raise HTTPException(400, "Request body must be JSON")
    if MOCK:
        return {"mock": True, "questions": [sample_result()["question"]]}
    rate_limit(request)
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            url = f"{RAG_URL}/v1/questions/select"
            r = await client.post(url, json=payload, headers=await auth_headers(url))
        body = r.json()
    except Exception as exc:
        raise HTTPException(502, "RAG service unavailable") from exc
    return JSONResponse(body, status_code=r.status_code)


@app.get("/companies")
async def companies():
    if MOCK:
        return {"companies": []}
    try:
        return await company_catalog()
    except ServiceError as exc:
        raise HTTPException(502, str(exc)) from exc


async def company_catalog():
    try:
        url = f"{RAG_URL}/v1/companies"
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.get(url, headers=await auth_headers(url))
            r.raise_for_status()
            return r.json()
    except Exception as exc:
        raise ServiceError("rag", "company catalog unavailable") from exc


def grading_precondition(has_question, audio) -> dict | None:
    """None when the answer can be graded; otherwise {"status": "skipped", "reason": ...}."""
    if not has_question:
        return {"status": "skipped", "reason": "no_question"}
    if audio is None:
        return {"status": "skipped", "reason": "audio_unavailable"}
    if not (audio.get("transcript") or "").strip():
        return {"status": "skipped", "reason": "no_speech"}
    return None


@app.post("/uploads")
async def create_upload(request: Request):
    """Start a direct upload: a signed URL the page PUTs the video to (Cloud Run refuses request
    bodies over 32 MiB, so big answers can't go through /analyze). 404 without a sessions bucket
    (docker compose): the page then sends the file to /analyze as before."""
    # (MOCK too: a demo on Cloud Run still can't take bodies over 32 MiB, and mock /analyze takes an upload_id)
    if not SESSIONS_BUCKET:
        raise HTTPException(404, "Direct upload isn't available here; send the video to /analyze.")
    # Without the cookie the next /analyze would run as another identity and never find this upload.
    identity.require(request, "a direct upload")
    try:
        body = await request.json()
    except (ValueError, RecursionError):   # RecursionError: JSON nested too deep
        raise HTTPException(400, "Request body must be JSON")
    if not isinstance(body, dict):
        raise HTTPException(422, "Body needs filename, content_type and size.")
    filename, content_type, size = body.get("filename"), body.get("content_type") or "", body.get("size")
    ext = ext_of(filename if isinstance(filename, str) else "")
    if ext not in VIDEO_EXTS:
        raise HTTPException(422, f"Unsupported file type '{ext}'.")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        raise HTTPException(422, "size must be the file's size in bytes.")
    if size > UPLOAD_MAX_BYTES:
        raise HTTPException(413, "That video is larger than 500 MB.")
    if not isinstance(content_type, str) or not re.fullmatch(r"video/[A-Za-z0-9.+-]{1,60}", content_type):
        content_type = "application/octet-stream"
    check_room(request)                    # its /analyze would be refused: say so before the PUT
    rate_limit(request)
    upload_id = uuid.uuid4().hex + ext
    try:
        url = await asyncio.to_thread(signed_put_url, staged_key(current_user(request), upload_id), content_type)
    except Exception as exc:
        log_stage("", "upload_url", time.monotonic(), "error", type(exc).__name__)
        raise HTTPException(503, "Direct upload is unavailable right now.") from exc
    headers = {"Content-Type": content_type, "x-goog-content-length-range": UPLOAD_SIZE_RANGE}
    return {"upload_id": upload_id, "url": url, "method": "PUT", "headers": headers,
            "max_bytes": UPLOAD_MAX_BYTES, "expires_in": UPLOAD_TTL_S}


def _upload_digest(fileobj) -> str:
    """The video's md5 in the form GCS reports it (blob.md5_hash), read without loading it into
    memory: a practice retry gets the same digest whether it was sent directly or as multipart."""
    digest = hashlib.md5(usedforsecurity=False)
    while chunk := fileobj.read(1024 * 1024):
        digest.update(chunk)
    fileobj.seek(0)
    return "md5:" + base64.b64encode(digest.digest()).decode()


@app.post("/analyze")
async def analyze(
    request: Request,
    video: UploadFile | None = File(None),
    upload_id: str = Form(""),
    session_id: str = Form(""),
    question_id: str = Form(""),
    question_text: str = Form(""),
    company_specific: bool = Form(False),
    company: str = Form(""),
    practice_id: str = Form(""),
    attempt_id: str = Form(""),
    parent_session_id: str = Form(""),
):
    """Analyze one recorded answer: audio + visual in parallel, then the RAG evaluator.
    The video comes either as the `video` file or as `upload_id` from POST /uploads."""
    try:
        with running(request):             # before any other check: a refusal here costs no rate-limit token
            return await _analyze(request, video, upload_id, session_id, question_id, question_text,
                                  company_specific, company, practice_id, attempt_id, parent_session_id)
    finally:
        # However the request ended (refused, failed, done), a direct upload doesn't wait in the
        # bucket for the lifecycle rule: the page says videos are deleted after analysis.
        staged = upload_id.strip()
        if video is None and SESSIONS_BUCKET and UPLOAD_ID.fullmatch(staged):
            await asyncio.to_thread(drop_staged_upload, current_user(request), staged)


async def _analyze(
    request: Request,
    video: UploadFile | None,
    upload_id: str,
    session_id: str,
    question_id: str,
    question_text: str,
    company_specific: bool,
    company: str,
    practice_id: str,
    attempt_id: str,
    parent_session_id: str,
):
    total = time.monotonic()
    user = current_user(request)
    typed_id = session_id.strip()
    session_id = typed_id or new_session_id()
    if not SESSION_ID.fullmatch(session_id):
        raise HTTPException(422, "Session ID can only use letters, digits, - and _ (max 64), and must start with a letter or digit.")
    if not practice_id and PRACTICE_ID.fullmatch(session_id):
        raise HTTPException(422, "This session namespace is reserved for authenticated practice rounds")
    # Each answer's row stores these: bounded, so one request can't write megabytes into the database.
    if len(question_text) > MAX_QUESTION_CHARS:
        raise HTTPException(422, f"The question is longer than {MAX_QUESTION_CHARS} characters.")
    if len(question_id) > 128 or len(company) > 128 or len(attempt_id) > 128:
        raise HTTPException(422, "question_id, company and attempt_id are at most 128 characters.")
    if parent_session_id.strip() and not SESSION_ID.fullmatch(parent_session_id.strip()):
        raise HTTPException(422, "parent_session_id isn't a session ID.")
    upload_id = upload_id.strip()
    if video is None and not upload_id:
        raise HTTPException(422, "Send the video file, or the upload_id from POST /uploads.")
    if video is None:
        if not UPLOAD_ID.fullmatch(upload_id) or not SESSIONS_BUCKET:
            raise HTTPException(422, "Unknown upload_id.")
        ext = "." + upload_id.rsplit(".", 1)[1]
    else:
        ext = ext_of(video.filename)
        if ext not in VIDEO_EXTS:
            raise HTTPException(422, f"Unsupported file type '{ext}'.")
    # A direct upload was charged at POST /uploads: charging it again here could refuse the answer
    # after the video was sent, and the retry would upload it all over again.
    if practice_id:
        identity.require(request, "practice rounds")
    elif typed_id:
        identity.require(request, "an answer under a Session ID")
    # After the identity checks, so a request they refuse doesn't use up the shared cookieless budget.
    # MOCK saves the model cost, not the writes (a folder, result.json, a history row): it is charged every time,
    # a direct upload too.
    if video is not None or MOCK:
        rate_limit(request)
    if practice_id:                       # the round's lookup loads the whole learner document (practice.reading)
        rate_limit(request, "memory-read", per_browser=practice.MEMORY_READS_PER_BROWSER,
                   per_instance=practice.MEMORY_READS_PER_INSTANCE)
    fresh = getattr(request.state, "browser_fresh", False)   # no cookie: nothing is kept (keep_answer)
    question = question_text.strip() or None
    staged = None
    if video is None:
        # Before anything is claimed or written (a round's claim, a typed id's owner.json, a generated folder):
        # a direct upload isn't charged here, so an upload_id that isn't this browser's live upload buys nothing.
        staged = await asyncio.to_thread(staged_upload, user, upload_id)
    prepared = None
    claimed = False
    if practice_id:
        # Stable attempt IDs make retries safe; the digest tells a retry from a different answer.
        if video is not None:
            digest = await asyncio.to_thread(_upload_digest, video.file)
        else:
            digest = "md5:" + (staged.md5_hash or "")
        prepared = await asyncio.to_thread(practice.prepare_answer, sys.modules[__name__], request, practice_id,
                                           question_id, attempt_id or uuid.uuid4().hex, digest)
        session_id = prepared["session_id"]
        typed_id = ""                     # the round made this id: owned and cleaned up like a generated one
        question = prepared["question"]["question_text"]
        company = prepared["question"].get("company_context", {}).get("company", "")
        company_specific = bool(company)
        if prepared["existing"]:              # (analyze() drops a direct upload either way)
            cached = await asyncio.to_thread(store_read_json, session_id, "result.json")
            if cached:
                if "history" not in cached:       # result.json is written before its row: ask the row
                    cached["history"] = await history_of(session_id, user)
                return cached
            # Graded before, but its full result wasn't stored: answer with the saved grade.
            return await asyncio.to_thread(saved_grade_result, prepared, question_id, question)
    elif typed_id:
        claimed = await asyncio.to_thread(claim_session, session_id, user)

    if MOCK:
        if prepared:
            # Not a 5xx: trying again can't help (mock never grades, and POST /practice-rounds refuses in MOCK).
            raise HTTPException(422, MOCK_NO_ROUNDS)
        result = sample_result()
        result.update({"session_id": session_id, "mock": True,
                       "question": {"question_id": question_id or None, "question_text": question}})
        result.setdefault("grading", {"status": "done", "reason": None})
        made_folder = not typed_id and await asyncio.to_thread(store_create_json, session_id, "owner.json",
                                                                {"user_hash": user, "made_by": uuid.uuid4().hex})
        await keep_answer(result, user, parent_session_id, made_folder, fresh, claimed)
        log_stage(session_id, "total", total)
        return result

    started = time.monotonic()
    # Whether this request made the folder: only then may its failure paths delete the folder. A retry of
    # a practice answer (same attempt_id) reuses the folder, which may hold the first run's video or result.
    made_folder = False
    if not typed_id:                       # generated or practice-round id: this browser owns it
        made_folder = await asyncio.to_thread(store_create_json, session_id, "owner.json",
                                              {"user_hash": user, "made_by": uuid.uuid4().hex})
    try:
        if video is not None:
            media = await asyncio.to_thread(save_upload, session_id, ext, video.file)
            await video.close()            # its spooled copy sits in Cloud Run's in-memory /tmp: not for minutes
        else:
            media, _, _ = await asyncio.to_thread(take_staged_upload, user, upload_id, session_id)
    except BaseException:                  # no video (expired upload, storage error): no folder either
        await asyncio.to_thread(give_back, session_id, made_folder, claimed)
        raise
    # From here the video is stored: whatever happens next (a failed call, a bug), it is deleted.
    try:
        log_stage(session_id, "upload", started)
        # media_uri is the contract (local path or gs://); media_path is what the MS2 services still read.
        job = {"session_id": session_id, "media_uri": media, "media_path": media}
        # Graceful degradation: one failed service shouldn't throw away the others' results.
        # Audio and visual run in parallel; whichever succeeds is returned, with a note on what's missing.
        _busy["n"] += 1
        try:
            outcomes = await asyncio.gather(
                call("audio", session_id, f"{AUDIO_URL}/analyze", job),
                call("visual", session_id, f"{VISUAL_URL}/analyze", job),
                return_exceptions=True,
            )
        finally:
            _busy["n"] -= 1
    finally:
        await asyncio.to_thread(delete_media, media)
    if any(too_long(o) for o in outcomes):   # a length the page couldn't read: the services measured it
        log_stage(session_id, "total", total, "error", "video_too_long")
        await asyncio.to_thread(give_back, session_id, made_folder, claimed)   # nothing was saved
        raise HTTPException(422, TOO_LONG_TEXT)
    unavailable, found = [], {}
    for service, outcome in zip(("audio", "visual"), outcomes):
        if isinstance(outcome, ServiceError):
            unavailable.append({"service": service, "detail": service_problem(outcome)})
        elif isinstance(outcome, BaseException):
            raise outcome                                   # a bug, not an outage: fail loudly
        else:
            found[service] = outcome
    if not found:
        detail = "; ".join(u["detail"] for u in unavailable)
        log_stage(session_id, "total", total, "error", detail)
        unreadable = all(isinstance(o, ServiceError) and o.status_code in (400, 415, 422) for o in outcomes)
        # Nothing was saved: don't leave an empty folder holding owner.json, or a typed id claimed.
        await asyncio.to_thread(give_back, session_id, made_folder, claimed)
        raise HTTPException(422 if unreadable else 502, detail)
    audio, visual = found.get("audio"), found.get("visual")

    signals = delivery_signals(audio or {}, visual or {})
    evaluation = None
    # Grading reads the transcript, so it needs: a question, a successful audio result, and a
    # non-blank transcript. Two cases look alike but are different, so `grading.reason` names them:
    #   audio_unavailable - the audio call FAILED (status "partial", audio listed in `unavailable`)
    #   no_speech         - audio SUCCEEDED but heard nothing (status stays "complete", the audio
    #                       JSON carries a NO_SPEECH warning); nothing failed, there was nothing to grade
    grading = grading_precondition(question or question_id, audio)
    if grading is None:
        ask = {"answer_text": audio["transcript"], "delivery_signals": signals, "session_id": session_id}
        if prepared:
            ask["memory_context"] = prepared["memory_context"]
        if company_specific:
            ask.update(company_specific=True, company=company)
        # A bank id lets RAG use the question's competencies; free text works too.
        ask.update({"question_id": question_id} if question_id else {"question": question})
        try:
            try:
                evaluation = await call("rag", session_id, f"{RAG_URL}/v1/answers/evaluate", ask)
            except ServiceError as e:
                # The bank was rebuilt since the page got this id: grade against the question the user saw.
                if not (question and question_id and unknown_question(e)):
                    raise
                ask = {k: v for k, v in ask.items() if k != "question_id"} | {"question": question}
                evaluation = await call("rag", session_id, f"{RAG_URL}/v1/answers/evaluate", ask)
            grading = {"status": "done", "reason": None}
        except ServiceError as e:
            unavailable.append({"service": "rag", "detail": str(e)})
            grading = {"status": "unavailable", "reason": "rag_unavailable"}
    for u in unavailable:
        print(json.dumps({"severity": "WARNING", "service": "api-service", "stage": "analyze",
                          "session_id": session_id, "status": "partial", "unavailable": u["service"],
                          "error": u["detail"]}), flush=True)

    result = {
        "session_id": session_id,
        "status": "partial" if unavailable else "complete",
        "unavailable": unavailable,
        "question": {"question_id": question_id or None, "question_text": question},
        "visual": visual,
        "audio": audio,
        "delivery_signals": signals,
        "evaluation": evaluation,
        "grading": grading,
    }
    if prepared and evaluation is not None:
        try:
            result["practice"] = await asyncio.to_thread(practice.record_answer, sys.modules[__name__], prepared,
                                                         evaluation, audio["transcript"])
            # Concurrent retries use the first committed model result consistently.
            result["evaluation"] = result["practice"]["evaluation"]
        except HTTPException as exc:
            result["practice"] = {"practice_id": practice_id, "memory_updated": False, "error": exc.detail}
        except learner_store.TooLarge:
            result["practice"] = {"practice_id": practice_id, "memory_updated": False, "error": MEMORY_TOO_LARGE}
        except Exception as exc:          # storage, retry deadline or credential errors alike
            log_stage(session_id, "memory", total, "error", type(exc).__name__)
            result["practice"] = {"practice_id": practice_id, "memory_updated": False,
                                  "error": "Memory storage unavailable; retry with the same attempt_id"}
    elif prepared:
        result["practice"] = {"practice_id": practice_id, "memory_updated": False}
    await keep_answer(result, user, parent_session_id, made_folder, fresh, claimed)
    log_stage(session_id, "total", total)
    return result


TOO_LONG_TEXT = "This video is longer than 10 minutes. Trim it or record a shorter answer."
MAX_QUESTION_CHARS = 2000                  # bank questions are a few hundred; the page's own box allows 500


def too_long(outcome) -> bool:
    """audio or visual refused the video for its length (422, detail error "video_too_long")."""
    if not isinstance(outcome, ServiceError) or outcome.status_code != 422 or not isinstance(outcome.payload, dict):
        return False
    detail = outcome.payload.get("detail")
    return isinstance(detail, dict) and detail.get("error") == "video_too_long"


async def keep_answer(result: dict, user: str, parent_session_id: str, made_folder: bool, fresh: bool,
                      claimed: bool = False):
    """Save the answer's full result, then its history row, or neither. "Delete my history" lists rows, deletes
    each one's files, then those rows: with result.json written first, any row a delete can list already has its
    files in place, so none are left behind. A result.json without a row could never be deleted, so when the row
    isn't written its files go too; the same goes for a request without a cookie (an identity nobody holds).
    On the event loop: the database wait uses threads of its own (remember), never those uploads and storage use."""
    sid, written = result["session_id"], None
    if fresh:
        result["history"] = {"saved": False, "reason": "no_cookie"}
    elif not made_folder and (ours := await asyncio.to_thread(ours_or_unknown, sid, user)) is not True:
        # A typed id whose folder this browser's own "Delete my history" emptied while the answer ran, and
        # another browser then claimed: nothing of this answer goes into that folder or into history.
        # Storage that can't say (None): keep nothing either, but still return the finished analysis.
        result["history"] = {"saved": False, "reason": "session_id_taken" if ours is False else "history_unavailable"}
        return
    else:
        stored = True
        try:
            written = await asyncio.to_thread(save_result, sid, result)
        except Exception as exc:          # the row still goes in, so "Delete my history" reaches the folder
            stored = False
            log_stage(sid, "result", time.monotonic(), "error", type(exc).__name__)
            if not made_folder and not claimed and not PRACTICE_ID.fullmatch(sid):
                # A typed id answered before: its earlier result.json would show under this answer's row. If it
                # can't go, the earlier row stays instead, with its own result. An id this answer just claimed
                # has no earlier result, so its row always goes in and "Delete my history" reaches the folder.
                try:
                    await asyncio.to_thread(store_delete, sid, "result.json")
                except Exception as gone:
                    log_stage(sid, "cleanup", time.monotonic(), "error", type(gone).__name__)
                    result["history"] = {"saved": False, "reason": "history_unavailable"}
                    return
        await remember(result, user, parent_session_id)
        if result["history"]["saved"]:
            if not stored:
                result["history"]["result_stored"] = False
            return
    if PRACTICE_ID.fullmatch(sid):        # shared by every run of one attempt, whichever made it: only our result
        if not fresh:
            await asyncio.to_thread(drop_own_result, sid, written)
    elif not made_folder:                 # a typed id's folder, kept without a row: no delete would reach these
        for name in ("result.json", "visual_shadow.json"):
            await asyncio.to_thread(store_delete_quietly, sid, name)
    # A folder made for this answer goes (owner.json, result.json, what visual wrote); a typed id it claimed is free.
    await asyncio.to_thread(give_back, sid, made_folder, claimed)


def release_claim(session_id: str):
    """Give back a typed id whose answer stored nothing (its own failed upload removes what it wrote)."""
    if store_files(session_id) in ([], ["owner.json"]):
        store_delete_quietly(session_id, "owner.json")


def give_back(session_id: str, made_folder: bool, claimed: bool):
    """An answer that keeps nothing: drop the folder it made, or free the typed id it claimed. Best effort:
    a storage error here must not turn the answer's own reply (a 422, a 502, a finished analysis) into a 500."""
    try:
        if made_folder and PRACTICE_ID.fullmatch(session_id):
            free_practice_folder(session_id)
        elif made_folder:
            delete_session_files(session_id)
        elif claimed:                      # free again, unless another answer of this browser uses the folder
            release_claim(session_id)
    except Exception as exc:
        log_stage(session_id, "cleanup", time.monotonic(), "error", type(exc).__name__)


def free_practice_folder(session_id: str):
    """A practice folder is shared by every run of one attempt (Cancel, then Analyze again sends the same
    attempt_id). The run that made it frees it only when no other run uses it: no video still being analyzed,
    no saved result. Then it deletes only what it listed, never a video stored after."""
    files = store_files(session_id)
    if "result.json" in files or any(name.startswith("raw-") for name in files):
        return
    for name in files:
        store_delete_quietly(session_id, name)


def ours_or_unknown(session_id: str, user: str) -> bool | None:
    """still_ours, or None when storage can't answer."""
    try:
        return still_ours(session_id, user)
    except Exception as exc:
        log_stage(session_id, "owner_check", time.monotonic(), "error", type(exc).__name__)
        return None


def still_ours(session_id: str, user: str) -> bool:
    """A typed id's folder is still this browser's: its owner.json, put back if a "Delete my history"
    running meanwhile removed it (a no-op when it is there)."""
    return store_create_json(session_id, "owner.json", {"user_hash": user}) or session_owner(session_id) == user


def store_delete_quietly(session_id: str, name: str):
    try:
        store_delete(session_id, name)
    except Exception as exc:  # cleanup only; the log shows it
        log_stage(session_id, "cleanup", time.monotonic(), "error", type(exc).__name__)


def service_problem(error: ServiceError) -> str:
    """What went wrong with one service, in words: a 4xx means it couldn't use this video."""
    if error.status_code in (400, 415, 422):
        detail = error.payload.get("detail") if isinstance(error.payload, dict) else None
        if isinstance(detail, dict):
            detail = detail.get("error") or detail.get("message")
        what = "the audio track" if error.service == "audio" else "the video"
        return f"{error.service} couldn't read {what} of this file" + (f" ({detail})" if isinstance(detail, str) else "")
    return str(error)


def saved_grade_result(prepared: dict, question_id: str, question: str | None) -> dict:
    """A tracked answer whose grade is in learner memory but whose result.json was never written
    (e.g. the instance stopped in between): answer with the saved grade instead of a dead-end 409."""
    existing = prepared["existing"]
    practice_result = practice.record_answer(sys.modules[__name__], prepared, existing["evaluation"], "")
    return {"session_id": prepared["session_id"], "status": "partial",
            "unavailable": [{"service": "storage", "detail": "The full result wasn't stored; showing the saved grade."}],
            "question": {"question_id": question_id or prepared["question"]["question_id"], "question_text": question},
            "visual": None, "audio": None, "delivery_signals": {}, "evaluation": practice_result["evaluation"],
            "grading": {"status": "done", "reason": None}, "practice": practice_result,
            "history": {"saved": False, "reason": "graded_earlier"}}


async def history_of(session_id: str, user: str) -> dict:
    """The `history` an earlier answer got, read back from its row."""
    try:
        row = await asyncio.wait_for(asyncio.get_running_loop().run_in_executor(
            _db_threads, sessions_db.get, session_id, user), DB_WAIT_S)
    except Exception:
        row = None
    return ({"saved": True, "parent_session_id": row.get("parent_session_id")} if row
            else {"saved": False, "reason": "history_unavailable"})


async def remember(result: dict, user: str, parent_session_id: str = ""):
    """Add the answer to this browser's history. A database outage never fails the analysis:
    the result says history.saved = false and the page can tell the user."""
    started = time.monotonic()
    try:
        record = asyncio.get_running_loop().run_in_executor(_db_threads, sessions_db.record, result, user,
                                                            parent_session_id.strip() or None)
        row = await asyncio.wait_for(record, DB_WAIT_S)
        result["history"] = {"saved": True, "parent_session_id": row["parent_session_id"]}
        log_stage(result["session_id"], "history", started)
    except IntegrityError as exc:  # another browser's row still holds this session id (its delete failed)
        result["history"] = {"saved": False, "reason": "session_id_taken"}
        log_stage(result["session_id"], "history", started, "error", type(exc).__name__)
    except Exception as exc:  # SQLAlchemy, driver or disk errors, or no answer within DB_WAIT_S, alike
        result["history"] = {"saved": False, "reason": "history_unavailable"}
        log_stage(result["session_id"], "history", started, "error", type(exc).__name__)


# ---- consented gaze training data: consent, calibration task, withdrawal ----

def user_hash(browser_token: str) -> str:
    """Pseudonymous, stable per browser; the salt keeps it from being reversed by guessing."""
    return hmac.new(GAZE_USER_HASH_SALT.encode(), browser_token.encode(), hashlib.sha256).hexdigest()


PRACTICE_ID = re.compile(r"p[a-f0-9]{24}_[A-Za-z0-9_-]{1,32}")


def check_session_id(session_id: str):
    if not SESSION_ID.fullmatch(session_id):
        raise HTTPException(422, "Session ID can only use letters, digits, - and _ (max 64), and must start with a letter or digit.")


def validate_gaze_task(task) -> dict:
    """The gaze_task.json contract; raises 422 with the reason."""
    def bad(msg):
        raise HTTPException(422, f"gaze_task: {msg}")
    if not isinstance(task, dict):
        bad("must be a JSON object")
    if task.get("schema_version") != CONSENT_SCHEMA:
        bad(f"schema_version must be {CONSENT_SCHEMA}")
    steps = task.get("steps")
    if not isinstance(steps, list) or not steps:
        bad("steps must be a non-empty list")
    last_end = -1.0
    for i, st in enumerate(steps):
        if not isinstance(st, dict) or not isinstance(st.get("target"), str) or st["target"] not in GAZE_TARGETS:
            bad(f"step {i}: target must be one of {sorted(GAZE_TARGETS)}")
        try:
            start, end = float(st["start_s"]), float(st["end_s"])
        except (KeyError, TypeError, ValueError, OverflowError):   # OverflowError: an integer too big for a float
            bad(f"step {i}: start_s and end_s must be numbers")
        if not (math.isfinite(start) and math.isfinite(end)) or start < 0:   # Infinity isn't JSON for training
            bad(f"step {i}: start_s and end_s must be seconds from 0")
        if not end > start:
            bad(f"step {i}: end_s must be greater than start_s")
        if start < last_end:
            bad(f"step {i}: steps must not overlap or go backwards")
        last_end = end
    if not any(st["target"] == "camera" for st in steps):
        bad("at least one camera step is required")
    return task


@app.post("/sessions/{session_id}/consent")
async def session_consent(session_id: str, request: Request):
    """Record whether this session's calibration measurements may be kept for training."""
    check_session_id(session_id)
    try:
        body = await request.json()
    except (ValueError, RecursionError):   # RecursionError: JSON nested too deep
        raise HTTPException(400, "Request body must be JSON")
    if not isinstance(body, dict):
        raise HTTPException(422, "Body needs training_consent (bool) and consent_version (str).")
    agree = body.get("training_consent")
    version = body.get("consent_version")
    if not isinstance(agree, bool) or not isinstance(version, str) or not 0 < len(version) <= 64:
        raise HTTPException(422, "Body needs training_consent (bool) and consent_version (str).")
    identity.require(request, "a consent choice")
    check_not_practice(session_id)
    user = current_user(request)
    # The page sends this right before the one-minute task: a calibration `running` would refuse is refused
    # now, not after the task (best effort: places can fill during the minute). Never a "no": declining must
    # not wait for free places. Before the rate limit, as for uploads: the page retries a busy refusal by
    # itself, and those retries must not use up the browser's consent budget (a later "no" included).
    if agree:
        check_room(request)
    rate_limit(request, "consent", per_browser=30, per_instance=300)
    await asyncio.to_thread(claim_session, session_id, user)     # 409 if another browser owns it
    record = {
        "schema_version": CONSENT_SCHEMA,
        "session_id": session_id,
        "user_hash": user,
        "training_consent": agree,
        "consent_version": version,
        "consented_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "withdrawn_at": None,
    }
    await asyncio.to_thread(index_consent, user, session_id)      # first: a withdrawal must find it
    await asyncio.to_thread(store_write, session_id, "consent.json", json.dumps(record, indent=1).encode())
    # and again: a withdrawal running in between found no consent.json yet and dropped the entry
    await asyncio.to_thread(index_consent, user, session_id)
    if not agree:
        # A "no" after features were kept (a lost reply, then the box unticked before Upload again) deletes them
        # now, not only if the next upload gets through. A run still measuring reads consent again at its end.
        await asyncio.to_thread(drop_calibration_data, session_id)
    print(json.dumps({"severity": "INFO", "service": "api-service", "stage": "consent", "session_id": session_id,
                      "training_consent": agree, "user": record["user_hash"][:12], "status": "ok"}), flush=True)
    # The withdrawal code is the full pseudonym. Whoever keeps it can withdraw without this
    # browser (cleared storage, another device, by email to the team): POST /consent/withdraw.
    return {"session_id": session_id, "training_consent": agree, "user": record["user_hash"][:12],
            "withdraw_code": record["user_hash"]}


def consent_allows_keeping(consent: dict | None) -> bool:
    return bool(consent) and consent.get("training_consent") is True and not consent.get("withdrawn_at")


def may_keep(session_id: str, user: str) -> bool:
    """This browser consented, and hasn't withdrawn, for this session's calibration data."""
    consent = store_read_json(session_id, "consent.json")
    return consent_allows_keeping(consent) and consent.get("user_hash") == user


def check_not_practice(session_id: str):
    """Practice-round ids (practice.py) are made by the server; nobody may claim one in advance."""
    if PRACTICE_ID.fullmatch(session_id):
        raise HTTPException(422, "This session namespace is reserved for practice rounds.")


@app.post("/sessions/{session_id}/calibration")
async def session_calibration(session_id: str, request: Request, video: UploadFile = File(...),
                              gaze_task: str = Form(...)):
    """Save the one-minute calibration's step times and measure it; visual keeps the features only
    with consent. The clip itself is deleted after the measurement (the consent text promises that)."""
    with running(request):                 # it holds a request slot while visual measures, like /analyze
        return await _calibrate(session_id, request, video, gaze_task)


async def _calibrate(session_id: str, request: Request, video: UploadFile, gaze_task: str):
    total = time.monotonic()
    check_session_id(session_id)
    try:
        task = validate_gaze_task(json.loads(gaze_task))
    except (ValueError, RecursionError):   # RecursionError: JSON nested too deep
        raise HTTPException(422, "gaze_task must be JSON")
    ext = ext_of(video.filename) or ".webm"
    if ext not in VIDEO_EXTS:
        raise HTTPException(422, f"Unsupported file type '{ext}'.")
    task["session_id"] = session_id
    identity.require(request, "a calibration")
    check_not_practice(session_id)
    rate_limit(request)                    # before the claim: refused requests reserve no session ids. MOCK too:
                                           # it saves no model cost, but still writes a folder each time
    user = current_user(request)
    await asyncio.to_thread(claim_session, session_id, user)     # consent comes first, from this browser
    keep = await asyncio.to_thread(may_keep, session_id, user)
    # One measurement per calibration session. The page's "Upload again" after a lost reply sends the same session:
    # with the features already kept it gets that answer (a second run that failed would delete them). While
    # another run is still measuring it gets 409: both would share calibration<ext>, and each run's cleanup would
    # delete the other's clip and kept features.
    measured_already = {"session_id": session_id, "keep_features": True, "completed": bool(task.get("completed")),
                        "status": "complete", "unavailable": [], "already_measured": True}
    if keep and await asyncio.to_thread(kept_with_steps, session_id, user, task):
        return measured_already
    nonce = await asyncio.to_thread(take_calibration_lock, session_id)
    try:
        # Again, holding the lock: a run that ended between the check above and the lock kept them meanwhile.
        if keep and await asyncio.to_thread(kept_with_steps, session_id, user, task):
            return measured_already
        return await _measure(session_id, user, video, task, ext, keep, total)
    finally:
        await asyncio.to_thread(release_calibration_lock, session_id, nonce)


def kept_with_steps(session_id: str, user: str, task: dict) -> bool:
    """True if the session's features are kept. Their step times go with them: training skips features without
    gaze_task.json, and a "no" then "yes" while a run measured deleted it (Upload again re-sends the same task)."""
    files = store_files(session_id)
    if "calibration_evaluate.parquet" not in files:
        return False
    if "gaze_task.json" in files:
        return True
    store_write(session_id, "gaze_task.json", json.dumps(task, indent=1).encode())
    # Consent again after the write (as in _measure): a "no" or withdrawal that deleted the features meanwhile
    # must not leave the step times behind or get a "kept" reply.
    if may_keep(session_id, user) and "calibration_evaluate.parquet" in store_files(session_id):
        return True
    drop_calibration_data(session_id)
    return False


CAL_LOCK = "calibrating.json"
CAL_LOCK_S = (TIMEOUT.read or 900) + BUSY_WAIT_S + 300   # no run takes longer: an older lock was a crash
CALIBRATING_TEXT = "This calibration is still being measured. Wait a minute, then upload it again."


def take_calibration_lock(session_id: str) -> str:
    """Only ever taken by a create-only write: two requests can't both hold it."""
    nonce = uuid.uuid4().hex
    for _ in range(4):
        if store_create_json(session_id, CAL_LOCK, {"nonce": nonce, "at": time.time()}):
            return nonce
        held = _lock_held(session_id, CAL_LOCK)
        if held is None:
            continue                       # released between the create and this read: create again
        try:
            age = time.time() - float(held.get("at") or 0)
        except (TypeError, ValueError):
            age = CAL_LOCK_S
        if age < CAL_LOCK_S:
            raise HTTPException(409, CALIBRATING_TEXT)
        # A crashed run's lock: delete exactly that one (a request that took it over first keeps its own), then
        # create again.
        delete_lock_if(session_id, CAL_LOCK, held.get("nonce"))
    raise HTTPException(409, CALIBRATING_TEXT)


def release_calibration_lock(session_id: str, nonce: str):
    try:
        delete_lock_if(session_id, CAL_LOCK, nonce)
    except Exception as exc:               # a lock left behind expires after CAL_LOCK_S
        log_stage(session_id, "cleanup", time.monotonic(), "error", type(exc).__name__)


def _lock_body(raw: bytes | None) -> dict | None:
    """A lock file's content; {} for one that can't be read (a crashed write), None when there is none."""
    if raw is None:
        return None
    try:
        body = json.loads(raw)
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _lock_held(session_id: str, name: str) -> dict | None:
    if SESSIONS_BUCKET:
        return _lock_body(bucket_read(f"sessions/{session_id}/{name}"))
    path = SESSIONS_DIR / session_id / name
    return _lock_body(path.read_bytes() if path.exists() else None)


_local_locks = threading.Lock()           # local store: the read and the delete below as one step


def delete_lock_if(session_id: str, name: str, nonce) -> bool:
    """Delete a lock file only while it holds `nonce`, never one another request has taken since."""
    if SESSIONS_BUCKET:
        blob = _bucket().get_blob(f"sessions/{session_id}/{name}")
        if blob is None:
            return False
        try:
            held = _lock_body(blob.download_as_bytes(if_generation_match=blob.generation))
            if held.get("nonce") != nonce:
                return False
            blob.delete(if_generation_match=blob.generation)
            return True
        except (NotFound, PreconditionFailed):
            return False
    with _local_locks:
        path = SESSIONS_DIR / session_id / name
        held = _lock_body(path.read_bytes() if path.exists() else None)
        if held is None or held.get("nonce") != nonce:
            return False
        path.unlink(missing_ok=True)
        return True


async def _measure(session_id: str, user: str, video: UploadFile, task: dict, ext: str, keep: bool, total: float):
    started = time.monotonic()
    # Named calibration<ext>: visual names the kept features after it (calibration_evaluate.parquet).
    # Streamed, never read whole into memory: ten parallel 32 MiB clips would otherwise exhaust an instance.
    media = await asyncio.to_thread(store_stream, session_id, f"calibration{ext}", video.file)
    await video.close()
    status, unavailable = "complete", []
    measured = MOCK                        # mock measures nothing and keeps the demo's step times, as before
    try:
        if keep:                           # step times are training data: only with consent
            await asyncio.to_thread(store_write, session_id, "gaze_task.json", json.dumps(task, indent=1).encode())
        log_stage(session_id, "calibration_upload", started)
        if not MOCK:
            job = {"session_id": session_id, "media_uri": media, "media_path": media, "keep_features": keep}
            _busy["n"] += 1
            try:
                await call("visual", session_id, f"{VISUAL_URL}/analyze", job)
                measured = True
            except ServiceError as e:
                status, unavailable = "partial", [{"service": "visual", "detail": str(e)}]
            finally:
                _busy["n"] -= 1
    finally:
        await asyncio.to_thread(delete_media, media)
        if not measured:                   # visual measured nothing (down, or a bug): step times alone aren't kept,
            keep = False                   # and the reply doesn't say measurements were
        if keep:
            # A "no" then "yes" meanwhile deleted the step times, and kept features need them. Written before consent
            # is read again, never after: a withdrawal writes consent first and deletes after, so either the read
            # below sees it or its delete comes after this write.
            await asyncio.to_thread(store_write, session_id, "gaze_task.json", json.dumps(task, indent=1).encode())
            keep = await asyncio.to_thread(may_keep, session_id, user)   # withdrawn while visual measured: keep nothing
        if not keep:                       # visual's shadow mode writes gaze aggregates next to the clip
            await asyncio.to_thread(drop_calibration_data, session_id)
    log_stage(session_id, "calibration_total", total, "ok" if status == "complete" else "error",
              unavailable[0]["detail"] if unavailable else None)
    return {"session_id": session_id, "keep_features": keep, "completed": bool(task.get("completed")),
            "status": status, "unavailable": unavailable}


WITHDRAW_CODE = re.compile(r"^[0-9a-f]{64}$")


@app.post("/consent/withdraw")
async def consent_withdraw(request: Request):
    """Withdraw training consent for every session of this browser and delete its kept features
    (and any calibration clip still stored).

    Body: {} from the page (this browser, by its cookie), or {"withdraw_code": ...} (returned when
    consent was given) from anywhere else, e.g.
      curl -X POST <api>/consent/withdraw -H 'content-type: application/json' -d '{"withdraw_code": "<code>"}'
    or {"client_id": ...}: the random id of the page served at "/" until 2 Dec 2026, which filed consents
    under it and never showed a code ("/" still withdraws them). It grants withdrawal only.
    """
    # Only an empty body or {} means "this browser": a hand-typed request that got the JSON or the key wrong must
    # be told so, not answered "0 withdrawn" for whatever identity the request happened to carry.
    raw = await request.body()
    try:
        body = json.loads(raw) if raw.strip() else {}
    except (ValueError, RecursionError):   # RecursionError: JSON nested too deep
        raise HTTPException(400, "Request body must be JSON")
    if not isinstance(body, dict) or set(body) - {"withdraw_code", "client_id"}:
        raise HTTPException(422, 'Send {"withdraw_code": "<64 hex characters>"}, or {} for this browser.')
    code, legacy = body.get("withdraw_code"), body.get("client_id")
    # By key, not value: {"withdraw_code": null} is a code that's missing, not "this browser".
    if "withdraw_code" in body:
        if not isinstance(code, str) or not WITHDRAW_CODE.fullmatch(code.strip().lower()):
            raise HTTPException(422, "withdraw_code must be 64 hex characters.")
        h = code.strip().lower()
    elif "client_id" in body:
        # That page made crypto.randomUUID() values, or digits where it had none.
        if not isinstance(legacy, str) or not LEGACY_CLIENT_ID.fullmatch(legacy):
            raise HTTPException(422, "client_id must be the earlier page's id.")
        h = user_hash(legacy)
    else:
        h = current_user(request)
    # Limited per code and per instance; per code (not per browser) so nobody can use up someone
    # else's withdrawals.
    with withdrawal_place():
        rate_limit(request, "withdraw", per_browser=10, per_instance=300, who=h)
        withdrawn = await asyncio.to_thread(withdraw_consents, h)
    print(json.dumps({"severity": "INFO", "service": "api-service", "stage": "consent_withdraw",
                      "user": h[:12], "sessions": len(withdrawn), "status": "ok"}), flush=True)
    return {"user": h[:12], "withdrawn_sessions": len(withdrawn)}


WITHDRAWALS_AT_ONCE = 2
WITHDRAWAL_RETRY_AFTER_S = 30
_withdrawing = 0                    # withdrawals running on this instance now (under _hits_lock)


@contextlib.contextmanager
def withdrawal_place():
    """One of this instance's few withdrawal places for the request's whole life. A withdrawal reads and lists
    each indexed session (a code may have hundreds), so a few at once must not hold every request slot, nor the
    threads uploads and storage use. Before the per-code budget: a refusal doesn't spend it."""
    global _withdrawing
    with _hits_lock:
        if _withdrawing >= WITHDRAWALS_AT_ONCE:
            raise HTTPException(429, "Other withdrawals are running on the server right now. Try again in a minute.",
                                headers={"Retry-After": str(WITHDRAWAL_RETRY_AFTER_S)})
        _withdrawing += 1
    try:
        yield
    finally:
        with _hits_lock:
            _withdrawing -= 1


CALIBRATION_DATA = {"calibration_evaluate.parquet", "gaze_task.json", "visual_shadow.json"}


def drop_calibration_data(session_id: str) -> bool:
    """Delete what a calibration leaves besides consent.json; True if anything was there."""
    found = False
    for name in store_files(session_id):
        if name in CALIBRATION_DATA or name.startswith("calibration."):
            store_delete(session_id, name)
            found = True
    return found


# Consent records are found by user_hash through a small index, consents/<user_hash>/<session_id>
# (locally SESSIONS_DIR/_consents/...): a withdrawal lists its own entries instead of reading every
# consent.json there is. The first withdrawal on a store from before the index builds it once.
CONSENT_INDEX_BUILT = "consents/.built"
_consent_index = {"built_for": None}       # the store (bucket or folder) this process has indexed
_consent_index_lock = threading.Lock()


def index_consent(h: str, session_id: str):
    if SESSIONS_BUCKET:
        bucket_write(f"consents/{h}/{session_id}", b"1")
    else:
        folder = SESSIONS_DIR / "_consents" / h
        folder.mkdir(parents=True, exist_ok=True)
        (folder / session_id).write_bytes(b"1")


def unindex_consent(h: str, session_id: str):
    if SESSIONS_BUCKET:
        bucket_delete(f"consents/{h}/{session_id}")
    else:
        (SESSIONS_DIR / "_consents" / h / session_id).unlink(missing_ok=True)


def indexed_consents(h: str) -> list[str]:
    build_consent_index()
    if SESSIONS_BUCKET:
        prefix = f"consents/{h}/"
        return sorted(k[len(prefix):] for k in bucket_list(prefix) if SESSION_ID.fullmatch(k[len(prefix):]))
    folder = SESSIONS_DIR / "_consents" / h
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def build_consent_index():
    """Once per store: index the consent records written before the index existed."""
    store = SESSIONS_BUCKET or str(SESSIONS_DIR.resolve())
    with _consent_index_lock:
        if _consent_index["built_for"] == store:
            return
        marker = SESSIONS_DIR / "_consents" / ".built"
        built = bucket_read(CONSENT_INDEX_BUILT) is not None if SESSIONS_BUCKET else marker.exists()
        if not built:
            for sid in store_sessions_with("consent.json"):
                consent = store_read_json(sid, "consent.json") or {}
                if WITHDRAW_CODE.fullmatch(str(consent.get("user_hash") or "")):
                    index_consent(consent["user_hash"], sid)
            if SESSIONS_BUCKET:
                bucket_write(CONSENT_INDEX_BUILT, b"1")
            else:
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_bytes(b"1")
        _consent_index["built_for"] = store


def withdraw_consents(h: str) -> list[str]:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    withdrawn = []
    for sid in indexed_consents(h):
        consent = store_read_json(sid, "consent.json")
        if not consent or consent.get("user_hash") != h:
            unindex_consent(h, sid)        # deleted since, or a stale entry
            continue
        changed = False
        if not consent.get("withdrawn_at"):
            consent["withdrawn_at"] = now
            store_write(sid, "consent.json", json.dumps(consent, indent=1).encode())
            changed = consent.get("training_consent") is True     # a declined one had nothing to withdraw
        if drop_calibration_data(sid):
            changed = True
        if changed:                        # a second withdrawal reports 0, not the same sessions again
            withdrawn.append(sid)
        # Withdrawn and cleaned: off the index, so a later withdrawal doesn't read and list it all over again. A
        # consent given again meanwhile (session_consent writes consent.json, then its index entry) keeps it. So
        # does a calibration's lock: visual may still write features (a run whose api-service died can't drop them
        # at its end), and only a later withdrawal reaches them.
        if CAL_LOCK in store_files(sid):
            continue
        unindex_consent(h, sid)
        again = store_read_json(sid, "consent.json")
        if again and again.get("user_hash") == h and not again.get("withdrawn_at"):
            index_consent(h, sid)
    return withdrawn


practice.install(app, sys.modules[__name__])
sessions_db.install(app, sys.modules[__name__])
