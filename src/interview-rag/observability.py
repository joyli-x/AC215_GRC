"""JSON stage logs: no prompts, resumes, answers, tokens or credentials."""
import json
import time
from contextlib import contextmanager

from flask import g, has_request_context


def emit(stage, started, status="ok", **fields):
    line = {"severity": "INFO" if status == "ok" else "ERROR", "service": "interview-rag",
            "stage": stage, "duration_ms": round((time.monotonic() - started) * 1000),
            "status": status, **fields}
    if has_request_context():
        line.update(request_id=g.request_id, session_id=getattr(g, "session_id", None))
        if getattr(g, "trace", None):
            line["logging.googleapis.com/trace"] = g.trace
    print(json.dumps(line), flush=True)


@contextmanager
def stage(name, **fields):
    started = time.monotonic()
    try:
        yield
    except Exception as exc:
        emit(name, started, "error", error=type(exc).__name__, **fields)
        raise
    else:
        emit(name, started, **fields)
