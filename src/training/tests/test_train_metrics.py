"""The evaluation outputs promised for MS3: confusion matrices, per-person and per-target
breakdowns, leave-one-person-out comparison, and the representative-errors file."""
import json
import sys
from pathlib import Path

import pandas as pd
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import train  # noqa: E402


def demo_cfg(tmp_path, **overrides):
    cfg = yaml.safe_load((Path(__file__).resolve().parents[1] / "configs/demo.yaml").read_text())
    cfg.update(overrides)
    return cfg


def test_demo_run_writes_all_outputs(tmp_path):
    out = tmp_path / "out"
    result = train.run(demo_cfg(tmp_path), "demo", str(out), use_wandb="off", workdir=tmp_path / "work")
    for name in ("model.joblib", "metrics.json", "run_info.json", "errors.csv"):
        assert (out / name).exists(), name
    m = json.loads((out / "metrics.json").read_text())
    assert set(m["confusion"]) == {"model", "baseline"}
    assert sum(m["confusion"]["model"].values()) == result["info"]["n_test"]
    assert len(m["per_person"]) >= 1 and all(r["n"] > 0 for r in m["per_person"])
    assert {r["target"] for r in m["per_target"]} >= {"camera"}
    assert len(m["cv"]["folds"]) == 6  # demo data has 6 people, each held out once


def test_abs_features_let_logistic_regression_beat_the_rule(tmp_path):
    m = train.run(demo_cfg(tmp_path), "demo", str(tmp_path / "out"), use_wandb="off",
                  workdir=tmp_path / "w")["metrics"]
    assert m["cv"]["model"]["f1_mean"] > m["cv"]["baseline"]["f1_mean"]


def test_baseline_rule_columns_with_nan_are_dropped_for_both(tmp_path):
    cfg = demo_cfg(tmp_path, features=["yaw", "pitch"])  # rule columns no longer in features
    df = train.demo_data()
    df.loc[:9, "gaze_yaw_err"] = float("nan")
    assert len(train.prepare(df, cfg)) == len(df) - 10


def test_errors_are_mistakes_sorted_by_confidence(tmp_path):
    out = tmp_path / "out"
    train.run(demo_cfg(tmp_path), "demo", str(out), use_wandb="off", workdir=tmp_path / "w")
    errors = pd.read_csv(out / "errors.csv")
    assert (errors["predicted"] != errors["on_camera_label"]).all()
    conf = (errors["prob_on_camera"] - 0.5).abs()
    assert conf.is_monotonic_decreasing


def test_mlp_is_available():
    cfg = {"seed": 0, "model": {"type": "mlp", "params": {"hidden_layer_sizes": [8], "max_iter": 50}}}
    assert train.build_model(cfg).steps[-1][0] == "mlpclassifier"


def test_balance_people_gives_each_person_equal_total_weight():
    df = pd.DataFrame({"person": ["a"] * 90 + ["b"] * 10})
    w = train.person_weights(df, {"group": "person", "balance_people": True})
    assert abs(w[:90].sum() - w[90:].sum()) < 1e-9      # equal per person
    assert abs(w.sum() - len(df)) < 1e-9                # same total as unweighted
    assert train.person_weights(df, {"group": "person"}) is None


def test_balanced_run_trains_for_every_model_type(tmp_path):
    for model in ("logistic_regression", "random_forest", "mlp"):
        cfg = demo_cfg(tmp_path, balance_people=True,
                       model={"type": model, "params": {"max_iter": 300} if model != "random_forest" else {}})
        out = train.run(cfg, "demo", str(tmp_path / model), use_wandb="off", workdir=tmp_path / f"w_{model}")
        assert out["metrics"]["cv"]["model"]["balanced_accuracy_mean"] > 0.9


def test_cv_per_target_covers_every_frame_once(tmp_path):
    m = train.run(demo_cfg(tmp_path), "demo", str(tmp_path / "out"), use_wandb="off",
                  workdir=tmp_path / "w")["metrics"]["cv"]
    total = sum(f["n"] for f in m["folds"])
    assert sum(r["n"] for r in m["per_target"]) == total               # each frame once, across all folds
    assert sum(r["n"] for r in m["per_person_target"]) == total
    assert {"person", "target", "model_accuracy", "baseline_accuracy"} <= set(m["per_person_target"][0])
