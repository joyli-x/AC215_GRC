"""The evaluation outputs added in MS3: confusion matrices, per-person and per-target breakdowns,
leave-one-person-out cross-validation, the error list, absolute-value features and the MLP option,
plus balancing people and cross-validated per-target results."""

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


# ---------------------------------------------------------------- outputs and breakdowns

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


# ---------------------------------------------------------------- cross-validation

def test_leave_one_person_out_covers_every_person(result):
    r, _ = result
    cv = r["metrics"]["cv"]
    assert len(cv["folds"]) == 6                       # demo data has 6 people
    assert {"accuracy_mean", "accuracy_std", "f1_mean", "balanced_accuracy_mean"} <= set(cv["model"])
    assert "baseline" in cv


def test_cv_is_skipped_without_the_setting_or_with_too_few_people():
    df = train.prepare(train.demo_data(n_people=6), cfg())
    assert train.cross_validate(df, cfg(cv=None)) is None                # cv not requested
    two = train.prepare(train.demo_data(n_people=2), cfg())
    assert train.cross_validate(two, cfg(cv="leave_one_group_out")) is None


def test_cv_per_target_covers_every_frame_once(result):
    cv = result[0]["metrics"]["cv"]
    total = sum(f["n"] for f in cv["folds"])
    assert sum(r["n"] for r in cv["per_target"]) == total               # each frame once, across all folds
    assert sum(r["n"] for r in cv["per_person_target"]) == total
    assert {"person", "target", "model_accuracy", "baseline_accuracy"} <= set(cv["per_person_target"][0])


# ---------------------------------------------------------------- features, data and models

def test_abs_features_are_added_before_training():
    df = train.prepare(train.demo_data(), cfg(abs_features=["gaze_yaw_err"],
                                              features=["gaze_yaw_err", "abs_gaze_yaw_err"]))
    assert (df["abs_gaze_yaw_err"] == df["gaze_yaw_err"].abs()).all()


def test_abs_features_let_logistic_regression_beat_the_rule(result):
    cv = result[0]["metrics"]["cv"]
    assert cv["model"]["f1_mean"] > cv["baseline"]["f1_mean"]


def test_baseline_rule_columns_with_nan_are_dropped_for_both():
    c = cfg(features=["yaw", "pitch"])               # rule columns no longer among the features
    df = train.demo_data()
    df.loc[:9, "gaze_yaw_err"] = float("nan")
    assert len(train.prepare(df, c)) == len(df) - 10


def test_mlp_option_trains(tmp_path):
    c = cfg(model={"type": "mlp", "params": {"hidden_layer_sizes": [16], "max_iter": 500}})
    r = train.run(c, "demo", str(tmp_path / "o"), use_wandb="off", workdir=tmp_path / "w")
    assert r["metrics"]["model"]["accuracy"] > 0.8


# ---------------------------------------------------------------- balancing people

def test_balance_people_gives_each_person_equal_total_weight():
    df = pd.DataFrame({"person": ["a"] * 90 + ["b"] * 10})
    w = train.person_weights(df, {"group": "person", "balance_people": True})
    assert abs(w[:90].sum() - w[90:].sum()) < 1e-9      # equal per person
    assert abs(w.sum() - len(df)) < 1e-9                # same total as unweighted
    assert train.person_weights(df, {"group": "person"}) is None


@pytest.mark.parametrize("model", ["logistic_regression", "random_forest", "mlp"])
def test_balanced_run_trains_for_every_model_type(tmp_path, model):
    c = cfg(cv="leave_one_group_out", balance_people=True,
            model={"type": model, "params": {} if model == "random_forest" else {"max_iter": 300}})
    out = train.run(c, "demo", str(tmp_path / model), use_wandb="off", workdir=tmp_path / "w")
    assert out["metrics"]["cv"]["model"]["balanced_accuracy_mean"] > 0.9


def test_person_target_balance_weights_people_classes_and_targets_equally():
    df = pd.DataFrame({
        "person": ["a"] * 110 + ["b"] * 30,
        "target": ["camera"] * 10 + ["screen_script"] * 90 + ["top_left"] * 10
                  + ["camera"] * 10 + ["screen_script"] * 10 + ["top_left"] * 10,
        "on_camera_label": [1] * 10 + [0] * 100 + [1] * 10 + [0] * 20,
    })
    w = pd.Series(train.person_weights(df, {"group": "person", "label": "on_camera_label",
                                            "balance": "person_target"}), index=df.index)
    by = lambda mask: w[mask].sum()
    a, b = df["person"] == "a", df["person"] == "b"
    assert abs(by(a) - by(b)) < 1e-9                                         # people equal
    assert abs(by(a & (df.on_camera_label == 1)) - by(a & (df.on_camera_label == 0))) < 1e-9  # classes equal
    assert abs(by(a & (df.target == "screen_script")) - by(a & (df.target == "top_left"))) < 1e-9  # long = short
    assert abs(w.sum() - len(df)) < 1e-9


def test_person_target_balance_switches_off_class_weight(tmp_path):
    c = cfg(cv="leave_one_group_out", balance="person_target",
            model={"type": "logistic_regression", "params": {"class_weight": "balanced", "max_iter": 500}})
    df = train.prepare(train.demo_data(), c)
    assert train.fit_model(c, df).steps[-1][1].class_weight is None
    out = train.run(c, "demo", str(tmp_path / "o"), use_wandb="off", workdir=tmp_path / "w")
    assert out["metrics"]["cv"]["model"]["balanced_accuracy_mean"] > 0.9


def test_balance_people_true_still_means_person():
    assert train.balance_mode({"balance_people": True}) == "person"
    with pytest.raises(SystemExit):
        train.balance_mode({"balance": "everyone"})
