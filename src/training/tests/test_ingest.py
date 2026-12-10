"""ingest_sessions.py: only consented, complete, good-quality sessions become training data, in a
layout the pipeline's build-table step reads directly."""
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import gaze_tasks  # noqa: E402
import ingest_sessions as ing  # noqa: E402

STEPS = [("camera", 1.0, 11.0), ("screen_script", 12.0, 27.0), ("top_left", 28.0, 33.0),
         ("top_right", 34.0, 39.0), ("camera", 40.0, 50.0)]
WHERE = {"camera": (0, 0), "screen_script": (3, -2), "top_left": (20, 8), "top_right": (-20, 8)}


def features(mirrored=False, usable=True, seconds=52, fps=10):
    t = np.arange(0, seconds, 1 / fps)
    yaw, pitch = np.full(len(t), 40.0), np.zeros(len(t))
    for target, a, b in STEPS:
        m = (t >= a) & (t < b)
        yaw[m], pitch[m] = WHERE[target]
    if mirrored:
        yaw = -yaw
    rng = np.random.default_rng(0)
    df = pd.DataFrame({"t_ms": (t * 1000).astype(int), "usable": usable,
                       "gaze_yaw_err": yaw + rng.normal(0, 1, len(t)), "gaze_pitch_err": pitch + rng.normal(0, 1, len(t)),
                       "yaw": yaw * .6, "pitch": pitch * .5, "eye_yaw": yaw * .4, "eye_pitch": pitch * .5,
                       "eye_open": 0.3, "face_cx": .5, "face_cy": .45})
    df["on_camera"] = ((df.gaze_yaw_err.abs() <= 12) & (df.gaze_pitch_err.abs() <= 15)).astype(float)
    return df


def session(root, sid, user="u1", consent=True, withdrawn=None, task=True, completed=True, feats=True, **fkw):
    d = root / sid
    d.mkdir(parents=True)
    (d / "consent.json").write_text(json.dumps({
        "schema_version": 1, "session_id": sid, "user_hash": (user * 20)[:64], "training_consent": consent,
        "consent_version": "2026-11-v1", "consented_at": "2026-11-13T10:00:00Z", "withdrawn_at": withdrawn}))
    if task:
        (d / "gaze_task.json").write_text(json.dumps({
            "schema_version": 1, "session_id": sid, "completed": completed,
            "steps": [{"target": t, "start_s": a, "end_s": b} for t, a, b in STEPS]}))
    if feats:
        features(**fkw).to_parquet(d / "calibration_evaluate.parquet")


@pytest.fixture
def sessions(tmp_path):
    root = tmp_path / "sessions"
    session(root, "good1", user="u1")
    session(root, "good2", user="u1")
    session(root, "good3", user="u2")
    session(root, "noconsent", consent=False)
    session(root, "withdrawn", withdrawn="2026-11-13T12:00:00Z")
    session(root, "notask", task=False)
    session(root, "unfinished", completed=False)
    session(root, "nofeatures", feats=False)
    session(root, "mirrored", user="u3", mirrored=True)
    session(root, "noface", user="u4", usable=False)
    return root


def test_only_good_consented_sessions_are_accepted(sessions, tmp_path):
    s = ing.ingest(str(sessions), tmp_path / "out")
    status = {r["session_id"]: r.get("reason", "accepted") for r in s["sessions"]}
    assert {k for k, v in status.items() if v == "accepted"} == {"good1", "good2", "good3"}
    assert status["noconsent"] == "no training consent" and status["withdrawn"] == "consent withdrawn"
    assert "not done" in status["notask"] and "not completed" in status["unfinished"]
    assert "keep_features" in status["nofeatures"]
    assert "wrong way" in status["mirrored"] and "usable" in status["noface"]
    assert s["new_people"] == 2 and s["new_camera_minutes"] > 0


