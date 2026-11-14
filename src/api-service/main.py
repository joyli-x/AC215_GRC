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
"""
import asyncio
import contextvars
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

AUDIO_URL = os.environ.get("AUDIO_URL", "http://localhost:8001")
VISUAL_URL = os.environ.get("VISUAL_URL", "http://localhost:8002")
RAG_URL = os.environ.get("RAG_URL", "http://localhost:8090")
SESSIONS_DIR = Path(os.environ.get("SESSIONS_DIR", "sessions"))
SESSIONS_BUCKET = os.environ.get("SESSIONS_BUCKET", "")
MOCK = os.environ.get("MOCK", "") == "1"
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

def bucket_write(name: str, data: bytes):
    from google.cloud import storage  # imported here so local runs and tests need no GCP library

    storage.Client().bucket(SESSIONS_BUCKET).blob(name).upload_from_string(data)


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
    def __init__(self, service: str, detail: str):
        super().__init__(f"{service} service failed: {detail}")
        self.service = service


async def post_json(service: str, url: str, payload: dict) -> dict:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            r = await client.post(url, json=payload, headers=await auth_headers(url, payload.get("session_id", "")))
    except Exception as e:  # httpx errors, or no identity token available
        raise ServiceError(service, f"unreachable ({type(e).__name__})") from e
    if r.status_code != 200:
        raise ServiceError(service, f"HTTP {r.status_code}: {r.text[:300]}")
    return r.json()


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
        async with httpx.AsyncClient(timeout=3) as client:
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
            "services": dict(zip(names, states))}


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


@app.post("/analyze")
async def analyze(
    video: UploadFile = File(...),
    session_id: str = Form(""),
    question_id: str = Form(""),
    question_text: str = Form(""),
    company_specific: bool = Form(False),
    company: str = Form(""),
):
    """Analyze one recorded answer: audio + visual in parallel, then the RAG evaluator."""
    total = time.monotonic()
    session_id = session_id.strip() or new_session_id()
    if not SESSION_ID.match(session_id):
        raise HTTPException(422, "Session ID can only use letters, digits, - and _ (max 64).")
    ext = Path(video.filename or "").suffix.lower()
    if ext not in VIDEO_EXTS:
        raise HTTPException(422, f"Unsupported file type '{ext}'.")
    question = question_text.strip() or None

    if MOCK:
        result = sample_result()
        result.update({"session_id": session_id, "mock": True,
                       "question": {"question_id": question_id or None, "question_text": question}})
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
    # Grading reads the transcript, so it only runs when audio succeeded and something was said.
    if (question or question_id) and audio and audio.get("transcript", "").strip():
        ask = {"answer_text": audio["transcript"], "delivery_signals": signals, "session_id": session_id}
        if company_specific:
            ask.update(company_specific=True, company=company)
        # A bank id lets RAG use the question's competencies; free text works too.
        ask.update({"question_id": question_id} if question_id else {"question": question})
        try:
            evaluation = await call("rag", session_id, f"{RAG_URL}/v1/answers/evaluate", ask)
        except ServiceError as e:
            unavailable.append({"service": "rag", "detail": str(e)})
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
    }
    save_result(session_id, result)
    log_stage(session_id, "total", total)
    return result
