"""Front desk for the app: serves the web page and calls the audio, visual and RAG services.

The browser only talks to this service. One practice answer is one session:
POST /analyze saves the uploaded video to the shared sessions folder, asks audio and
visual to analyze that file, then sends the transcript plus delivery signals to the
RAG evaluator.
"""
import asyncio
import contextvars
import json
import os
import re
import shutil
import uuid
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse

AUDIO_URL = os.environ.get("AUDIO_URL", "http://localhost:8001")
VISUAL_URL = os.environ.get("VISUAL_URL", "http://localhost:8002")
RAG_URL = os.environ.get("RAG_URL", "http://localhost:8090")
SESSIONS_DIR = Path(os.environ.get("SESSIONS_DIR", "sessions"))
STATIC_DIR = Path(__file__).parent / "static"
# Audio and visual on CPU take about 1-2x the clip length, so allow long calls.
TIMEOUT = httpx.Timeout(900, connect=5)
SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi"}

app = FastAPI(title="api-service")
REQUEST_ID = contextvars.ContextVar("request_id", default="")
_tokens: dict[str, tuple[str, float]] = {}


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


async def auth_headers(url: str, session_id: str = "") -> dict:
    headers = {"X-Request-ID": REQUEST_ID.get()}
    if session_id:
        headers["X-Session-ID"] = session_id
    if url.startswith("https://"):
        from google.auth.transport.requests import Request as AuthRequest
        from google.oauth2.id_token import fetch_id_token
        audience = "https://" + url.split("/", 3)[2]
        token, expires = _tokens.get(audience, ("", 0))
        if time.monotonic() >= expires:
            token = await asyncio.to_thread(fetch_id_token, AuthRequest(), audience)
            _tokens[audience] = (token, time.monotonic() + 50 * 60)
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
    except Exception as e:
        raise ServiceError(service, f"unreachable ({type(e).__name__})") from e
    if r.status_code != 200:
        raise ServiceError(service, f"HTTP {r.status_code}: {r.text[:300]}")
    return r.json()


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


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
async def health():
    names = ("audio", "visual", "rag")
    states = await asyncio.gather(*(service_status(u) for u in (AUDIO_URL, VISUAL_URL, RAG_URL)))
    return {"ok": True, "services": dict(zip(names, states))}


@app.get("/sample")
def sample():
    result = json.loads((STATIC_DIR / "sample.json").read_text())
    result["sample"] = True
    return result


@app.post("/questions")
async def questions(request: Request):
    """Forward JD + résumé to the RAG service, which picks questions from the bank."""
    try:
        payload = await request.json()
    except ValueError:
        raise HTTPException(400, "Request body must be JSON")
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
    session_id = session_id.strip() or new_session_id()
    if not SESSION_ID.match(session_id):
        raise HTTPException(422, "Session ID can only use letters, digits, - and _ (max 64).")
    ext = Path(video.filename or "").suffix.lower()
    if ext not in VIDEO_EXTS:
        raise HTTPException(422, f"Unsupported file type '{ext}'.")

    # Named after the session: visual uses the file name as its output folder.
    session_dir = SESSIONS_DIR / session_id
    session_dir.mkdir(parents=True, exist_ok=True)
    media_path = session_dir / f"{session_id}{ext}"
    with media_path.open("wb") as f:
        shutil.copyfileobj(video.file, f)

    job = {"session_id": session_id, "media_path": str(media_path)}
    # Graceful degradation: one failed service shouldn't throw away the others' results.
    # Audio and visual run in parallel; whichever succeeds is returned, with a note on what's missing.
    outcomes = await asyncio.gather(
        post_json("audio", f"{AUDIO_URL}/analyze", job),
        post_json("visual", f"{VISUAL_URL}/analyze", job),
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
        raise HTTPException(502, "; ".join(u["detail"] for u in unavailable))
    audio, visual = found.get("audio"), found.get("visual")

    signals = delivery_signals(audio or {}, visual or {})
    evaluation = None
    question = question_text.strip() or None
    # Grading reads the transcript, so it only runs when audio succeeded and something was said.
    if (question or question_id) and audio and audio.get("transcript", "").strip():
        ask = {"answer_text": audio["transcript"], "delivery_signals": signals, "session_id": session_id}
        if company_specific:
            ask.update(company_specific=True, company=company)
        # A bank id lets RAG use the question's competencies; free text works too.
        ask.update({"question_id": question_id} if question_id else {"question": question})
        try:
            evaluation = await post_json("rag", f"{RAG_URL}/v1/answers/evaluate", ask)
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
    (session_dir / "result.json").write_text(json.dumps(result, indent=1))
    return result