def test_one_labels_file_per_user_with_all_their_sessions(sessions, tmp_path):
    out = tmp_path / "out"
    ing.ingest(str(sessions), out)
    files = sorted(p.name for p in (out / "labels").glob("*.json"))
    assert len(files) == 2
    u1 = json.loads((out / "labels" / files[0]).read_text())
    assert len(u1["clips"]) == 2 and all(Path(c["file"]).stem in {p.name for p in (out / "frames").iterdir()}
                                          for c in u1["clips"])
    assert not list(out.rglob("*.webm")) and not list(out.rglob("*.mp4"))          # never video


def test_output_feeds_the_pipeline_table_build_and_base_is_kept(sessions, tmp_path):
    base = tmp_path / "team"
    (base / "labels").mkdir(parents=True)
    (base / "frames" / "elaine_clip_1").mkdir(parents=True)
    features().to_parquet(base / "frames" / "elaine_clip_1" / "evaluate.parquet")
    (base / "labels" / "elaine_gaze_labels.json").write_text(json.dumps({"person": "elaine", "clips": [
        {"file": "elaine_clip_1.mp4", "segments": [{"start": a, "end": b, "target": t, "on_camera": t == "camera"}
                                                    for t, a, b in STEPS]}]}))
    out = tmp_path / "out"
    ing.ingest(str(sessions), out, base)
    table = pd.read_csv(gaze_tasks.build_table(out, tmp_path / "run", calibrate=False, trim=0.75))
    assert set(table["person"]) == {"elaine", "app_" + ("u1" * 20)[:12], "app_" + ("u2" * 20)[:12]}


def test_rerunning_does_not_duplicate(sessions, tmp_path):
    out = tmp_path / "out"
    ing.ingest(str(sessions), out)
    again = ing.ingest(str(sessions), tmp_path / "out2", base=out)
    assert again["accepted"] == 0
    assert all(r.get("reason") in (None, "already in the base inputs") or r["status"] == "skipped"
               for r in again["sessions"])


def withdraw(root, sid):
    p = root / sid / "consent.json"
    p.write_text(json.dumps({**json.loads(p.read_text()), "withdrawn_at": "2026-11-20T09:00:00Z"}))


def test_withdrawal_removes_clips_carried_over_from_the_base(sessions, tmp_path):
    v2 = tmp_path / "v2"
    ing.ingest(str(sessions), v2)
    u1 = "app_" + ("u1" * 20)[:12]
    withdraw(sessions, "good1")                          # u1 withdraws: both of u1's sessions
    withdraw(sessions, "good2")
    shutil.rmtree(sessions / "good3")                    # session folder deleted entirely: fail closed
    v3 = tmp_path / "v3"
    s = ing.ingest(str(sessions), v3, base=v2)

    assert not list((v3 / "frames").glob("app_*")) and not list((v3 / "labels").glob("app_*"))
    removed = {r["session_id"]: r["reason"] for r in s["sessions"] if r["status"] == "removed"}
    assert set(removed) == {"good1", "good2", "good3"} and s["removed_from_base"] == 3
    assert "consent withdrawn" in removed["good1"] and "no consent.json" in removed["good3"]
    assert {r["person"] for r in s["sessions"] if r["status"] == "removed"} >= {u1}
    assert s["accepted"] == 0 and s["sessions_seen"] == 9                   # removed rows aren't "seen" sessions
    assert (v2 / "frames" / f"{u1}_good1").exists()                         # the base itself is left alone


def test_withdrawal_keeps_the_users_other_clips_and_the_team_data(sessions, tmp_path):
    base = tmp_path / "v2"
    (base / "labels").mkdir(parents=True)
    (base / "frames" / "elaine_clip_1").mkdir(parents=True)
    features().to_parquet(base / "frames" / "elaine_clip_1" / "evaluate.parquet")
    (base / "labels" / "elaine_gaze_labels.json").write_text(json.dumps({"person": "elaine", "clips": [
        {"file": "elaine_clip_1.mp4", "segments": []}]}))
    ing.ingest(str(sessions), base, base=None)                             # app users added to the team inputs
    u1 = "app_" + ("u1" * 20)[:12]
    withdraw(sessions, "good1")                                            # only one of u1's sessions
    out = tmp_path / "v3"
    s = ing.ingest(str(sessions), out, base=base)

    assert [r["session_id"] for r in s["sessions"] if r["status"] == "removed"] == ["good1"]
    assert sorted(p.name for p in (out / "frames").iterdir()) == sorted(
        ["elaine_clip_1", f"{u1}_good2", "app_" + ("u2" * 20)[:12] + "_good3"])
    labels = json.loads((out / "labels" / f"{u1}_gaze_labels.json").read_text())
    assert [c["file"] for c in labels["clips"]] == [f"{u1}_good2.webm"]
    assert (out / "labels" / "elaine_gaze_labels.json").exists()
    status = {r["session_id"]: r.get("reason") or r["status"] for r in s["sessions"] if r["status"] != "removed"}
    assert status["good1"] == "consent withdrawn" and status["good2"] == "kept"      # checked again, still valid


