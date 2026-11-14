"""Tests for the experiment tooling (eval/experiments.py and asr_dump.py helpers).

None of these need WhisperX: they use the fake fixture as "cached ASR output".
"""
import csv
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest

EVAL_DIR = Path(__file__).resolve().parents[1] / "eval"
sys.path.insert(0, str(EVAL_DIR))

# eval/ is added to the path just above; the type checker can't follow that.
import asr_dump  # noqa: E402  # pyright: ignore[reportMissingImports]
import experiments  # noqa: E402  # pyright: ignore[reportMissingImports]

from conftest import FIXTURES, write_tone_wav  # noqa: E402


@pytest.fixture
def aligned_dir(tmp_path):
    d = tmp_path / "aligned" / "fake"
    d.mkdir(parents=True)
    shutil.copy(FIXTURES / "fake_whisperx_output.json", d / "fake_whisperx_output.json")
    (d / "run_info.json").write_text(json.dumps({"asr": {"model": "small.en", "initial_prompt": "Um, uh"}}))
    return d


def test_run_writes_all_log_files(aligned_dir, tmp_path):
    exp_dir = tmp_path / "experiments"
    run_dir = experiments.run_experiment(
        # pinned to 0.3 s: the fake labels include a 0.32 s pause; this test is about logging, not thresholds
        "baseline", aligned_dir, FIXTURES / "labels", {"pause_min_s": 0.3}, "test run", experiments_dir=exp_dir
    )
    for name in ("summary.json", "config.json", "asr_run_info.json", "environment.json",
                 "data.json", "per_clip.csv"):
        assert (run_dir / name).exists(), name
    assert (run_dir / "predictions" / "fake_whisperx_output" / "01_audio_features.json").exists()

    summary = json.loads((run_dir / "summary.json").read_text())
    # The fake labels were written to match the fake output exactly.
    assert summary["wer"] == 0.0
    assert summary["pause_recall"] == 1.0 and summary["filler_recall"] == 1.0

    with open(exp_dir / "index.csv") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 1 and rows[0]["asr_model"] == "small.en" and rows[0]["initial_prompt"] == "True"


def test_override_changes_results_and_is_logged(aligned_dir, tmp_path):
    exp_dir = tmp_path / "experiments"
    experiments.run_experiment("default", aligned_dir, FIXTURES / "labels", {}, experiments_dir=exp_dir)
    run_dir = experiments.run_experiment(
        "strict", aligned_dir, FIXTURES / "labels", {"pause_min_s": 0.5}, experiments_dir=exp_dir
    )
    summary = json.loads((run_dir / "summary.json").read_text())
    assert summary["pause_recall"] < 1.0          # 0.45 s and 0.32 s pauses no longer detected
    config = json.loads((run_dir / "config.json").read_text())
    assert config["resolved"]["pause_min_s"] == 0.5
    with open(exp_dir / "index.csv") as f:
        assert [r["overrides"] for r in csv.DictReader(f)] == ["", "pause_min_s=0.5"]


def test_missing_clip_is_recorded_not_fatal(tmp_path):
    empty = tmp_path / "aligned_empty"
    empty.mkdir()
    run_dir = experiments.run_experiment("missing", empty, FIXTURES / "labels", {},
                                         experiments_dir=tmp_path / "exp")
    summary = json.loads((run_dir / "summary.json").read_text())
    assert summary["n_failed"] == 1 and summary["wer"] is None


def test_wav_next_to_aligned_output_enables_prosody(aligned_dir, tmp_path):
    write_tone_wav(aligned_dir / "fake_whisperx_output.wav", seconds=14.0)
    run_dir = experiments.run_experiment("prosody", aligned_dir, FIXTURES / "labels", {},
                                         experiments_dir=tmp_path / "exp")
    pred = json.loads((run_dir / "predictions" / "fake_whisperx_output" / "01_audio_features.json").read_text())
    assert pred["metrics"]["pitch_mean_hz"] == pytest.approx(150, rel=0.02)


def test_parse_overrides_types():
    out = experiments.parse_overrides(["pause_min_s=0.25", "rate_mode=articulation",
                                       "count_discourse_markers=false", "min_words_for_rate=3"])
    assert out == {"pause_min_s": 0.25, "rate_mode": "articulation",
                   "count_discourse_markers": False, "min_words_for_rate": 3}


def test_parse_overrides_rejects_unknown_key():
    with pytest.raises(SystemExit):
        experiments.parse_overrides(["pause_threshold=0.3"])


# ---------- asr_dump helpers ----------

