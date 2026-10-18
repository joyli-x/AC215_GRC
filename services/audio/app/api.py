"""HTTP entry point for the audio service (Person A).

Person 5's job queue calls POST /analyze with a session id and the path of
the uploaded recording in shared storage. Interface: schemas/README.md section 6.
"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app.pipeline import StageError, run_pipeline
from app.stages import s1_transcribe

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Load WhisperX once when the server starts, so the first request isn't slow.
    s1_transcribe.load_models()
    yield


app = FastAPI(title="audio-service", lifespan=lifespan)


class AnalyzeRequest(BaseModel):
    # Letters, numbers, - and _ only, so a session id can't escape the sessions folder ("../x").
    session_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    media_path: str


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/analyze")
def analyze(req: AnalyzeRequest):
    try:
        return run_pipeline(req.session_id, req.media_path)
    except StageError as e:
        bad_input = e.stage == "s0_prep" and isinstance(e.original, (FileNotFoundError, ValueError))
        raise HTTPException(
            status_code=422 if bad_input else 500,
            detail={"error": f"{type(e.original).__name__}: {e.original}", "stage": e.stage},
        )