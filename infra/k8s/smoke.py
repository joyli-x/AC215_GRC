"""Exercise the public application API, including a freshly graded retry and persisted comparison.

--state preserves only this test's own browser identity (the grc_learner cookie the API gave it) and
session IDs, allowing checks across rollouts/scaling without touching a real user's history. The cookie
is a credential for that test identity: the file is private (0600), and deploy.sh/promote.sh keep it out
of the uploaded evidence. A real speaking clip is required initially.
"""
import argparse
import json
import os
from pathlib import Path
import urllib.error
import urllib.request
import uuid


COOKIE = "grc_learner"   # api-service identity.py: the only thing that identifies a browser


def identify(base):
    """A new browser identity for this test only, as the page gets one: GET /api/me with X-GRC-Page: 1."""
    req = urllib.request.Request(base.rstrip("/") + "/api/me", headers={"X-GRC-Page": "1"})
    with urllib.request.urlopen(req, timeout=120) as response:
        for header in response.headers.get_all("Set-Cookie") or []:
            name, _, rest = header.partition("=")
            if name.strip() == COOKIE and rest.split(";", 1)[0]:
                return rest.split(";", 1)[0]
    raise RuntimeError("GET /api/me set no identity cookie")


def request(base, path, learner, *, method="GET", data=None, content_type="application/json"):
    req = urllib.request.Request(base.rstrip("/") + "/api" + path, data=data, method=method,
        headers={"Cookie": f"{COOKIE}={learner}", "Content-Type": content_type})
    with urllib.request.urlopen(req, timeout=900) as response:
        return json.load(response)


def save_state(state, saved):
    """Private to this user: it holds the test identity's cookie."""
    fd = os.open(state, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as out:
        json.dump(saved, out)


def upload(base, video, learner, parent=""):
    boundary = "grc" + uuid.uuid4().hex
    fields = {"question_text": "Tell me about a project you worked on and your individual contribution."}
    if parent:
        fields["parent_session_id"] = parent
    chunks = []
    for key, value in fields.items():
        chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    chunks += [f'--{boundary}\r\nContent-Disposition: form-data; name="video"; filename="smoke{video.suffix}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode(),
               video.read_bytes(), f"\r\n--{boundary}--\r\n".encode()]
    result = request(base, "/analyze", learner, method="POST", data=b"".join(chunks), content_type=f"multipart/form-data; boundary={boundary}")
    if result.get("mock") or result.get("grading", {}).get("status") != "done" or not result.get("history", {}).get("saved"):
        raise RuntimeError("Live smoke requires real grading and saved history; health/mock results are insufficient")
    if any((result.get(service) or {}).get("mock") for service in ("audio", "visual", "evaluation")):
        raise RuntimeError("Live smoke cannot use mocked downstream inference")
    if any(item.get("service") in {"audio", "visual", "rag"} for item in result.get("unavailable", [])):
        raise RuntimeError("A downstream service failed during live analysis")
    gaze = (result.get("visual") or {}).get("gaze_model", {})
    if gaze.get("mode") == "rule" and gaze.get("error"):
        raise RuntimeError("The deployed model fell back to the rule during inference")
    return result


def run(base, state, video=None, expected_model=""):
    saved = json.loads(state.read_text()) if state.exists() and not expected_model else {}
    if "learner" not in saved:            # first run (a state from before the identity cookie has none either)
        if video is None:
            raise ValueError("--video is required for the initial live smoke")
        learner = identify(base)
        request(base, "/companies", learner)
        first = upload(base, video, learner)
        followups = request(base, f"/sessions/{first['session_id']}/followups", learner, method="POST", data=b"{}")
        if not isinstance(followups.get("followups"), list):
            raise RuntimeError("Missing real follow-ups contract")
        again = upload(base, video, learner, first["session_id"])
        saved = {"learner": learner, "first": first["session_id"], "retry": again["session_id"]}
        save_state(state, saved)
        if expected_model and (again.get("visual") or {}).get("gaze_model", {}).get("version") != expected_model:
            raise RuntimeError("The analyzed answer did not use the expected model release")
    detail = request(base, "/sessions/" + saved["retry"], saved["learner"])
    if [row["session_id"] for row in detail["attempts"]] != [saved["first"], saved["retry"]]:
        raise RuntimeError("Retry chain was lost across requests/pods")
    if request(base, "/progress", saved["learner"])["session_count"] != 2:
        raise RuntimeError("History did not persist")
    pods = {request(base, "/ready", saved["learner"])["pod"] for _ in range(12)}
    return {"passed": True, "pods_seen": sorted(pods), "retry_comparison": "persisted", "inference": "live"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--video", type=Path)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--expected-model", default="")
    args = parser.parse_args()
    print(json.dumps(run(args.base_url, args.state, args.video, args.expected_model), indent=2))
