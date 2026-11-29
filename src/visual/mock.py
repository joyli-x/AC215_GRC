"""MOCK=1 support for the visual service (CI: no MediaPipe work, no video decoding)."""
import copy
import json
import os
from pathlib import Path

_HERE = Path(__file__).resolve()


def enabled() -> bool:
    return os.environ.get("MOCK") == "1"


def _example_path() -> Path:
    """MOCK_TEMPLATES if set (Docker mounts ./templates at /templates), else the repo-root templates/."""
    candidates = []
    if os.environ.get("MOCK_TEMPLATES"):
        candidates.append(Path(os.environ["MOCK_TEMPLATES"]))
    candidates += [p / "templates" for p in _HERE.parents[:3]]
    for d in candidates:
        if (d / "02_visual_features.json").is_file():
            return d / "02_visual_features.json"
    raise FileNotFoundError("02_visual_features.json not found in: " + ", ".join(str(d) for d in candidates))


def response(session_id: str) -> dict:
    """The example 02_visual_features.json with this request's session_id."""
    data = copy.deepcopy(json.loads(_example_path().read_text()))
    data["session_id"] = session_id
    return data