def test_shift_times_moves_segments_and_words_but_keeps_nulls():
    segs = [{"start": 1.0, "end": 2.0, "words": [{"word": "a", "start": 1.0, "end": 1.5}, {"word": "2023"}]}]
    out = asr_dump.shift_times(segs, 0.25)
    assert out[0]["start"] == 1.25 and out[0]["words"][0]["start"] == 1.25
    assert "start" not in out[0]["words"][1]


def test_write_wav_roundtrip(tmp_path):
    audio = np.sin(np.linspace(0, 100, 16000)).astype(np.float32)
    path = tmp_path / "a.wav"
    asr_dump.write_wav(audio, path)
    import wave
    with wave.open(str(path)) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1 and w.getnframes() == 16000


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_probe_offset_detects_late_audio(tmp_path):
    import subprocess
    clip = tmp_path / "late_audio.webm"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=2:s=64x64:r=10",
        "-itsoffset", "0.5", "-f", "lavfi", "-i", "sine=d=1.5",
        "-c:v", "libvpx", "-c:a", "libopus", "-shortest", str(clip),
    ], check=True)
    offset, _ = asr_dump.probe_offset_and_duration(clip)
    assert offset == pytest.approx(0.5, abs=0.05)


def test_unlabelled_parts_are_not_measured_not_zero(aligned_dir, tmp_path):
    labels = tmp_path / "labels"
    labels.mkdir()
    # Typed transcript + fillers only; no pauses (no Audacity).
    full = json.loads((FIXTURES / "labels" / "fake_whisperx_output.labels.json").read_text())
    (labels / "fake_whisperx_output.labels.json").write_text(json.dumps(
        {"clip": full["clip"], "transcript": full["transcript"], "fillers": full["fillers"]}))
    run_dir = experiments.run_experiment("nopauses", aligned_dir, labels, {}, experiments_dir=tmp_path / "exp")
    summary = json.loads((run_dir / "summary.json").read_text())
    assert summary["wer"] == 0.0 and summary["filler_recall"] == 1.0
    assert summary["pause_precision"] is None and summary["pause_recall"] is None


def test_experiment_settings_match_the_service():
    # Experiments must measure the same setup the service runs.
    from app.stages import s1_transcribe
    assert asr_dump.DEFAULT_PROMPT == s1_transcribe.INITIAL_PROMPT
    assert asr_dump.DEFAULT_MODEL == s1_transcribe.MODEL_NAME


# ---------- DVC data versioning ----------

DVC_DIR_FILE = """outs:
- md5: 3f2a91c0aa11bb22cc33dd44ee55ff66.dir
  size: 4823112
  nfiles: 2
  hash: md5
  path: clips
"""


def test_parse_dvc_file_reads_outs():
    outs = experiments.parse_dvc_file(DVC_DIR_FILE)
    assert outs == [{"md5": "3f2a91c0aa11bb22cc33dd44ee55ff66.dir", "size": "4823112",
                     "nfiles": "2", "path": "clips"}]


def test_parse_dvc_file_ignores_other_sections():
    text = "deps:\n- md5: aaa\n  path: raw.csv\n" + DVC_DIR_FILE + "meta:\n  owner: team\n"
    assert [o["path"] for o in experiments.parse_dvc_file(text)] == ["clips"]


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_data_version_records_committed_dvc_files(tmp_path, monkeypatch):
    import subprocess
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    (repo / "data" / "clips.dvc").write_text(DVC_DIR_FILE)
    run = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)  # noqa: E731
    run("init", "-q")
    run("add", ".")
    run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "track clips")
    monkeypatch.setattr(experiments, "REPO_ROOT", repo)

    data = experiments.data_version(repo / "labels")
    assert data["tool"] == "dvc" and len(data["datasets"]) == 1
    d = data["datasets"][0]
    assert d["dvc_file"] == "data/clips.dvc" and d["md5"].startswith("3f2a91c0")
    assert d["dvc_file_commit"] and d["dvc_file_uncommitted"] is False
    assert experiments.dataset_version_label(data) == "clips@3f2a91c0"

    (repo / "data" / "clips.dvc").write_text(DVC_DIR_FILE.replace("3f2a", "9999"))
    assert experiments.data_version(repo / "labels")["datasets"][0]["dvc_file_uncommitted"] is True


def test_data_version_without_dvc_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(experiments, "REPO_ROOT", tmp_path)   # not a git repo, no .dvc files
    data = experiments.data_version(tmp_path / "labels")
    assert data["datasets"] == [] and "note" in data
