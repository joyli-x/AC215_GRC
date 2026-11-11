"""The evaluation outputs added in MS3: confusion matrices, per-person and per-target breakdowns,
leave-one-person-out cross-validation, the error list, absolute-value features and the MLP option."""
import json
import sys
from pathlib import Path

import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import train  # noqa: E402


def cfg(**overrides):
    base = yaml.safe_load((ROOT / "configs" / "demo.yaml").read_text())
    return {**base, **overrides}


@pytest.fixture
def result(tmp_path):
    out = tmp_path / "out"
    r = train.run(cfg(cv="leave_one_group_out"), "demo", str(out), use_wandb="off", workdir=tmp_path / "w")
    return r, out


def test_confusion_counts_add_up_to_the_test_set(result):
    r, _ = result
    n_test = r["info"]["n_test"]
    for who in ("model", "baseline"):
        cm = r["metrics"]["confusion"][who]
        assert set(cm) == {"tp", "fp", "fn", "tn"}
        assert sum(cm.values()) == n_test


def test_per_person_covers_exactly_the_held_out_people(result):
    r, _ = result
    held_out = r["info"]["split"].split(":", 1)[1]
    people = {row["person"] for row in r["metrics"]["per_person"]}
    assert people and all(p in held_out for p in people)
    assert all({"n", "model_accuracy", "baseline_accuracy"} <= set(row) for row in r["metrics"]["per_person"])


def test_per_target_has_one_row_per_scripted_target(result):
    r, _ = result
    targets = {row["target"] for row in r["metrics"]["per_target"]}
    assert "camera" in targets and len(targets) >= 2
    camera = next(row for row in r["metrics"]["per_target"] if row["target"] == "camera")
    assert camera["share_on_camera"] == 1.0          # every camera look is labelled on camera


def test_leave_one_person_out_covers_every_person(result):
    r, _ = result
    cv = r["metrics"]["cv"]
    assert len(cv["folds"]) == 6                       # demo data has 6 people
    assert {"accuracy_mean", "accuracy_std", "f1_mean"} <= set(cv["model"])
    assert "baseline" in cv


def test_cv_is_skipped_without_the_setting_or_with_too_few_people():
    df = train.prepare(train.demo_data(n_people=6), cfg())
    assert train.cross_validate(df, cfg(cv=None)) is None                # cv not requested
    two = train.prepare(train.demo_data(n_people=2), cfg())
    assert train.cross_validate(two, cfg(cv="leave_one_group_out")) is None


def test_errors_csv_lists_only_mistakes_most_confident_first(result):
    _, out = result
    errors = pd.read_csv(out / "errors.csv")
    assert len(errors) <= 25
    assert (errors["predicted"] != errors["on_camera_label"]).all()
    conf = (errors["prob_on_camera"] - 0.5).abs()
    assert conf.is_monotonic_decreasing
    assert {"person", "clip", "t_s", "target"} <= set(errors.columns)    # enough to find the frame


def test_metrics_json_matches_the_returned_metrics(result):
    r, out = result
    assert json.loads((out / "metrics.json").read_text()) == json.loads(json.dumps(r["metrics"]))


def test_abs_features_are_added_before_training():
    df = train.prepare(train.demo_data(), cfg(abs_features=["gaze_yaw_err"],
                                              features=["gaze_yaw_err", "abs_gaze_yaw_err"]))
    assert (df["abs_gaze_yaw_err"] == df["gaze_yaw_err"].abs()).all()


def test_mlp_option_trains(tmp_path):
    c = cfg(model={"type": "mlp", "params": {"hidden_layer_sizes": [16], "max_iter": 500}})
    r = train.run(c, "demo", str(tmp_path / "o"), use_wandb="off", workdir=tmp_path / "w")
    assert r["metrics"]["model"]["accuracy"] > 0.8
