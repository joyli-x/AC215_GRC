"""Per-run model release manifests. A rejected run can never reuse an old candidate pointer."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re


ARTIFACTS = ("model.joblib", "run_info.json", "metrics.json")


def cloud_uri(path):
    text = str(path)
    return "gs://" + text[5:] if text.startswith("/gcs/") else text


def make_release(decision, registered, run_root, git_commit=""):
    release = {"schema_version": 1, "run_id": Path(run_root).name, "git_commit": git_commit,
               "status": "rejected", "reason": "No candidate passed every promotion check"}
    if not registered or not decision.get("promoted"):
        return release
    candidate = next(c for c in decision["candidates"] if c["run"] == decision["promoted"])
    if not candidate["passed"]:
        raise ValueError("Cannot release a rejected candidate")
    folder = Path(registered)
    info = json.loads((folder / "run_info.json").read_text())
    chosen = candidate.get("chosen") or {}
    threshold, min_s = chosen.get("threshold"), chosen.get("min_s")
    if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
               for x in (threshold, min_s)) or not 0 <= threshold <= 1 or min_s <= 0:
        raise ValueError("Candidate is missing a valid operating point")
    if not info.get("config", {}).get("features") or not info.get("versions", {}).get("scikit-learn"):
        raise ValueError("Candidate is missing its feature schema or library version")
    if git_commit and info.get("git_commit") != git_commit:
        raise ValueError("Candidate was trained from a different commit")
    return {**release, "status": "approved", "reason": "All promotion checks passed",
            "model_dir": cloud_uri(folder), "threshold": threshold, "min_s": min_s,
            "sha256": {name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in ARTIFACTS},
            "data_sha256": info.get("data_sha256"), "checks": candidate["checks"]}


def verify(release, run_id, git_commit):
    if release.get("run_id") != run_id or release.get("git_commit") != git_commit:
        raise ValueError("Release provenance does not match this pipeline invocation")
    if release.get("status") == "rejected":
        return False
    if release.get("status") != "approved" or not release.get("model_dir", "").startswith("gs://"):
        raise ValueError("Invalid approved release")
    if not release.get("checks") or not all(c.get("passed") is True for c in release["checks"]):
        raise ValueError("Release does not contain passing promotion checks")
    if not all(re.fullmatch(r"[a-f0-9]{64}", release.get("sha256", {}).get(name, "")) for name in ARTIFACTS):
        raise ValueError("Release is missing artifact checksums")
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--git-commit", required=True)
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args()
    approved = verify(json.loads(args.manifest.read_text()), args.run_id, args.git_commit)
    print(f"approved={str(approved).lower()}")
    if args.github_output:
        with args.github_output.open("a") as output:
            output.write(f"approved={str(approved).lower()}\n")