def test_unparseable_app_clip_in_the_base_is_removed(sessions, tmp_path):
    base = tmp_path / "v2"
    (base / "frames" / "app_short").mkdir(parents=True)
    features().to_parquet(base / "frames" / "app_short" / "evaluate.parquet")
    s = ing.ingest(str(sessions), tmp_path / "v3", base=base)
    assert not (tmp_path / "v3" / "frames" / "app_short").exists()
    assert [r["clip"] for r in s["sessions"] if r["status"] == "removed"] == ["app_short"]


def test_a_run_that_stops_partway_leaves_no_out_folder(sessions, tmp_path, monkeypatch):
    """Pruning reads every carried-over clip's consent.json; if one read fails, --out must not hold the
    unpruned base copy (withdrawn users' features included) for the upload step to pick up."""
    v2 = tmp_path / "v2"
    ing.ingest(str(sessions), v2)
    withdraw(sessions, "good1")
    real = ing.Store.read_json

    def flaky(self, session, name):
        if session == "good2":
            raise OSError("403 Forbidden")
        return real(self, session, name)
    monkeypatch.setattr(ing.Store, "read_json", flaky)
    v3 = tmp_path / "v3"
    with pytest.raises(OSError):
        ing.ingest(str(sessions), v3, base=v2)
    assert not v3.exists() and not (tmp_path / "v3.partial").exists()
    monkeypatch.setattr(ing.Store, "read_json", real)
    ing.ingest(str(sessions), v2)                        # a re-run in place still adds to what is there
    assert (v2 / "ingest_report.json").exists() and list((v2 / "frames").glob("app_*"))


def test_rerunning_with_a_base_keeps_the_newer_labels(tmp_path):
    """Audit: --base's older label file was copied over --out's newer one on a re-run, so a user's later session
    dropped out of the labels while its frames stayed (skipped as already there)."""
    root = tmp_path / "sessions"
    session(root, "good1", user="u1")
    v2 = tmp_path / "v2"
    ing.ingest(str(root), v2)
    session(root, "good2", user="u1")
    v3 = tmp_path / "v3"
    user = "app_" + ("u1" * 20)[:12]
    labels = lambda: sorted(c["file"] for c in json.loads((v3 / "labels" / f"{user}_gaze_labels.json").read_text())["clips"])
    ing.ingest(str(root), v3, base=v2)
    first = labels()
    assert first == [f"{user}_good1.webm", f"{user}_good2.webm"]
    ing.ingest(str(root), v3, base=v2)                                    # the same command again
    assert labels() == first
    assert sorted(p.name for p in (v3 / "frames").iterdir()) == [f"{user}_good1", f"{user}_good2"]


def test_a_base_downloaded_one_folder_down_is_refused(sessions, tmp_path):
    """Audit: `gcloud storage cp -r .../inputs/v1 inputs_team_v1` into an existing folder nests it (inputs_team_v1/v1):
    the base then merged nothing, and the new inputs left out the team's recordings without a word."""
    v1 = tmp_path / "v1"
    ing.ingest(str(sessions), v1)
    nested = tmp_path / "inputs_team_v1"
    shutil.copytree(v1, nested / "v1")
    with pytest.raises(SystemExit, match="no frames/ or labels/"):
        ing.ingest(str(sessions), tmp_path / "v2", base=nested)
    assert not (tmp_path / "v2").exists()
    s = ing.ingest(str(sessions), tmp_path / "v2", base=v1)
    assert s["base_clips"] == len(list((v1 / "frames").iterdir()))


