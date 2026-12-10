"""errors.csv holds single frames (person, clip, time, every feature), so only a pipeline run's
runs/<config>/ folder keeps it, where the withdrawal steps (docs/gaze_training_data.md) delete it:
not the run's scratch folder, the registry or W&B."""
import json
import shutil
import sys
import tempfile
import types
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import gate  # noqa: E402
import gaze_tasks  # noqa: E402
import release  # noqa: E402
import train  # noqa: E402
from test_gate import GOOD, RULES, metrics, write_run  # noqa: E402

FRAME = "person,clip,t_s,target,on_camera_label,predicted,prob_on_camera,yaw\napp_abcdef012345,app_abcdef012345_s1,1.2,camera,1,0,0.1,3.4\n"


def approved_run(tmp_path):
    folder = write_run(tmp_path, "approved", metrics(**GOOD))
    (folder / "run_info.json").write_text(json.dumps({"run_name": "approved", "git_commit": "commit1",
        "config": {"features": ["yaw"]}, "versions": {"scikit-learn": "1.9.1"}}))
    (folder / "errors.csv").write_text(FRAME)
    return folder


def test_pipeline_training_keeps_errors_csv_only_in_its_runs_folder(tmp_path, monkeypatch):
    for var in ("WANDB_API_KEY", "WANDB_SECRET", "WANDB_MODE"):
        monkeypatch.delenv(var, raising=False)
    scratch = tmp_path / "local_disk"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    run_root = tmp_path / "pipeline_runs" / "tag1"           # on Vertex: the /gcs mount of the ML bucket
    table = gaze_tasks.table_path(run_root, calibrated=False)
    table.parent.mkdir(parents=True)
    train.demo_data().to_csv(table, index=False)
    out = gaze_tasks.train_one(run_root, ROOT / "configs" / "demo.yaml")
    assert sorted(run_root.rglob("errors.csv")) == [out / "errors.csv"]
    assert not (run_root / "work").exists()
    assert not list(scratch.iterdir())                       # the local scratch copy is gone too


def test_registry_keeps_what_serving_loads_and_not_the_per_frame_errors(tmp_path):
    decision = gate.decide([approved_run(tmp_path)], RULES)
    dest = gate.register(decision, tmp_path / "registry")
    assert {p.name for p in dest.iterdir()} == set(release.ARTIFACTS)
    assert set(gate.MODEL_FILES) == set(release.ARTIFACTS)


def test_a_candidate_registered_with_errors_csv_still_releases_after_it_is_deleted(tmp_path):
    folder = approved_run(tmp_path)
    decision = gate.decide([folder], RULES)
    dest = gate.register(decision, tmp_path / "registry")
    shutil.copy2(folder / "errors.csv", dest / "errors.csv")  # what register copied before
    assert gate.register(decision, tmp_path / "registry") == dest
    before = release.make_release(decision, dest, tmp_path / "run1", "commit1")
    (dest / "errors.csv").unlink()                            # the withdrawal step
    after = release.make_release(decision, dest, tmp_path / "run1", "commit1")
    assert after["sha256"] == before["sha256"]
    assert release.verify({**after, "model_dir": "gs://ml/registry/candidates/x"}, "run1", "commit1")
    assert gate.register(decision, tmp_path / "registry") == dest and not (dest / "errors.csv").exists()


class FakeWandb(types.ModuleType):
    """Records what log_to_wandb sends, instead of a W&B account."""

    def __init__(self):
        super().__init__("wandb")
        self.logged, self.files = {}, []
        fake = self

        class Run:
            url = None
            summary = {}

            def log(self, data):
                fake.logged.update(data)

            def log_artifact(self, artifact):
                fake.files += artifact.files

            def finish(self):
                pass

        class Table:
            def __init__(self, columns=None, data=None, dataframe=None):
                self.columns = list(dataframe.columns) if dataframe is not None else list(columns)

        class Artifact:
            def __init__(self, name, type):
                self.files = []

            def add_file(self, path):
                self.files.append(Path(path).name)

        self.init = lambda **kw: Run()
        self.Table, self.Artifact = Table, Artifact


def test_wandb_gets_no_per_frame_rows(tmp_path, monkeypatch):
    fake = FakeWandb()
    monkeypatch.setitem(sys.modules, "wandb", fake)
    cfg = yaml.safe_load((ROOT / "configs" / "demo.yaml").read_text())
    out = tmp_path / "o"
    train.run(cfg, "demo", str(out), use_wandb="on", workdir=tmp_path / "w")
    assert not pd.read_csv(out / "errors.csv").empty             # the run folder still has it
    assert sorted(fake.files) == sorted(release.ARTIFACTS)
    assert "top_errors" not in fake.logged and "per_person" in fake.logged
    frame_columns = {"clip", "t_s", "t_ms", *cfg["features"]}
    assert not [name for name, t in fake.logged.items() if frame_columns & set(t.columns)]
