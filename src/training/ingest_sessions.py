"""Turn consented app sessions into training data for the gaze classifier.

Reads every session folder under --sessions (gs:// or local), keeps only sessions with
training consent that wasn't withdrawn, a completed calibration task and saved features, runs
quality checks, and writes a pipeline input folder:

  <out>/labels/app_<user>_gaze_labels.json        one per user (pseudonymous id), all their sessions
  <out>/frames/app_<user>_<session>/evaluate.parquet
  <out>/ingest_report.json                         every session: accepted, or why not

Only features (numbers derived from face landmarks) are copied, never video. The session
contract (consent.json, gaze_task.json, calibration_evaluate.parquet) is in
docs/gaze_training_data.md.

  uv run python ingest_sessions.py --sessions gs://ac215-grc-sessions/sessions \\
      --base inputs_team_v1 --out inputs_v2 --approved approved_sessions.json
  gcloud storage cp -r inputs_v2/* gs://ac215-grc-ml/training/gaze/inputs/v2/

Anyone can send a consented calibration with step labels of their choosing, so only reviewed sessions train
automatically: --write-approval lists this run's accepted sessions with hashes of their labels and features;
keep the ones you can vouch for (people you recruited, who told you their session id) and upload it as
gs://ac215-grc-ml/training/gaze/automation/approved_sessions.json. --approved takes the same file here; without
--approved or --write-approval, the command line wants --unreviewed (local experiments, never uploaded).

--base copies an existing input folder (e.g. the team's own recordings) into --out first, so one
pipeline run trains on both. App clips carried over from --base (or already in --out) are checked again
like new sessions: still valid (and approved, with --approved) they are rewritten and reported "kept";
withdrawn, gone, changed after review or no longer approved, their frames and labels leave --out and they
are reported "removed".
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

TARGETS = {"camera", "screen_script", "desk_note", "top_left", "top_right", "bottom_left", "bottom_right"}
SCHEMA_VERSION = 1
TRIM_S = 0.75                  # same trim the table build uses: eyes take a moment to settle
MIN_USABLE_SHARE = 0.7         # share of task frames with a usable face
MIN_CAMERA_S = 5.0             # eye-contact seconds left after trimming
MAX_CAMERA_OFFSET_DEG = 20.0   # the camera step must look roughly like eye contact
FEATURES_FILE = "calibration_evaluate.parquet"


# ---------------------------------------------------------------- reading sessions (gs:// or local)

class Store:
    def __init__(self, root: str):
        self.root = root.rstrip("/")
        self.gcs = root.startswith("gs://")
        if self.gcs:
            from google.cloud import storage

            bucket, _, self.prefix = self.root[len("gs://"):].partition("/")
            self.bucket = storage.Client().bucket(bucket)

    def sessions(self) -> list[str]:
        if not self.gcs:
            return sorted(p.name for p in Path(self.root).iterdir() if (p / "consent.json").exists())
        found = set()
        for blob in self.bucket.list_blobs(prefix=f"{self.prefix}/"):
            if blob.name.endswith("/consent.json"):
                found.add(blob.name[len(self.prefix) + 1:].split("/")[0])
        return sorted(found)

    def read_json(self, session: str, name: str) -> dict | None:
        if self.gcs:
            blob = self.bucket.blob(f"{self.prefix}/{session}/{name}")
            return json.loads(blob.download_as_text()) if blob.exists() else None
        p = Path(self.root) / session / name
        return json.loads(p.read_text()) if p.exists() else None

    def fetch(self, session: str, name: str, dest: Path) -> bool:
        if self.gcs:
            blob = self.bucket.blob(f"{self.prefix}/{session}/{name}")
            if not blob.exists():
                return False
            blob.download_to_filename(str(dest))
            return True
        p = Path(self.root) / session / name
        if not p.exists():
            return False
        shutil.copy2(p, dest)
        return True


# ---------------------------------------------------------------- checks

def check_consent(consent: dict | None) -> str | None:
    if consent is None:
        return "no consent.json"
    if consent.get("schema_version") != SCHEMA_VERSION:
        return f"consent.json schema_version {consent.get('schema_version')} (expected {SCHEMA_VERSION})"
    if consent.get("training_consent") is not True:
        return "no training consent"
    if consent.get("withdrawn_at"):
        return "consent withdrawn"
    if not consent.get("user_hash"):
        return "consent.json has no user_hash"
    return None


def check_task(task: dict | None) -> str | None:
    if task is None:
        return "no gaze_task.json (calibration task not done)"
    if task.get("schema_version") != SCHEMA_VERSION:
        return f"gaze_task.json schema_version {task.get('schema_version')} (expected {SCHEMA_VERSION})"
    if not task.get("completed"):
        return "calibration task not completed"
    steps = task.get("steps") or []
    if not steps:
        return "calibration task has no steps"
    for s in steps:
        if s.get("target") not in TARGETS:
            return f"unknown target {s.get('target')!r}"
        if not (isinstance(s.get("start_s"), (int, float)) and isinstance(s.get("end_s"), (int, float))
                and s["end_s"] > s["start_s"] >= 0):
            return f"bad times in step {s}"
    if not any(s["target"] == "camera" for s in steps):
        return "no camera step"
    return None


def check_quality(frames: pd.DataFrame, steps: list[dict]) -> tuple[str | None, dict]:
    """Same lessons as the team's own data: enough face, enough eye contact, sensible directions."""
    t = frames["t_ms"].to_numpy() / 1000.0
    inside = np.zeros(len(frames), bool)
    by_target: dict[str, list] = {}
    for s in steps:
        m = (t >= s["start_s"] + TRIM_S) & (t < s["end_s"] - TRIM_S)
        inside |= m
        by_target.setdefault(s["target"], []).append(m)
    usable = frames["usable"].astype(bool).to_numpy() if "usable" in frames.columns else np.ones(len(frames), bool)
    stats = {"task_frames": int(inside.sum()),
             "usable_share": round(float(usable[inside].mean()), 3) if inside.any() else 0.0}
    if stats["usable_share"] < MIN_USABLE_SHARE:
        return f"face usable in only {stats['usable_share']:.0%} of task frames", stats

    def median(target: str, col: str) -> float | None:
        if target not in by_target or col not in frames.columns:
            return None
        m = np.logical_or.reduce(by_target[target]) & usable
        v = frames.loc[m, col].dropna()
        return float(v.median()) if len(v) else None

    cam = np.logical_or.reduce(by_target["camera"]) & usable
    dt = float(np.median(np.diff(t))) if len(t) > 1 else 0.1
    stats["camera_s"] = round(float(cam.sum() * dt), 1)
    if stats["camera_s"] < MIN_CAMERA_S:
        return f"only {stats['camera_s']} s of usable eye contact (need {MIN_CAMERA_S})", stats
    cy, cp = median("camera", "gaze_yaw_err"), median("camera", "gaze_pitch_err")
    stats["camera_gaze"] = [None if v is None else round(v, 1) for v in (cy, cp)]
    if cy is not None and cp is not None and max(abs(cy), abs(cp)) > MAX_CAMERA_OFFSET_DEG:
        return f"camera step measured at ({cy:.0f}, {cp:.0f}) degrees: not looking at the camera?", stats
    # the person's left shows as positive yaw in an unmirrored video (scripts/evaluate.py)
    left = [v for v in (median("top_left", "gaze_yaw_err"), median("bottom_left", "gaze_yaw_err")) if v is not None]
    right = [v for v in (median("top_right", "gaze_yaw_err"), median("bottom_right", "gaze_yaw_err")) if v is not None]
    if left and right and np.mean(left) <= np.mean(right):
        return "left and right targets point the wrong way (mirrored video?)", stats
    return None, stats


