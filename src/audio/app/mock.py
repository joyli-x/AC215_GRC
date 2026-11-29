"""MOCK=1 support for the audio service (used by CI; no models, no keys)."""
import copy
import json
import os
from pathlib import Path

_HERE = Path(__file__).resolve()


def enabled() -> bool:
    return os.environ.get("MOCK") == "1"


def _example_path() -> Path:
    """MOCK_TEMPLATES if set, else the service's own templates/ (Docker mount), else the repo-root templates/."""
    candidates = []
    if os.environ.get("MOCK_TEMPLATES"):
        candidates.append(Path(os.environ["MOCK_TEMPLATES"]))
    # a slice never runs past "/": in the container this file is /app/app/mock.py (only 3 parents)
    candidates += [p / "templates" for p in _HERE.parents[1:4]]
    for d in candidates:
        if (d / "01_audio_features.json").is_file():
            return d / "01_audio_features.json"
    raise FileNotFoundError("01_audio_features.json not found in: " + ", ".join(str(d) for d in candidates))


def response(session_id: str) -> dict:
    """The example 01_audio_features.json with this request's session_id."""
    data = copy.deepcopy(json.loads(_example_path().read_text()))
    data["session_id"] = session_id
    return data
