"""HTTP entry point for the visual service.

Same interface as the audio service: the backend saves the upload, then calls POST /analyze with
the session id and where the video is. Returns visual.json (see scripts/aggregate.py), which is
the rule's answer by default, or the approved trained model's answer in model serving mode.

  media_uri      gs://<bucket>/sessions/<id>/raw.webm (Cloud Run) or a local path (Docker Compose)
  media_path     the older name for a local path; still accepted
  keep_features  true only for sessions whose user consented to training: the per-frame features
                 (evaluate.parquet) are saved next to the video as <video name>_evaluate.parquet,
                 for the training ingest (docs/gaze_training_data.md). Default false: nothing kept.

Every request runs the pipeline in its own temporary folder, deleted afterwards (uploads are all
named raw.webm, so the pipeline's file-name cache must never be shared between sessions), and logs
one JSON line per stage for Cloud Logging. A video longer than MAX_MEDIA_S, or with more than MAX_FPS
frames per second of it (scripts/frames.py), is refused with 422
{"error": "video_too_long", "limit_s": 600, "stage": "v1"}.

Shadow mode: with GAZE_SHADOW_MODEL set (see shadow.py), the promoted gaze model also scores
every frame. Its result is logged (stage "shadow") and, for gs:// uploads, saved next to the video
as visual_shadow.json, but never returned: users keep seeing the rule until the model is switched
on deliberately.

Primary model serving: GAZE_SERVING_MODE=model and GAZE_MODEL_MANIFEST=<immutable release.json>.
/ready rejects invalid releases; /health stays available for liveness. Per-video inference failures
are returned as an explicit rule fallback so deployment smoke tests can reject the rollout.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, model_validator

import mock
import pipeline
import shadow
import serving
from scripts.frames import VideoTooLong

SERVICE = "visual"
_shadow: dict = {"model": None, "error": None, "loaded": False, "tried_at": 0.0}
SHADOW_RETRY_S = 60      # a failed load (e.g. a permission that hasn't propagated yet) is retried
_serving = None


def model_server():
    global _serving
    if _serving is None:
        _serving = serving.ModelServer()
    return _serving


def log(session_id: str | None, stage: str, status: str, duration_ms: int | None = None,
        error: str | None = None, **extra) -> None:
    print(json.dumps({"severity": "ERROR" if status == "error" else "INFO", "service": SERVICE,
                      "session_id": session_id, "stage": stage, "duration_ms": duration_ms,
                      "status": status, "error": error, **extra}, default=str), flush=True)


def shadow_model():
    """Load the shadow model once per container; a failure disables shadow mode, never the service,
    and is retried at most once every SHADOW_RETRY_S seconds."""
    retry = _shadow["error"] is not None and time.monotonic() - _shadow["tried_at"] >= SHADOW_RETRY_S
    if not _shadow["loaded"] or retry:
        _shadow["loaded"] = True
        _shadow["tried_at"] = time.monotonic()
        _shadow["error"] = None
        t0 = time.perf_counter()
        try:
            _shadow["model"] = shadow.ShadowModel.from_env()
            if _shadow["model"]:
                m = _shadow["model"]
                log(None, "shadow_load", "ok", round((time.perf_counter() - t0) * 1000),
                    model_version=m.version, threshold=m.threshold, min_event_s=m.min_s, source=m.source)
        except Exception as e:
            _shadow["error"] = f"{type(e).__name__}: {e}"
            log(None, "shadow_load", "error", round((time.perf_counter() - t0) * 1000), _shadow["error"])
    return _shadow["model"]


@asynccontextmanager
async def lifespan(_app):
    if not mock.enabled():  # MOCK=1 (CI) needs no model
        model_server()
        shadow_model()          # load at startup, so the first request isn't slowed down
    yield


app = FastAPI(title="visual-service", lifespan=lifespan)


class AnalyzeRequest(BaseModel):
    # Letters, numbers, - and _ only, same rule as the audio service.
    session_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    media_uri: str | None = None
    media_path: str | None = None
    keep_features: bool = False

    @model_validator(mode="after")
    def _one_location(self):
        if not (self.media_uri or self.media_path):
            raise ValueError("give media_uri (or media_path)")
        return self

    @property
    def location(self) -> str:
        return self.media_uri or self.media_path


@app.get("/health")
def health():
    if mock.enabled():
        return {"ok": True, "mock": True}
    m = shadow_model()
    return {"ok": True, "serving": model_server().status(), "shadow_model": m.version if m else None, "shadow_error": _shadow["error"]}


@app.get("/ready")
def ready():
    status = {"ready": True, "mode": "mock"} if mock.enabled() else model_server().status()
    if not status["ready"]:
        raise HTTPException(503, status)
    return status


def fetch(uri: str, workdir: Path) -> Path:
    """gs:// is downloaded into workdir; a local path is used as-is."""
    if not uri.startswith("gs://"):
        p = Path(uri)
        if not p.is_file():
            raise HTTPException(status_code=422, detail=f"video not found: {uri}")
        return p
    from google.cloud import storage

    bucket, _, blob = uri[len("gs://"):].partition("/")
    b = storage.Client().bucket(bucket).blob(blob)
    if not b.exists():
        raise HTTPException(status_code=422, detail=f"video not found: {uri}")
    dest = workdir / Path(blob).name
    b.download_to_filename(str(dest))
    return dest


