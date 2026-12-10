"""Build a content-addressed input snapshot from curated inputs and currently consented, reviewed calibrations.

App sessions count only once a reviewer has approved them (APPROVED_KEY in the ML bucket, written by hand
after reading a local ingest's report): a consented calibration's labels are whatever its sender chose.
Only labels and extracted features are copied, never raw user videos. An input manifest is written
last; consumers must not train on a half-uploaded snapshot. Scheduled runs skip an already
evaluated snapshot/commit. Passing --force allows an explicit re-evaluation with the same data.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile

from google.api_core.exceptions import NotFound, PreconditionFailed
from google.cloud import storage

import ingest_sessions

APPROVED_KEY = "training/gaze/automation/approved_sessions.json"   # {"sessions": {session_id: review hashes}}


def split_uri(uri):
    if not uri.startswith("gs://"):
        raise ValueError("An explicit gs:// input URI is required")
    bucket, sep, prefix = uri[5:].partition("/")
    if not bucket or not sep or not prefix.strip("/"):
        raise ValueError("An input folder is required, not an entire bucket")
    return bucket, prefix.strip("/")


def snapshot_digest(folder):
    files = sorted([*Path(folder).glob("labels/*_gaze_labels.json"), *Path(folder).glob("frames/*/evaluate.parquet")])
    if not files:
        raise ValueError("No labelled features to train on")
    digest = hashlib.sha256()
    for file in files:
        digest.update(file.relative_to(folder).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(file.read_bytes()).digest())
    return digest.hexdigest(), files


def download_base(client, uri, folder):
    bucket, prefix = split_uri(uri)
    for blob in client.list_blobs(bucket, prefix=prefix + "/"):
        relative = Path(blob.name[len(prefix) + 1:])
        if not relative.parts:
            continue
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Unsafe input object path")
        if (relative.parts[0] == "labels" and relative.name.endswith("_gaze_labels.json")) or (
                relative.parts[0] == "frames" and relative.name == "evaluate.parquet"):
            target = folder / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            blob.download_to_filename(str(target))


def prepare(client, base_uri, sessions_uri, bucket_name, commit, *, force=False, source_version=None):
    bucket = client.bucket(bucket_name)
    with tempfile.TemporaryDirectory(prefix="grc-inputs-") as tmp:
        root = Path(tmp)
        base, merged = root / "base", root / "merged"
        base.mkdir()
        download_base(client, base_uri, base)
        # The base is the fixed, approved team dataset, never a previous auto-ingest snapshot. A URI one folder
        # off (or a typo) downloads nothing: training on app sessions alone would silently drop the team's data.
        if not any(base.glob("labels/*_gaze_labels.json")):
            raise ValueError(f"No curated labels under {base_uri}: point --base-uri at the input version itself")
        if any(p.name.startswith("app_") for p in (base / "labels").glob("*.json")):
            raise ValueError("Base must be the curated team data; app consent must be rechecked each run")
        try:
            approved = json.loads(bucket.blob(APPROVED_KEY).download_as_text())["sessions"]
        except NotFound:
            approved = {}                    # nobody reviewed anything yet: the curated team data alone
        report = ingest_sessions.ingest(sessions_uri, merged, base=base, approved=approved)
        digest, files = snapshot_digest(merged)
        last = bucket.blob("training/gaze/automation/last_evaluated.json")
        try:
            previous = json.loads(last.download_as_text())
        except NotFound:
            previous = {}
        source_version = source_version or commit
        changed = force or previous.get("input_sha256") != digest or previous.get("source_version") != source_version
        version = "auto-" + digest
        prefix = f"training/gaze/inputs/{version}"
        if changed:
            for file in files:
                blob = bucket.blob(prefix + "/" + file.relative_to(merged).as_posix())
                try:
                    blob.upload_from_filename(str(file), if_generation_match=0)
                except PreconditionFailed:
                    # A content-addressed object is reusable only if its content actually matches.
                    if hashlib.sha256(blob.download_as_bytes()).digest() != hashlib.sha256(file.read_bytes()).digest():
                        raise ValueError("Input snapshot collision or modified object")
            manifest = {"sha256": digest, "files": len(files), "base_uri": base_uri,
                        "accepted_sessions": report["accepted"]}
            marker = bucket.blob(prefix + "/COMPLETE.json")
            try:
                marker.upload_from_string(json.dumps(manifest), if_generation_match=0)
            except PreconditionFailed:
                if json.loads(marker.download_as_text()).get("sha256") != digest:
                    raise ValueError("Snapshot completeness marker mismatch")
        return {"changed": changed, "inputs_version": version, "input_sha256": digest, "git_commit": commit,
                "accepted_sessions": report["accepted"], "awaiting_review": report["awaiting_review"],
                "source_version": source_version}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-uri", required=True)
    parser.add_argument("--sessions-uri", required=True)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--source-version", help="Last commit affecting ML code/data; unrelated UI commits do not retrain")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = prepare(storage.Client(), args.base_uri, args.sessions_uri, args.bucket, args.commit,
                     force=args.force, source_version=args.source_version)
    args.out.write_text(json.dumps(result, indent=2))
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            output.write(f"changed={str(result['changed']).lower()}\ninputs_version={result['inputs_version']}\n")
    print(json.dumps(result))
