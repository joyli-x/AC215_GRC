"""W&B logging for experiment runs. Uses a fake `wandb` module, so no account or network is needed."""
import json
import shutil
import sys
import types
from pathlib import Path

import pytest

EVAL_DIR = Path(__file__).resolve().parents[1] / "eval"
sys.path.insert(0, str(EVAL_DIR))

import asr_dump  # noqa: E402  # pyright: ignore[reportMissingImports]
import experiments  # noqa: E402  # pyright: ignore[reportMissingImports]
import wandb_log  # noqa: E402  # pyright: ignore[reportMissingImports]

from conftest import FIXTURES  # noqa: E402


class FakeRun:
    def __init__(self, calls, **kwargs):
        self.calls, self.kwargs, self.summary, self.logged = calls, kwargs, {}, []
        self.url = f"https://wandb.ai/fake/{kwargs['name']}"

    def log(self, data):
        self.logged.append(data)

    def finish(self):
        self.calls["finished"] += 1


@pytest.fixture
def fake_wandb(monkeypatch):
    calls = {"runs": [], "finished": 0}
    mod = types.ModuleType("wandb")

    def init(**kwargs):
        run = FakeRun(calls, **kwargs)
        calls["runs"].append(run)
        return run

    mod.init = init
    mod.Table = lambda columns, data: {"columns": columns, "data": data}
    monkeypatch.setitem(sys.modules, "wandb", mod)
    return calls


@pytest.fixture
def run_dir(tmp_path):
    aligned = tmp_path / "aligned"
    aligned.mkdir()
    shutil.copy(FIXTURES / "fake_whisperx_output.json", aligned / "fake_whisperx_output.json")
    (aligned / "run_info.json").write_text(json.dumps({
        "asr": {"model": "base", "initial_prompt": "Umm, uh", "batch_size": 8},
        "versions": {"whisperx": "3.8.6"},
        "clips": {"fake_whisperx_output": {"runtime_s": 3.2}},
        "peak_memory_mb": 1530.5,
    }))
    return experiments.run_experiment("prompt", aligned, FIXTURES / "labels", {}, "base with prompt",
                                      experiments_dir=tmp_path / "exp")


def test_payload_has_settings_metrics_and_clips(run_dir):
    p = wandb_log.build_payload(run_dir)
    assert p["name"] == "prompt" and p["notes"] == "base with prompt"
    assert p["config"]["asr_model"] == "base" and p["config"]["prompt_on"] is True
    assert p["metrics"]["wer"] == 0.0 and p["metrics"]["filler_recall"] == 1.0
    assert p["metrics"]["mean_runtime_s_per_clip"] == 3.2
    assert p["metrics"]["peak_memory_mb"] == 1530.5
    assert "pause_precision" in p["metrics"]          # measured on the fake labels
    assert len(p["per_clip"]) == 1


def test_unmeasured_metrics_are_left_out(run_dir):
    summary = json.loads((run_dir / "summary.json").read_text())
    summary["pause_recall"] = None
    (run_dir / "summary.json").write_text(json.dumps(summary))
    assert "pause_recall" not in wandb_log.build_payload(run_dir)["metrics"]


def test_log_run_sends_one_run(run_dir, fake_wandb):
    url = wandb_log.log_run(run_dir, project="grc-audio-test")
    run = fake_wandb["runs"][0]
    assert run.kwargs["project"] == "grc-audio-test" and run.kwargs["group"] == "prompt"
    assert run.kwargs["config"]["asr_model"] == "base"
    assert run.summary["filler_recall"] == 1.0
    assert run.logged and "per_clip" in run.logged[0]
    assert fake_wandb["finished"] == 1 and url.endswith(run_dir.name)


def test_sync_all_uploads_every_saved_run(run_dir, fake_wandb):
    urls = experiments.sync_runs([], True, "p", experiments_dir=run_dir.parent)
    assert len(urls) == 1 and fake_wandb["finished"] == 1


def test_sync_unknown_run_fails_clearly(run_dir, fake_wandb):
    with pytest.raises(SystemExit, match="no saved run named"):
        experiments.sync_runs(["nope"], False, "p", experiments_dir=run_dir.parent)


def test_missing_wandb_gives_install_hint(run_dir, monkeypatch):
    monkeypatch.setitem(sys.modules, "wandb", None)
    with pytest.raises(SystemExit, match="uv add --dev wandb"):
        wandb_log.log_run(run_dir)


def test_peak_memory_is_a_positive_number():
    mb = asr_dump.peak_memory_mb()
    assert mb is None or mb > 0