# ---------------------------------------------------------------- withdrawal

APP_USER_LEN = len("app_") + 12    # clip = app_<first 12 characters of user_hash>_<session id>


def prune_withdrawn(store: Store, out: Path) -> list[dict]:
    """Drop app clips already in --out (copied from --base) whose session no longer has valid consent.

    Withdrawal keeps consent.json (with withdrawn_at set), so each carried-over clip is checked
    against it again. A missing consent.json, or a clip name that can't be parsed, also removes
    the clip: without consent nothing is kept.
    """
    clips = {p.name for p in (out / "frames").glob("app_*") if p.is_dir()}
    for path in sorted((out / "labels").glob("app_*_gaze_labels.json")):
        clips |= {Path(c["file"]).stem for c in json.loads(path.read_text()).get("clips", [])}

    removed: dict[str, dict] = {}
    for clip in sorted(clips):
        user, sep, session = clip[:APP_USER_LEN], clip[APP_USER_LEN:APP_USER_LEN + 1], clip[APP_USER_LEN + 1:]
        if sep != "_" or not session:
            reason = "clip name is not app_<12-character user id>_<session id>"
        else:
            consent = store.read_json(session, "consent.json")
            reason = check_consent(consent)
            if reason is None and "app_" + consent["user_hash"][:12] != user:
                reason = "consent.json belongs to a different user"
        if reason is not None:
            removed[clip] = {"session_id": session or clip, "person": user, "clip": clip,
                             "status": "removed", "reason": f"already in the inputs, but {reason}"}
    drop_clips(out, set(removed))
    return list(removed.values())


