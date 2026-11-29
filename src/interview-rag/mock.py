"""MOCK=1 support for interview-rag (CI: no Gemini, no GCP key, no ChromaDB lookups).

Answers the endpoints api-service calls, before the real handlers run.
"""
import json
import os
from pathlib import Path

from flask import jsonify, request

_HERE = Path(__file__).resolve()

_QUESTIONS = [
    {"question_id": "mock-1", "question_text": "Tell me about a time you led a team through a hard deadline."},
    {"question_id": "mock-2", "question_text": "Describe a conflict with a teammate and how you resolved it."},
]


def enabled() -> bool:
    return os.environ.get("MOCK") == "1"


def _evaluation_path() -> Path:
    """MOCK_TEMPLATES if set (Docker mounts ./templates at /templates), else the repo-root templates/."""
    candidates = []
    if os.environ.get("MOCK_TEMPLATES"):
        candidates.append(Path(os.environ["MOCK_TEMPLATES"]))
    candidates += [p / "templates" for p in _HERE.parents[:3]]
    for d in candidates:
        if (d / "03_evaluation.json").is_file():
            return d / "03_evaluation.json"
    raise FileNotFoundError("03_evaluation.json not found in: " + ", ".join(str(d) for d in candidates))


def install(app) -> None:
    @app.before_request
    def _mock():
        if not enabled():
            return None
        path = request.path
        if path == "/health":
            return jsonify({"status": "ok", "mock": True})
        if path == "/v1/companies":
            return jsonify({"companies": []})
        if path == "/v1/questions/select" and request.method == "POST":
            return jsonify({"questions": _QUESTIONS, "mock": True})
        if path == "/v1/answers/evaluate" and request.method == "POST":
            return jsonify(json.loads(_evaluation_path().read_text()))
        return None
