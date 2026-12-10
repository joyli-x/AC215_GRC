"""Prevent stale-model promotion, incomplete artifacts and retraining on unchanged data."""
import json
from pathlib import Path
import sys

import pytest
from google.api_core.exceptions import NotFound, PreconditionFailed

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gate  # noqa: E402
import gaze_tasks  # noqa: E402
import ingest_sessions  # noqa: E402
import prepare_inputs  # noqa: E402
import release  # noqa: E402
from test_gate import GOOD, RULES, metrics, write_run  # noqa: E402
from test_ingest import session  # noqa: E402


@pytest.fixture
def consented_sessions(tmp_path):
    root = tmp_path / "sessions"
    session(root, "good1", user="u1")
    session(root, "good2", user="u1")
    session(root, "good3", user="u2")
    return root


def approved_run(tmp_path):
    folder = write_run(tmp_path, "approved", metrics(**GOOD))
    (folder / "run_info.json").write_text(json.dumps({"run_name": "approved", "git_commit": "commit1",
        "config": {"features": ["eye_open"]}, "versions": {"scikit-learn": "1.9.1"}}))
    return folder


def test_approved_release_checks_artifacts_and_provenance(tmp_path):
    folder = approved_run(tmp_path)
    decision = gate.decide([folder], RULES)
    registered = gate.register(decision, tmp_path / "registry")
    manifest = release.make_release(decision, registered, tmp_path / "run1", "commit1")
    manifest["model_dir"] = "gs://models/immutable/run1"
    assert release.verify(manifest, "run1", "commit1")
    for key in ("model.joblib", "run_info.json", "metrics.json"):
        assert len(manifest["sha256"][key]) == 64
    with pytest.raises(ValueError, match="provenance"):
        release.verify(manifest, "older-run", "commit1")
    with pytest.raises(ValueError, match="different commit"):
        release.make_release(decision, registered, tmp_path / "run1", "wrong-commit")


def test_rejection_cannot_reuse_preexisting_candidate(tmp_path):
    folder = approved_run(tmp_path)
    first = gate.decide([folder], RULES)
    gate.register(first, tmp_path / "registry")
    rejected = gate.decide([tmp_path / "missing"], RULES)
    assert gate.register(rejected, tmp_path / "registry") is None
    manifest = release.make_release(rejected, None, tmp_path / "new-run", "commit2")
    assert manifest["status"] == "rejected" and "model_dir" not in manifest
    assert not release.verify(manifest, "new-run", "commit2")


@pytest.mark.parametrize("metric,value", [("ff", float("-inf")), ("recall", float("nan")), ("recall", 1.5)])
def test_gate_rejects_invalid_metrics(tmp_path, metric, value):
    folder = write_run(tmp_path, "invalid", metrics(**{**GOOD, metric: value}))
    assert gate.decide([folder], RULES)["promoted"] is None


def test_folds_missing_metrics_or_artifacts_are_not_a_pass(tmp_path):
    data = metrics(**GOOD)
    data["cv"]["folds"][0]["model"]["balanced_accuracy"] = None
    folder = write_run(tmp_path, "invalid", data)
    assert gate.decide([folder], RULES)["promoted"] is None
    (folder / "model.joblib").unlink()
    assert gate.decide([folder], RULES)["promoted"] is None


def test_pipeline_gate_always_writes_current_run_release(tmp_path, monkeypatch):
    folder = approved_run(tmp_path)
    run_root = tmp_path / "pipeline-run"
    target = run_root / "runs" / "gaze"
    target.mkdir(parents=True)
    for source in folder.iterdir():
        (target / source.name).write_bytes(source.read_bytes())
    monkeypatch.setenv("GIT_COMMIT", "commit1")
    gaze_tasks.run_gate(run_root, [Path("gaze.yaml")], Path(gate.__file__).parent / "configs/promotion.yaml", tmp_path / "registry")
    assert json.loads((run_root / "release.json").read_text())["status"] == "approved"
    (target / "model.joblib").unlink()
    gaze_tasks.run_gate(run_root, [Path("gaze.yaml")], Path(gate.__file__).parent / "configs/promotion.yaml", tmp_path / "registry")
    assert json.loads((run_root / "release.json").read_text())["status"] == "rejected"


