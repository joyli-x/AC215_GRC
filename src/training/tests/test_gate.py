"""The promotion gate: a model reaches the registry only if it passes every rule."""
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import gate  # noqa: E402

RULES = yaml.safe_load((ROOT / "configs" / "promotion.yaml").read_text())


def metrics(model_ba, rule_ba, ff, recall, rule_recall=0.4, covered=None):
    covered = len(model_ba) if covered is None else covered
    folds = [{"person": f"p{i}", "n": 100, "model": {"balanced_accuracy": m}, "baseline": {"balanced_accuracy": r}}
             for i, (m, r) in enumerate(zip(model_ba, rule_ba))]
    return {"cv": {"folds": folds, "model": {"balanced_accuracy_mean": sum(model_ba) / len(model_ba)},
                   "operating_point": {"chosen": {"threshold": 0.3, "min_s": 3.0},
                                       "held_out_choice": {"recall": recall, "false_flags_per_min": ff,
                                                           "people_with_setting": covered, "people_total": len(model_ba)},
                                       "rule": [{"min_s": 2.0, "recall": rule_recall, "false_flags_per_min": 0.0}]}}}


def write_run(tmp_path, name, m):
    d = tmp_path / name
    d.mkdir()
    (d / "metrics.json").write_text(json.dumps(m))
    (d / "run_info.json").write_text(json.dumps({"run_name": name}))
    (d / "model.joblib").write_bytes(b"model")
    return d


GOOD = dict(model_ba=[.8] * 6, rule_ba=[.6] * 6, ff=0.1, recall=0.7)


def test_good_model_passes_and_is_registered(tmp_path):
    d = write_run(tmp_path, "good", metrics(**GOOD))
    decision = gate.decide([d], RULES)
    assert decision["promoted"] == str(d)
    dest = gate.register(decision, tmp_path / "registry")
    pointer = json.loads((tmp_path / "registry" / "CANDIDATE.json").read_text())
    assert (dest / "model.joblib").exists() and pointer["threshold"] == 0.3 and pointer["min_s"] == 3.0


def test_too_many_false_flags_is_rejected_and_nothing_registered(tmp_path):
    d = write_run(tmp_path, "noisy", metrics(**{**GOOD, "ff": 1.0}))
    decision = gate.decide([d], RULES)
    assert decision["promoted"] is None
    assert gate.register(decision, tmp_path / "registry") is None
    assert not (tmp_path / "registry" / "CANDIDATE.json").exists()
    failed = [c["check"] for c in decision["candidates"][0]["checks"] if not c["passed"]]
    assert failed == ["held_out_false_flags_per_min"]


def test_too_few_people_or_losing_to_the_rule_is_rejected(tmp_path):
    few = write_run(tmp_path, "few", metrics(**{**GOOD, "model_ba": [.8] * 3, "rule_ba": [.6] * 3}))
    worse = write_run(tmp_path, "worse", metrics(**{**GOOD, "model_ba": [.5] * 6}))
    decision = gate.decide([few, worse], RULES)
    assert decision["promoted"] is None


def test_best_passing_candidate_wins(tmp_path):
    a = write_run(tmp_path, "a", metrics(**GOOD))
    b = write_run(tmp_path, "b", metrics(**{**GOOD, "recall": 0.9}))
    assert gate.decide([a, b], RULES)["promoted"] == str(b)


def test_a_setting_that_only_works_for_some_people_is_rejected(tmp_path):
    d = write_run(tmp_path, "partial", metrics(**GOOD, covered=4))
    decision = gate.decide([d], RULES)
    failed = [c["check"] for c in decision["candidates"][0]["checks"] if not c["passed"]]
    assert decision["promoted"] is None and failed == ["people_with_a_held_out_setting"]
