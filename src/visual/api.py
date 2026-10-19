"""HTTP entry point for the visual service.

Same interface as the audio service: the backend saves the upload to the shared
sessions folder, then calls POST /analyze with the session id and that path.
Returns visual.json (see scripts/aggregate.py for the schema).
"""
from pathlib import Path

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

import pipeline

app = FastAPI(title="visual-service")


class AnalyzeRequest(BaseModel):
    # Letters, numbers, - and _ only, same rule as the audio service.
    session_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    media_path: str


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/analyze")
def analyze(req: AnalyzeRequest):
    if not Path(req.media_path).is_file():
        raise HTTPException(status_code=422, detail=f"video not found: {req.media_path}")
    # force_all: the pipeline caches by file name, and a new upload must never reuse an old result
    result = pipeline.main(req.media_path, force_all=True)
    result["session_id"] = req.session_id
    return result