def save_next_to(uri: str, name: str, obj: dict) -> str | None:
    """For gs:// uploads, write obj as <same folder>/<name>; returns where, or None."""
    if not uri.startswith("gs://"):
        return None
    from google.cloud import storage

    bucket, _, blob = uri[len("gs://"):].partition("/")
    target = f"{blob.rsplit('/', 1)[0]}/{name}" if "/" in blob else name
    storage.Client().bucket(bucket).blob(target).upload_from_string(json.dumps(obj, indent=2),
                                                                   content_type="application/json")
    return f"gs://{bucket}/{target}"


def keep_features(req: AnalyzeRequest, video: Path, out_dir: Path) -> str | None:
    """Save evaluate.parquet next to the video, only when the request says the user consented."""
    if not req.keep_features:
        return None
    src = out_dir / pipeline.FILES["v2"]
    name = f"{Path(req.location).stem}_evaluate.parquet"
    if req.location.startswith("gs://"):
        from google.cloud import storage

        bucket, _, blob = req.location[len("gs://"):].partition("/")
        target = f"{blob.rsplit('/', 1)[0]}/{name}" if "/" in blob else name
        storage.Client().bucket(bucket).blob(target).upload_from_filename(str(src))
        return f"gs://{bucket}/{target}"
    dest = Path(req.location).parent / name
    shutil.copy2(src, dest)
    return str(dest)


def run_shadow(req: AnalyzeRequest, out_dir: Path) -> None:
    m = shadow_model()
    if not m:
        return
    t0 = time.perf_counter()
    try:
        result = shadow.compare(pd.read_parquet(out_dir / pipeline.FILES["v2"]), m)
        saved = save_next_to(req.location, "visual_shadow.json", {"session_id": req.session_id, **result})
        summary = {k: v for k, v in result.items() if k not in ("model_events_s", "rule_events_s")}
        log(req.session_id, "shadow", "ok", round((time.perf_counter() - t0) * 1000), saved_to=saved, **summary)
    except Exception as e:
        log(req.session_id, "shadow", "error", round((time.perf_counter() - t0) * 1000), f"{type(e).__name__}: {e}")


@app.post("/analyze")
def analyze(req: AnalyzeRequest):
    if mock.enabled():
        return mock.response(req.session_id)
    t0 = time.perf_counter()
    work = Path(tempfile.mkdtemp(prefix=f"visual_{req.session_id}_"))
    try:
        t_fetch = time.perf_counter()
        video = fetch(req.location, work)
        log(req.session_id, "fetch", "ok", round((time.perf_counter() - t_fetch) * 1000),
            source="gcs" if req.location.startswith("gs://") else "local")
        stage_log = lambda stage, status, ms, err: log(req.session_id, stage, status, ms, err)
        out_dir = work / "out"
        result = pipeline.main(str(video), force_all=True, out_dir=out_dir, session_id=req.session_id,
                               log=stage_log)
        run_shadow(req, out_dir)
        result = model_server().apply(result, out_dir)
        t_keep = time.perf_counter()
        kept = keep_features(req, video, out_dir)
        if kept:
            log(req.session_id, "keep_features", "ok", round((time.perf_counter() - t_keep) * 1000), saved_to=kept)
        log(req.session_id, "request", "ok", round((time.perf_counter() - t0) * 1000),
            windows=len(result.get("windows", [])))
        return result
    except HTTPException as e:
        log(req.session_id, "request", "error", round((time.perf_counter() - t0) * 1000), e.detail)
        raise
    except VideoTooLong as e:
        # refused, not failed: a fixed code (same as audio's), so api-service can tell the user the limit
        log(req.session_id, "request", "error", round((time.perf_counter() - t0) * 1000), f"VideoTooLong: {e}")
        raise HTTPException(status_code=422, detail={"error": "video_too_long", "limit_s": e.limit_s,
                                                     "stage": e.stage})
    except Exception as e:
        log(req.session_id, "request", "error", round((time.perf_counter() - t0) * 1000), f"{type(e).__name__}: {e}")
        raise HTTPException(status_code=500, detail="visual analysis failed; see logs for this session_id")
    finally:
        shutil.rmtree(work, ignore_errors=True)
