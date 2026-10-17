from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from app.pipeline import run_pipeline

app = FastAPI(title="audio-service")


class AnalyzeRequest(BaseModel):
    session_id: str
    media_path: str


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/analyze")
def analyze(req: AnalyzeRequest):
    try:
        return run_pipeline(req.session_id, req.media_path)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=f"media not found: {e}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))