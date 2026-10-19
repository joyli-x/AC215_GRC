"""Front desk for the app: serves the web page and calls the audio, visual and RAG services.

The browser only talks to this service. One practice answer is one session:
POST /analyze saves the uploaded video to the shared sessions folder, asks audio and
visual to analyze that file, then sends the transcript plus delivery signals to the
RAG evaluator.
"""
import asyncio
import json
import os
import re
import shutil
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
STATIC_DIR = Path(__file__).parent / "static"
# Audio and visual on CPU take about 1-2x the clip length, so allow long calls.
TIMEOUT = httpx.Timeout(900, connect=5)
SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi"}

app = FastAPI(title="api-service")


class ServiceError(Exception):
    def __init__(self, service: str, detail: str):
        super().__init__(f"{service} service failed: {detail}")
        self.service = service


async def post_json(service: str, url: str, payload: dict) -> dict:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            r = await client.post(url, json=payload)
    except httpx.HTTPError as e:
        raise ServiceError(service, f"unreachable ({type(e).__name__})") from e
    if r.status_code != 200:
        raise ServiceError(service, f"HTTP {r.status_code}: {r.text[:300]}")
    return r.json()


async def service_status(url: str) -> str:
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            r = await client.get(f"{url}/health")
        return "ok" if r.status_code == 200 else f"HTTP {r.status_code}"
    except httpx.HTTPError:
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
    payload = await request.json()
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        r = await client.post(f"{RAG_URL}/v1/questions/select", json=payload)
    return JSONResponse(r.json(), status_code=r.status_code)


@app.post("/analyze")
async def analyze(
    video: UploadFile = File(...),
    session_id: str = Form(""),
    question_id: str = Form(""),
    question_text: str = Form(""),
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
    try:
        audio, visual = await asyncio.gather(
            post_json("audio", f"{AUDIO_URL}/analyze", job),
            post_json("visual", f"{VISUAL_URL}/analyze", job),
        )
        signals = delivery_signals(audio, visual)
        evaluation = None
        question = question_text.strip() or None
        if (question or question_id) and audio.get("transcript", "").strip():
            ask = {"answer_text": audio["transcript"], "delivery_signals": signals}
            # A bank id lets RAG use the question's competencies; free text works too.
            ask.update({"question_id": question_id} if question_id else {"question": question})
            evaluation = await post_json("rag", f"{RAG_URL}/v1/answers/evaluate", ask)
    except ServiceError as e:
        raise HTTPException(502, str(e)) from e

    result = {
        "session_id": session_id,
        "question": {"question_id": question_id or None, "question_text": question},
        "visual": visual,
        "audio": audio,
        "delivery_signals": signals,
        "evaluation": evaluation,
    }
    (session_dir / "result.json").write_text(json.dumps(result, indent=1))
    return result
