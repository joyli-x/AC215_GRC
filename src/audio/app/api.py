"""HTTP entry point for the audio service.

The api-service calls POST /analyze with a session id and the path of
the uploaded recording in shared storage. Interface: schemas/README.md section 6.
"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app import mock
from app.pipeline import StageError, run_pipeline
from app.stages import s1_transcribe
from app.stages.s0_prep import MediaTooLong
from google.api_core.exceptions import NotFound

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Load WhisperX once when the server starts, so the first request isn't slow.
    # MOCK=1 (used by CI) skips this: the mock answers from the example JSON, no models needed.
    if not mock.enabled():
        s1_transcribe.load_models()
    yield


app = FastAPI(title="audio-service", lifespan=lifespan)


class AnalyzeRequest(BaseModel):
    # Letters, numbers, - and _ only, so a session id can't escape the sessions folder ("../x").
    session_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    media_uri: str | None = None   # local path or gs://bucket/object
    media_path: str | None = None  # old name, still accepted


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/analyze")
def analyze(req: AnalyzeRequest):
    if mock.enabled():
        return mock.response(req.session_id)
    uri = req.media_uri or req.media_path
    if not uri:
        raise HTTPException(status_code=422, detail={"error": "media_uri is required", "stage": "request"})
    try:
        return run_pipeline(req.session_id, uri)   # works in a private temporary folder, deleted afterwards
    except StageError as e:
        if isinstance(e.original, MediaTooLong):   # a fixed code, so api-service can tell the user the limit
            raise HTTPException(status_code=422, detail={"error": "video_too_long",
                                                         "limit_s": e.original.limit_s, "stage": e.stage})
        bad_input = e.stage == "s0_prep" and isinstance(e.original, (FileNotFoundError, ValueError, NotFound))
        raise HTTPException(
            status_code=422 if bad_input else 500,
            detail={"error": f"{type(e.original).__name__}: {e.original}", "stage": e.stage},
        )