def drop_clips(out: Path, clips: set[str]):
    """Remove app clips from --out: their frames and their entries in the users' label files."""
    for clip in clips:
        shutil.rmtree(out / "frames" / clip, ignore_errors=True)
    for path in sorted((out / "labels").glob("app_*_gaze_labels.json")):
        doc = json.loads(path.read_text())
        kept = [c for c in doc.get("clips", []) if Path(c["file"]).stem not in clips]
        if len(kept) == len(doc.get("clips", [])):
            continue
        if kept:
            path.write_text(json.dumps({**doc, "clips": kept}, indent=1) + "\n")
        else:
            path.unlink()


def scrub_report(path: Path, person: str) -> int:
    """Drop one person's rows (app_<12>) from an ingest_report.json: a withdrawal removes their measurements from
    the reports already uploaded too (an accepted row holds stats taken from their features). Returns the count."""
    doc = json.loads(Path(path).read_text())
    rows = doc.get("sessions", [])
    kept = [r for r in rows if r.get("person") != person and not str(r.get("clip", "")).startswith(person + "_")]
    doc["sessions"] = kept
    Path(path).write_text(json.dumps(doc, indent=2) + "\n")
    return len(rows) - len(kept)


# ---------------------------------------------------------------- main

def review_hashes(task: dict, features: Path) -> dict:
    """What a reviewer approves: this session's step labels and features, so a session relabelled or re-recorded
    after review is not the one approved."""
    return {"task_sha256": hashlib.sha256(json.dumps(task, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
            "features_sha256": hashlib.sha256(features.read_bytes()).hexdigest()}


def ingest(sessions_root: str, out: Path, base: Path | None = None, approved: dict | None = None) -> dict:
    """Build the inputs in a sibling folder and put it in place of --out only once everything worked: a run
    that stops partway (a consent.json it can't read while pruning) never leaves withdrawn users' features
    in --out for the next upload step to pick up.

    approved ({session_id: review_hashes}) accepts only those sessions, as reviewed: anyone can send a consented
    calibration with labels of their choosing, so automatic runs (prepare_inputs.py) take only reviewed ones."""
    out = out.resolve()
    stage = out.with_name(out.name + ".partial")
    shutil.rmtree(stage, ignore_errors=True)
    if out.exists():
        shutil.copytree(out, stage)                      # a re-run adds to what is there
    try:
        summary = _build(sessions_root, stage, base, approved)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    shutil.rmtree(out, ignore_errors=True)
    stage.rename(out)
    return summary


def merge_base(base: Path, out: Path):
    """Add --base's inputs to what --out already holds, never over it: on a re-run --out has the newer label files
    (a user's later sessions), and copied over them those sessions would drop out of training while their
    frames stayed (skipped as already there)."""
    if not ((base / "frames").is_dir() or (base / "labels").is_dir()):
        # A download one folder down (inputs_team_v1/v1/...) would otherwise merge nothing, and the new inputs
        # would silently leave out the team's recordings.
        raise SystemExit(f"--base {base} has no frames/ or labels/ folder: point it at the input version itself")
    if (base / "frames").exists():
        for clip in (base / "frames").iterdir():
            if clip.is_dir() and not (out / "frames" / clip.name).exists():
                shutil.copytree(clip, out / "frames" / clip.name)
    if not (base / "labels").exists():
        return
    for path in (base / "labels").glob("*.json"):
        target = out / "labels" / path.name
        if not target.exists():
            shutil.copy2(path, target)
            continue
        doc, older = json.loads(target.read_text()), json.loads(path.read_text())
        known = {c["file"] for c in doc.get("clips", [])}
        missing = [c for c in older.get("clips", []) if c["file"] not in known]
        if missing:
            doc["clips"] = doc.get("clips", []) + missing
            target.write_text(json.dumps(doc, indent=1) + "\n")


def _build(sessions_root: str, out: Path, base: Path | None, approved: dict | None = None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    (out / "labels").mkdir(exist_ok=True)
    (out / "frames").mkdir(exist_ok=True)
    if base:
        merge_base(base, out)
    store = Store(sessions_root)
    removed = prune_withdrawn(store, out)
    existing = {p.name for p in (out / "frames").iterdir()}

    # App clips already in --out (a re-run, or --base) are checked again like new ones: still valid (and, with
    # `approved`, approved as they are now) they're rewritten and reported "kept", so --write-approval lists them;
    # otherwise they leave. Only the team's clips are taken as they are.
    per_user: dict[str, list[dict]] = {}
    report, gone = [], set()
    # Which clip a session already has, from the clip names alone: a consent read that fails now (a withdrawal
    # since pruning) must still remove it.
    carried_clips = {c[APP_USER_LEN + 1:]: c for c in existing
                     if c.startswith("app_") and c[APP_USER_LEN:APP_USER_LEN + 1] == "_"}
    with tempfile.TemporaryDirectory() as tmp:
        for session in store.sessions():
            row = {"session_id": session}
            old = carried_clips.get(session)
            consent = store.read_json(session, "consent.json")
            reason = check_consent(consent)
            if reason is None:
                user = "app_" + consent["user_hash"][:12]
                clip = f"{user}_{session}"
                row.update(person=user, clip=clip)
            if reason is None:
                task = store.read_json(session, "gaze_task.json")
                reason = check_task(task)
            if reason is None:
                local = Path(tmp) / f"{session}.parquet"
                if not store.fetch(session, FEATURES_FILE, local):
                    reason = f"no {FEATURES_FILE} (was visual called with keep_features?)"
            if reason is None:
                frames = pd.read_parquet(local)
                reason, stats = check_quality(frames, task["steps"])
                row.update(stats)
            if reason is None:
                row["review"] = review_hashes(task, local)
                seen = approved.get(session) if approved is not None else None
                if approved is not None and {k: (seen or {}).get(k) for k in row["review"]} != row["review"]:
                    reason = "awaiting review: not in the approved list as it is now (docs/gaze_training_data.md)"
            if reason is None:
                (out / "frames" / clip).mkdir(parents=True, exist_ok=True)
                shutil.copy2(local, out / "frames" / clip / "evaluate.parquet")
                per_user.setdefault(user, []).append({
                    "file": f"{clip}.webm", "session_id": session,
                    "segments": [{"start": float(s["start_s"]), "end": float(s["end_s"]), "target": s["target"],
                                  "on_camera": s["target"] == "camera"} for s in task["steps"]]})
                row["status"] = "kept" if old else "accepted"
            elif old:
                gone.add(old)
                row.update(status="removed", reason=f"already in the inputs, but {reason}", clip=old)
            else:
                row.update(status="skipped", reason=reason)
            report.append(row)
    drop_clips(out, gone)

    for user, clips in per_user.items():
        path = out / "labels" / f"{user}_gaze_labels.json"
        doc = json.loads(path.read_text()) if path.exists() else {
            "person": user, "source": "app calibration task (consented sessions, ingest_sessions.py)",
            "label_rule": "on_camera is true only for the camera step", "clips": []}
        fresh = {c["file"]: c for c in clips}           # a clip checked again replaces its older entry
        doc["clips"] = [fresh.pop(c["file"], c) for c in doc["clips"]] + list(fresh.values())
        path.write_text(json.dumps(doc, indent=1) + "\n")
    # Consent read once more at the end: a user who withdrew while this ran leaves now, not in the next run.
    rows = {r.get("clip"): r for r in report if r.get("clip")}
    for late in prune_withdrawn(store, out):
        if late["clip"] in rows:
            rows[late["clip"]].update(status="removed", reason=late["reason"])
        else:
            removed.append(late)

    accepted = [r for r in report if r["status"] == "accepted"]
    summary = {"ingested_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "sessions_root": sessions_root, "base": str(base) if base else None,
               "sessions_seen": len(report), "accepted": len(accepted),
               "kept": sum(1 for r in report if r["status"] == "kept"),
               "awaiting_review": sum(1 for r in report if "awaiting review" in str(r.get("reason", ""))),
               "new_people": len({r["person"] for r in accepted}),
               "new_camera_minutes": round(sum(r.get("camera_s", 0) for r in accepted) / 60, 2),
               "base_clips": sum(1 for p in (base / "frames").iterdir() if p.is_dir())
               if base and (base / "frames").is_dir() else 0,
               "removed_from_base": len(removed) + len(gone),
               "sessions": removed + report}
    (out / "ingest_report.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sessions", required=True, help="gs://.../sessions or a local folder of session folders")
    ap.add_argument("--out", type=Path, required=True, help="new local input folder to write")
    ap.add_argument("--base", type=Path, help="existing input folder to include (e.g. the team's recordings)")
    ap.add_argument("--approved", type=Path, help="approved_sessions.json: accept only these sessions, as reviewed")
    ap.add_argument("--write-approval", type=Path,
                    help="write approved_sessions.json for every session accepted here: delete the ones you can't vouch for")
    ap.add_argument("--unreviewed", action="store_true",
                    help="accept every consented session that passes the checks: local experiments only, never upload")
    args = ap.parse_args(argv)
    if not (args.approved or args.write_approval or args.unreviewed):
        raise SystemExit("Pass --approved approved_sessions.json (training), --write-approval FILE (a review) or "
                         "--unreviewed (local only): anyone can send a calibration with labels of their choosing")
    approved = json.loads(args.approved.read_text())["sessions"] if args.approved else None
    s = ingest(args.sessions, args.out, args.base, approved)
    if args.write_approval:
        args.write_approval.write_text(json.dumps({"sessions": {
            r["session_id"]: r["review"] for r in s["sessions"] if r.get("status") in ("accepted", "kept")}}, indent=1) + "\n")
    for r in s["sessions"]:
        print(f"  {r['status']:8s} {r['session_id']}" + (f"   ({r['reason']})" if r.get("reason") else
                                                        f"   {r.get('camera_s')} s eye contact"))
    print(f"\n{s['accepted']}/{s['sessions_seen']} sessions accepted, {s['new_people']} people, "
          f"{s['new_camera_minutes']} min of eye contact added, "
          f"{s['removed_from_base']} clips without valid consent removed -> {args.out}")


if __name__ == "__main__":
    main()
