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
  DATABASE_URL                     saved sessions (Postgres in compose); unset = SQLite in SESSIONS_DIR

Saved sessions and progress (sessions_db.py): /analyze with a client_id saves one row per
answer; GET /sessions, GET /sessions/{id}, GET /progress, DELETE /sessions read it back.

Consented gaze training data (docs/gaze_training_data.md): POST /sessions/{id}/consent,
POST /sessions/{id}/calibration and POST /consent/withdraw.
"""
import asyncio
import contextvars
import hashlib
import hmac
import json
import os
import re
import shutil
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from google.api_core.exceptions import GoogleAPICallError

import practice
import sessions_db

AUDIO_URL = os.environ.get("AUDIO_URL", "http://localhost:8001")
VISUAL_URL = os.environ.get("VISUAL_URL", "http://localhost:8002")
RAG_URL = os.environ.get("RAG_URL", "http://localhost:8090")
SESSIONS_DIR = Path(os.environ.get("SESSIONS_DIR", "sessions"))
SESSIONS_BUCKET = os.environ.get("SESSIONS_BUCKET", "")
MOCK = os.environ.get("MOCK", "") == "1"
GAZE_USER_HASH_SALT = os.environ.get("GAZE_USER_HASH_SALT", "dev-salt-not-for-production")
GAZE_TARGETS = {"camera", "screen_script", "desk_note", "top_left", "top_right", "bottom_left", "bottom_right"}
CONSENT_SCHEMA = 1
STATIC_DIR = Path(__file__).parent / "static"
# Audio and visual on CPU take about 1-2x the clip length, so allow long calls.
TIMEOUT = httpx.Timeout(900, connect=5)
SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi"}

app = FastAPI(title="api-service", description=__doc__)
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
        return response
    finally:
        print(json.dumps({"severity": "INFO" if status < 400 else "ERROR", "service": "api-service",
            "stage": "request", "request_id": rid, "endpoint": request.url.path,
            "duration_ms": round((time.monotonic() - started) * 1000),
            "status": "ok" if status < 400 else "error", "http_status": status}), flush=True)
        REQUEST_ID.reset(token)


# ---- storage: local folder (compose) or the sessions bucket (Cloud Run) ----

def _bucket():
    from google.cloud import storage  # imported here so local runs and tests need no GCP library

    return storage.Client().bucket(SESSIONS_BUCKET)


def bucket_write(name: str, data: bytes):
    _bucket().blob(name).upload_from_string(data)


def bucket_read(name: str) -> bytes | None:
    blob = _bucket().blob(name)
    return blob.download_as_bytes() if blob.exists() else None


def bucket_delete(name: str):
    blob = _bucket().blob(name)
    if blob.exists():
        blob.delete()


def bucket_list(prefix: str) -> list[str]:
    return [b.name for b in _bucket().list_blobs(prefix=prefix)]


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
        return sorted(k.split("/")[1] for k in bucket_list("sessions/") if k.endswith(suffix) and k.count("/") == 2)
    if not SESSIONS_DIR.exists():
        return []
    return sorted(p.name for p in SESSIONS_DIR.iterdir() if (p / name).exists())


def save_upload(session_id: str, ext: str, fileobj) -> str:
    """Store the video and return the address audio and visual should read it from."""
    if SESSIONS_BUCKET:
        name = f"sessions/{session_id}/raw{ext}"
        bucket_write(name, fileobj.read())
        return f"gs://{SESSIONS_BUCKET}/{name}"
    # Named after the session: visual uses the file name as its output folder.
    session_dir = SESSIONS_DIR / session_id
    session_dir.mkdir(parents=True, exist_ok=True)
    media_path = session_dir / f"{session_id}{ext}"
    with media_path.open("wb") as f:
        shutil.copyfileobj(fileobj, f)
    return str(media_path)


def save_result(session_id: str, result: dict):
    text = json.dumps(result, indent=1)
    if SESSIONS_BUCKET:
        bucket_write(f"sessions/{session_id}/result.json", text.encode())
    else:
        (SESSIONS_DIR / session_id / "result.json").write_text(text)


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


async def call(service: str, session_id: str, url: str, payload: dict) -> dict:
    """post_json with a stage log line."""
    started = time.monotonic()
    try:
        result = await post_json(service, url, payload)
    except ServiceError as e:
        log_stage(session_id, service, started, "error", str(e))
        raise
    log_stage(session_id, service, started)
    return result


async def service_status(url: str) -> str:
    try:
        # Private Cloud Run services scale to zero; a cold start takes several seconds.
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(f"{url}/health", headers=await auth_headers(url))
        return "ok" if r.status_code == 200 else f"HTTP {r.status_code}"
    except Exception:
        return "down"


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

@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
async def health():
    """Liveness of this service plus a reachability check of the three services behind it."""
    names = ("audio", "visual", "rag")
    if MOCK:
        states = ("mock",) * 3
    else:
        states = await asyncio.gather(*(service_status(u) for u in (AUDIO_URL, VISUAL_URL, RAG_URL)))
    return {"ok": True, "mock": MOCK, "storage": f"gs://{SESSIONS_BUCKET}" if SESSIONS_BUCKET else str(SESSIONS_DIR),
            "history": await asyncio.to_thread(history_status), "services": dict(zip(names, states))}


@app.get("/live")
def live():
    return {"ok": True}


@app.get("/ready")
def ready():
    if os.environ.get("RUNTIME_ENV") == "kubernetes":
        if not os.environ.get("DATABASE_URL", "").startswith("postgresql") or not SESSIONS_BUCKET or GAZE_USER_HASH_SALT == "dev-salt-not-for-production":
            raise HTTPException(503, "Kubernetes requires Postgres, shared GCS storage and a shared non-default salt")
    backend = history_status()
    if backend == "down":
        raise HTTPException(503, "Session history is unavailable")
    return {"ready": True, "history": backend, "pod": os.environ.get("HOSTNAME", "local")}


def history_status() -> str:
    try:
        sessions_db.engine()
        return sessions_db.backend_name()
    except Exception:
        return "down"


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
    except ValueError:
        raise HTTPException(400, "Request body must be JSON")
    if MOCK:
        return {"mock": True, "questions": [sample_result()["question"]]}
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


@app.post("/analyze")
async def analyze(
    request: Request,
    video: UploadFile = File(...),
    session_id: str = Form(""),
    question_id: str = Form(""),
    question_text: str = Form(""),
    company_specific: bool = Form(False),
    company: str = Form(""),
    practice_id: str = Form(""),
    attempt_id: str = Form(""),
    client_id: str = Form(""),
    parent_session_id: str = Form(""),
):
    """Analyze one recorded answer: audio + visual in parallel, then the RAG evaluator."""
    total = time.monotonic()
    session_id = session_id.strip() or new_session_id()
    if not SESSION_ID.match(session_id):
        raise HTTPException(422, "Session ID can only use letters, digits, - and _ (max 64).")
    if not practice_id and re.fullmatch(r"p[a-f0-9]{24}_[A-Za-z0-9_-]{1,32}", session_id):
        raise HTTPException(422, "This session namespace is reserved for authenticated practice rounds")
    ext = Path(video.filename or "").suffix.lower()
    if ext not in VIDEO_EXTS:
        raise HTTPException(422, f"Unsupported file type '{ext}'.")
    question = question_text.strip() or None
    prepared = None
    if practice_id:
        # Hash the upload without loading the whole video into memory; stable attempt IDs make retries safe.
        digest = hashlib.sha256()
        while chunk := video.file.read(1024 * 1024):
            digest.update(chunk)
        video.file.seek(0)
        prepared = practice.prepare_answer(sys.modules[__name__], request, practice_id, question_id,
                                           attempt_id or uuid.uuid4().hex, digest.hexdigest())
        session_id = prepared["session_id"]
        question = prepared["question"]["question_text"]
        company = prepared["question"].get("company_context", {}).get("company", "")
        company_specific = bool(company)
        if prepared["existing"]:
            cached = store_read_json(session_id, "result.json")
            if cached:
                return cached
            raise HTTPException(409, "Answer was already graded through the text API; use a new attempt_id")

    if MOCK:
        if prepared:
            raise HTTPException(503, "Tracked practice requires the real gateway; mock only the downstream services")
        result = sample_result()
        result.update({"session_id": session_id, "mock": True,
                       "question": {"question_id": question_id or None, "question_text": question}})
        result.setdefault("grading", {"status": "done", "reason": None})
        remember(result, client_id, parent_session_id)
        store_write(session_id, "result.json", json.dumps(result, indent=1).encode())
        log_stage(session_id, "total", total)
        return result

    started = time.monotonic()
    media = save_upload(session_id, ext, video.file)
    log_stage(session_id, "upload", started)

    # media_uri is the contract (local path or gs://); media_path is what the MS2 services still read.
    job = {"session_id": session_id, "media_uri": media, "media_path": media}
    # Graceful degradation: one failed service shouldn't throw away the others' results.
    # Audio and visual run in parallel; whichever succeeds is returned, with a note on what's missing.
    outcomes = await asyncio.gather(
        call("audio", session_id, f"{AUDIO_URL}/analyze", job),
        call("visual", session_id, f"{VISUAL_URL}/analyze", job),
        return_exceptions=True,
    )
    unavailable, found = [], {}
    for service, outcome in zip(("audio", "visual"), outcomes):
        if isinstance(outcome, ServiceError):
            unavailable.append({"service": service, "detail": str(outcome)})
        elif isinstance(outcome, BaseException):
            raise outcome                                   # a bug, not an outage: fail loudly
        else:
            found[service] = outcome
    if not found:
        detail = "; ".join(u["detail"] for u in unavailable)
        log_stage(session_id, "total", total, "error", detail)
        raise HTTPException(502, detail)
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
            result["practice"] = practice.record_answer(sys.modules[__name__], prepared, evaluation, audio["transcript"])
            # Concurrent retries use the first committed model result consistently.
            result["evaluation"] = result["practice"]["evaluation"]
        except HTTPException as exc:
            result["practice"] = {"practice_id": practice_id, "memory_updated": False, "error": exc.detail}
        except (OSError, GoogleAPICallError) as exc:
            log_stage(session_id, "memory", total, "error", type(exc).__name__)
            result["practice"] = {"practice_id": practice_id, "memory_updated": False,
                                  "error": "Memory storage unavailable; retry with the same attempt_id"}
    elif prepared:
        result["practice"] = {"practice_id": practice_id, "memory_updated": False}
    remember(result, client_id, parent_session_id)
    save_result(session_id, result)
    log_stage(session_id, "total", total)
    return result


def remember(result: dict, client_id: str, parent_session_id: str = ""):
    """Add the answer to this browser's history. A database outage never fails the analysis:
    the result says history.saved = false and the page can tell the user."""
    if not client_id:
        result["history"] = {"saved": False, "reason": "no_client_id"}
        return
    started = time.monotonic()
    try:
        row = sessions_db.record(result, user_hash(client_id), parent_session_id.strip() or None)
        result["history"] = {"saved": True, "parent_session_id": row["parent_session_id"]}
        log_stage(result["session_id"], "history", started)
    except Exception as exc:  # SQLAlchemy, driver or disk errors alike
        result["history"] = {"saved": False, "reason": "history_unavailable"}
        log_stage(result["session_id"], "history", started, "error", type(exc).__name__)


# ---- consented gaze training data: consent, calibration task, withdrawal ----

def user_hash(client_id: str) -> str:
    """Pseudonymous, stable per browser/account; the salt keeps it from being reversed by guessing."""
    return hmac.new(GAZE_USER_HASH_SALT.encode(), client_id.encode(), hashlib.sha256).hexdigest()


def check_session_id(session_id: str):
    if not SESSION_ID.match(session_id):
        raise HTTPException(422, "Session ID can only use letters, digits, - and _ (max 64).")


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
        if not isinstance(st, dict) or st.get("target") not in GAZE_TARGETS:
            bad(f"step {i}: target must be one of {sorted(GAZE_TARGETS)}")
        try:
            start, end = float(st["start_s"]), float(st["end_s"])
        except (KeyError, TypeError, ValueError):
            bad(f"step {i}: start_s and end_s must be numbers")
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
    except ValueError:
        raise HTTPException(400, "Request body must be JSON")
    agree = body.get("training_consent")
    client_id = body.get("client_id")
    version = body.get("consent_version")
    if not isinstance(agree, bool) or not isinstance(client_id, str) or not client_id or not isinstance(version, str):
        raise HTTPException(422, "Body needs training_consent (bool), consent_version (str) and client_id (str).")
    record = {
        "schema_version": CONSENT_SCHEMA,
        "session_id": session_id,
        "user_hash": user_hash(client_id),
        "training_consent": agree,
        "consent_version": version,
        "consented_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "withdrawn_at": None,
    }
    store_write(session_id, "consent.json", json.dumps(record, indent=1).encode())
    print(json.dumps({"severity": "INFO", "service": "api-service", "stage": "consent", "session_id": session_id,
                      "training_consent": agree, "user": record["user_hash"][:12], "status": "ok"}), flush=True)
    # The withdrawal code is the full pseudonym. Whoever keeps it can withdraw without this
    # browser (cleared storage, another device, by email to the team): POST /consent/withdraw.
    return {"session_id": session_id, "training_consent": agree, "user": record["user_hash"][:12],
            "withdraw_code": record["user_hash"]}


def consent_allows_keeping(consent: dict | None) -> bool:
    return bool(consent) and consent.get("training_consent") is True and not consent.get("withdrawn_at")


@app.post("/sessions/{session_id}/calibration")
async def session_calibration(session_id: str, video: UploadFile = File(...), gaze_task: str = Form(...)):
    """Save the one-minute calibration clip + its step times; visual keeps the features only with consent."""
    total = time.monotonic()
    check_session_id(session_id)
    try:
        task = validate_gaze_task(json.loads(gaze_task))
    except ValueError:
        raise HTTPException(422, "gaze_task must be JSON")
    ext = Path(video.filename or "").suffix.lower() or ".webm"
    if ext not in VIDEO_EXTS:
        raise HTTPException(422, f"Unsupported file type '{ext}'.")
    task["session_id"] = session_id
    keep = consent_allows_keeping(store_read_json(session_id, "consent.json"))

    started = time.monotonic()
    media = store_write(session_id, f"calibration{ext}", await video.read())
    store_write(session_id, "gaze_task.json", json.dumps(task, indent=1).encode())
    log_stage(session_id, "calibration_upload", started)

    status, unavailable = "complete", []
    if not MOCK:
        job = {"session_id": session_id, "media_uri": media, "media_path": media, "keep_features": keep}
        try:
            await call("visual", session_id, f"{VISUAL_URL}/analyze", job)
        except ServiceError as e:
            status, unavailable = "partial", [{"service": "visual", "detail": str(e)}]
    log_stage(session_id, "calibration_total", total, "ok" if status == "complete" else "error",
              unavailable[0]["detail"] if unavailable else None)
    return {"session_id": session_id, "keep_features": keep, "completed": bool(task.get("completed")),
            "status": status, "unavailable": unavailable}


WITHDRAW_CODE = re.compile(r"^[0-9a-f]{64}$")


@app.post("/consent/withdraw")
async def consent_withdraw(request: Request):
    """Withdraw training consent for every session of this browser/account and delete its kept features.

    Body: {"client_id": ...} from the page, or {"withdraw_code": ...} (returned when consent was
    given) from anywhere else, e.g.
      curl -X POST <api>/consent/withdraw -H 'content-type: application/json' -d '{"withdraw_code": "<code>"}'
    """
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "Request body must be JSON")
    client_id, code = body.get("client_id"), body.get("withdraw_code")
    if isinstance(code, str) and WITHDRAW_CODE.fullmatch(code.strip().lower()):
        h = code.strip().lower()
    elif isinstance(client_id, str) and client_id:
        h = user_hash(client_id)
    else:
        raise HTTPException(422, "Body needs client_id (str) or withdraw_code (64 hex characters).")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    withdrawn = []
    for sid in store_sessions_with("consent.json"):
        consent = store_read_json(sid, "consent.json")
        if not consent or consent.get("user_hash") != h:
            continue
        if not consent.get("withdrawn_at"):
            consent["withdrawn_at"] = now
            store_write(sid, "consent.json", json.dumps(consent, indent=1).encode())
        store_delete(sid, "calibration_evaluate.parquet")
        withdrawn.append(sid)
    print(json.dumps({"severity": "INFO", "service": "api-service", "stage": "consent_withdraw",
                      "user": h[:12], "sessions": len(withdrawn), "status": "ok"}), flush=True)
    return {"user": h[:12], "withdrawn_sessions": len(withdrawn)}


practice.install(app, sys.modules[__name__])
sessions_db.install(app, sys.modules[__name__])