class Blob:
    def __init__(self, client, name):
        self.client, self.name = client, name

    def download_as_bytes(self):
        if self.name not in self.client.objects:
            raise NotFound(self.name)
        return self.client.objects[self.name]

    def download_as_text(self):
        return self.download_as_bytes().decode()

    def download_to_filename(self, filename):
        Path(filename).write_bytes(self.download_as_bytes())

    def upload_from_filename(self, filename, if_generation_match):
        self.upload_from_string(Path(filename).read_bytes(), if_generation_match)

    def upload_from_string(self, value, if_generation_match):
        if if_generation_match == 0 and self.name in self.client.objects:
            raise PreconditionFailed(self.name)
        self.client.objects[self.name] = value.encode() if isinstance(value, str) else value


class Cloud:
    def __init__(self, curated=True):
        self.objects = {}
        if curated:            # the team's approved base, as gs://ml/curated holds it
            self.objects["curated/labels/team_a_gaze_labels.json"] = json.dumps({"clips": []}).encode()

    def bucket(self, _name):
        return self

    def blob(self, name):
        return Blob(self, name)

    def list_blobs(self, _bucket, prefix):
        return [self.blob(name) for name in self.objects if name.startswith(prefix)]


def approve_all(client, sessions, tmp_path):
    """What a reviewer uploads after reading a local ingest's report."""
    report = ingest_sessions.ingest(str(sessions), tmp_path / "review")
    client.objects[prepare_inputs.APPROVED_KEY] = json.dumps({"sessions": {
        r["session_id"]: r["review"] for r in report["sessions"] if r.get("status") == "accepted"}}).encode()


def test_unreviewed_app_sessions_never_reach_an_automatic_snapshot(consented_sessions, tmp_path):
    client = Cloud()
    alone = prepare_inputs.prepare(client, "gs://ml/curated", str(consented_sessions), "ml", "commit1")
    assert alone["accepted_sessions"] == 0 and alone["awaiting_review"] == 3
    assert not [n for n in client.objects if "/frames/app_" in n or "/labels/app_" in n]
    approve_all(client, consented_sessions, tmp_path)
    reviewed = prepare_inputs.prepare(client, "gs://ml/curated", str(consented_sessions), "ml", "commit1")
    assert reviewed["accepted_sessions"] == 3 and reviewed["awaiting_review"] == 0


def test_data_versioning_idempotency_and_revocation(consented_sessions, tmp_path):
    client = Cloud()
    approve_all(client, consented_sessions, tmp_path)
    first = prepare_inputs.prepare(client, "gs://ml/curated", str(consented_sessions), "ml", "commit1", source_version="ml1")
    assert first["changed"] and first["accepted_sessions"] == 3
    client.objects["training/gaze/automation/last_evaluated.json"] = json.dumps(first).encode()
    # A frontend-only commit does not force another training job.
    unchanged = prepare_inputs.prepare(client, "gs://ml/curated", str(consented_sessions), "ml", "frontend-commit", source_version="ml1")
    assert not unchanged["changed"]
    forced = prepare_inputs.prepare(client, "gs://ml/curated", str(consented_sessions), "ml", "commit1", force=True)
    assert forced["input_sha256"] == first["input_sha256"]
    # A revoked calibration must disappear even if it was included in an older snapshot.
    consent = consented_sessions / "good1/consent.json"
    doc = json.loads(consent.read_text())
    doc["withdrawn_at"] = "now"
    consent.write_text(json.dumps(doc))
    revoked = prepare_inputs.prepare(client, "gs://ml/curated", str(consented_sessions), "ml", "commit1")
    assert revoked["input_sha256"] != first["input_sha256"] and revoked["accepted_sessions"] == 2


def test_snapshot_integrity_and_unsafe_base_paths(consented_sessions, tmp_path):
    client = Cloud()
    approve_all(client, consented_sessions, tmp_path)
    prepare_inputs.prepare(client, "gs://ml/curated", str(consented_sessions), "ml", "commit1")
    corrupted = next(name for name in client.objects if name.endswith("evaluate.parquet"))
    client.objects[corrupted] = b"tampered"
    with pytest.raises(ValueError, match="collision"):
        prepare_inputs.prepare(client, "gs://ml/curated", str(consented_sessions), "ml", "commit1", force=True)


def test_a_base_uri_with_no_curated_labels_is_refused(consented_sessions):
    with pytest.raises(ValueError, match="No curated labels"):
        prepare_inputs.prepare(Cloud(curated=False), "gs://ml/curated", str(consented_sessions), "ml", "commit1")


@pytest.mark.parametrize("uri", ["local", "gs://bucket", "gs:///empty"])
def test_input_location_requires_explicit_cloud_folder(uri):
    with pytest.raises(ValueError):
        prepare_inputs.split_uri(uri)