def test_a_withdrawn_users_rows_can_be_scrubbed_from_uploaded_reports(sessions, tmp_path):
    """Audit: after a withdrawal, the reports already uploaded kept the user's accepted rows (stats taken from their
    features). The withdrawal steps run scrub_report on each."""
    out = tmp_path / "v2"
    ing.ingest(str(sessions), out)
    report = out / "ingest_report.json"
    user = "app_" + ("u1" * 20)[:12]
    before = json.loads(report.read_text())["sessions"]
    assert any(r.get("person") == user for r in before)
    assert ing.scrub_report(report, user) == sum(1 for r in before if r.get("person") == user)
    after = json.loads(report.read_text())["sessions"]
    assert not any(r.get("person") == user or str(r.get("clip", "")).startswith(user) for r in after)
    assert len(after) == len(before) - sum(1 for r in before if r.get("person") == user)


def test_with_an_approved_list_only_those_sessions_as_reviewed_are_accepted(sessions, tmp_path):
    """Audit: anyone can mint cookies and send consented calibrations with made-up step labels; the daily retrain
    took them all, and each cookie voted as one person in the gate. A reviewer now approves sessions by id and
    content: a session changed after review, or never reviewed, waits."""
    first = ing.ingest(str(sessions), tmp_path / "review")
    hashes = {r["session_id"]: r["review"] for r in first["sessions"] if r.get("status") == "accepted"}
    assert set(hashes) == {"good1", "good2", "good3"} and all(len(h["features_sha256"]) == 64 for h in hashes.values())
    task = sessions / "good2/gaze_task.json"
    doc = json.loads(task.read_text())
    doc["steps"][1]["target"] = "desk_note"                    # relabelled after review
    task.write_text(json.dumps(doc))
    s = ing.ingest(str(sessions), tmp_path / "out", approved={"good1": hashes["good1"], "good2": hashes["good2"]})
    status = {r["session_id"]: r.get("reason", "accepted") for r in s["sessions"]}
    assert status["good1"] == "accepted"
    assert "awaiting review" in status["good2"] and "awaiting review" in status["good3"]
    assert sorted(p.name for p in (tmp_path / "out/frames").iterdir()) == ["app_u1u1u1u1u1u1_good1"]
    assert ing.ingest(str(sessions), tmp_path / "none", approved={})["accepted"] == 0


def test_the_command_line_writes_and_reads_an_approval(sessions, tmp_path):
    ing.main(["--sessions", str(sessions), "--out", str(tmp_path / "review"), "--write-approval", str(tmp_path / "a.json")])
    doc = json.loads((tmp_path / "a.json").read_text())
    assert set(doc["sessions"]) == {"good1", "good2", "good3"}
    del doc["sessions"]["good3"]                                    # the reviewer can't vouch for this one
    (tmp_path / "a.json").write_text(json.dumps(doc))
    ing.main(["--sessions", str(sessions), "--out", str(tmp_path / "out"), "--approved", str(tmp_path / "a.json")])
    assert sorted(p.name.split("_")[-1] for p in (tmp_path / "out/frames").iterdir()) == ["good1", "good2"]


def test_a_second_review_round_in_the_same_folder_still_lists_earlier_sessions(sessions, tmp_path):
    """Audit: a re-run into the same --out skipped sessions already there ('already in the base inputs'), so
    --write-approval left them out and uploading that file revoked their approval."""
    review = tmp_path / "inputs_review"
    ing.main(["--sessions", str(sessions), "--out", str(review), "--write-approval", str(tmp_path / "a1.json")])
    session(sessions, "good4", user="u5")
    ing.main(["--sessions", str(sessions), "--out", str(review), "--write-approval", str(tmp_path / "a2.json")])
    first, second = (json.loads((tmp_path / n).read_text())["sessions"] for n in ("a1.json", "a2.json"))
    assert set(second) == set(first) | {"good4"} and all(second[k] == v for k, v in first.items())


def test_a_carried_over_clip_whose_approval_was_revoked_or_relabelled_leaves(sessions, tmp_path):
    """Audit: with --approved, clips already in --out (or --base) were never checked against the list again."""
    hashes = {r["session_id"]: r["review"] for r in ing.ingest(str(sessions), tmp_path / "review")["sessions"]
              if r.get("status") == "accepted"}
    out = tmp_path / "v2"
    ing.ingest(str(sessions), out, approved=hashes)
    task = sessions / "good3/gaze_task.json"
    doc = json.loads(task.read_text())
    doc["steps"][1]["target"] = "desk_note"                    # relabelled after approval
    task.write_text(json.dumps(doc))
    s = ing.ingest(str(sessions), out, approved={"good1": hashes["good1"], "good3": hashes["good3"]})  # good2 revoked
    u1 = "app_" + ("u1" * 20)[:12]
    assert sorted(p.name for p in (out / "frames").iterdir()) == [f"{u1}_good1"]
    assert [c["file"] for c in json.loads((out / "labels" / f"{u1}_gaze_labels.json").read_text())["clips"]] == \
        [f"{u1}_good1.webm"]
    assert not list((out / "labels").glob("app_" + ("u2" * 20)[:12] + "*"))
    status = {r["session_id"]: r["status"] for r in s["sessions"]}
    assert status["good1"] == "kept" and status["good2"] == status["good3"] == "removed"


def test_the_command_line_wants_a_review_decision(sessions, tmp_path):
    """Audit: without --approved every consented session trained, and the runbook's command had no --approved."""
    with pytest.raises(SystemExit, match="--approved"):
        ing.main(["--sessions", str(sessions), "--out", str(tmp_path / "out")])
    assert not (tmp_path / "out").exists()
    ing.main(["--sessions", str(sessions), "--out", str(tmp_path / "local"), "--unreviewed"])
    assert list((tmp_path / "local/frames").glob("app_*"))


def test_a_withdrawal_landing_during_a_run_removes_the_carried_clip(sessions, tmp_path, monkeypatch):
    """Audit: pruning read good1's consent before the user withdrew; the loop read it after, called the session
    'skipped' and left its carried-over frames and labels in --out."""
    out = tmp_path / "v2"
    ing.ingest(str(sessions), out)
    u1 = "app_" + ("u1" * 20)[:12]
    real, reads = ing.Store.read_json, {"n": 0}

    def withdraws_after_pruning(self, session, name):
        if session == "good1" and name == "consent.json":
            reads["n"] += 1
            if reads["n"] == 2:                          # the first read was pruning's: now the user withdraws
                withdraw(sessions, "good1")
        return real(self, session, name)
    monkeypatch.setattr(ing.Store, "read_json", withdraws_after_pruning)
    s = ing.ingest(str(sessions), out)
    assert not (out / "frames" / f"{u1}_good1").exists()
    assert [c["file"] for c in json.loads((out / "labels" / f"{u1}_gaze_labels.json").read_text())["clips"]] == \
        [f"{u1}_good2.webm"]
    assert {r["session_id"]: r["status"] for r in s["sessions"]}["good1"] == "removed"


def test_a_withdrawal_after_the_session_was_read_still_leaves_before_the_run_ends(sessions, tmp_path, monkeypatch):
    real, reads = ing.Store.read_json, {"n": 0}

    def withdraws_after_its_read(self, session, name):
        if session == "good3" and name == "consent.json":
            reads["n"] += 1
            if reads["n"] == 2:                          # the loop read it as valid; this is the closing check
                withdraw(sessions, "good3")
        return real(self, session, name)
    monkeypatch.setattr(ing.Store, "read_json", withdraws_after_its_read)
    s = ing.ingest(str(sessions), tmp_path / "out")
    assert not list((tmp_path / "out/frames").glob("app_" + ("u2" * 20)[:12] + "*"))
    assert not list((tmp_path / "out/labels").glob("app_" + ("u2" * 20)[:12] + "*"))
    assert {r["session_id"]: r["status"] for r in s["sessions"]}["good3"] == "removed"
