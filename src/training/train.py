"""Train a small tabular classifier, compare it with a rule-based baseline, log to W&B.

One script for every training run in this project, driven by a YAML config
(configs/gaze.yaml is the gaze classifier). It runs the same way on a laptop and
as a Vertex AI custom job:

    uv run python train.py --config configs/demo.yaml            # synthetic data, no cloud
    uv run python train.py --config configs/gaze.yaml \\
        --data gs://BUCKET/training/gaze/gaze_frames.csv \\
        --output-dir gs://BUCKET/training/gaze/runs/manual-1

What a run produces (in --output-dir, local or gs://):
    model.joblib     the fitted scikit-learn pipeline
    metrics.json     model and baseline metrics on the held-out test set: overall,
                     confusion matrices, per person, per target, and (cv:
                     leave_one_group_out) the same comparison across every held-out person,
                     including per target and per person x target over all folds, and
                     look-away events (sustained looking away, as feedback would use it)
    errors.csv       the model's most confident mistakes on the test set, to look up in the video
    run_info.json    resolved config, data hash, row counts, git commit, versions

W&B: logged when WANDB_API_KEY is set, or WANDB_SECRET names a Secret Manager
secret holding it (used on Vertex AI, so the key never sits in the job config).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import yaml
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (accuracy_score, balanced_accuracy_score, confusion_matrix, f1_score, precision_score, recall_score,
                             roc_auc_score)
from sklearn.model_selection import GroupShuffleSplit, LeaveOneGroupOut, train_test_split
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

MODELS = {"logistic_regression": LogisticRegression, "random_forest": RandomForestClassifier,
          "mlp": MLPClassifier}


# ---------------------------------------------------------------- cloud storage

def _split_gs(uri: str) -> tuple[str, str]:
    bucket, _, blob = uri[len("gs://"):].partition("/")
    return bucket, blob


def fetch(uri: str, workdir: Path) -> Path:
    """Local path as-is; gs:// is downloaded into workdir first."""
    if not uri.startswith("gs://"):
        return Path(uri)
    from google.cloud import storage

    bucket, blob = _split_gs(uri)
    dest = workdir / Path(blob).name
    storage.Client().bucket(bucket).blob(blob).download_to_filename(str(dest))
    return dest


def publish(local_dir: Path, uri: str) -> None:
    """Copy every file in local_dir to uri (a folder: local path or gs://)."""
    if not uri.startswith("gs://"):
        dest = Path(uri)
        dest.mkdir(parents=True, exist_ok=True)
        for f in local_dir.iterdir():
            shutil.copy2(f, dest / f.name)
        return
    from google.cloud import storage

    bucket_name, prefix = _split_gs(uri)
    bucket = storage.Client().bucket(bucket_name)
    for f in local_dir.iterdir():
        bucket.blob(f"{prefix.rstrip('/')}/{f.name}").upload_from_filename(str(f))


# ---------------------------------------------------------------- data

def load_table(path: Path) -> pd.DataFrame:
    return pd.read_parquet(path) if path.suffix == ".parquet" else pd.read_csv(path)


def sha256_short(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:12]


def demo_data(n_people: int = 6, frames_per_person: int = 400, seed: int = 0) -> pd.DataFrame:
    """Synthetic gaze-like frames, to prove the training path before real data exists."""
    rng = np.random.default_rng(seed)
    rows = []
    for p in range(n_people):
        bias_yaw, bias_pitch = rng.normal(0, 4, 2)          # each person's camera offset
        for i in range(frames_per_person):
            looking = rng.random() < 0.5
            target = "camera" if looking else str(rng.choice(["top_left", "top_right", "desk_note"]))
            yaw_err = rng.normal(bias_yaw, 5) if looking else rng.choice([-1, 1]) * rng.uniform(15, 40)
            pitch_err = rng.normal(bias_pitch, 6) if looking else rng.normal(-20, 10)
            rows.append(dict(person=f"p{p}", gaze_yaw_err=yaw_err, gaze_pitch_err=pitch_err,
                             yaw=yaw_err * 0.6 + rng.normal(0, 3), pitch=pitch_err * 0.5 + rng.normal(0, 3),
                             eye_yaw=yaw_err * 0.4, eye_pitch=pitch_err * 0.5,
                             face_cx=rng.uniform(0.35, 0.65), face_cy=rng.uniform(0.3, 0.6),
                             usable=True, target=target, clip=f"p{p}_1", t_s=round(i / 10, 1),
                             on_camera_label=int(looking)))
    return pd.DataFrame(rows)


def prepare(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    for col, value in (cfg.get("filter") or {}).items():
        df = df[df[col] == value]
    # abs_<col> for each listed column: "on camera" is a band around 0 in either direction,
    # which a linear model can't express from signed angles alone.
    df = df.assign(**{f"abs_{c}": df[c].abs() for c in (cfg.get("abs_features") or []) if c in df.columns})
    # Baseline columns too, so model and rule are scored on exactly the same frames
    # (a NaN in a rule column would otherwise count as "off camera" for the rule).
    rule_cols = list(((cfg.get("baseline") or {}).get("rules") or {}))
    needed = list(dict.fromkeys(list(cfg["features"]) + rule_cols + [cfg["label"]]))
    missing = [c for c in needed if c not in df.columns]
    if missing:
        raise SystemExit(f"columns missing from the data: {missing}")
    return df.dropna(subset=needed).reset_index(drop=True)


def split(df: pd.DataFrame, cfg: dict) -> tuple[pd.DataFrame, pd.DataFrame, str]:
    """Hold out whole people when a group column exists (frames of one person are near-duplicates)."""
    seed, test_size, group = cfg.get("seed", 42), cfg.get("test_size", 0.25), cfg.get("group")
    if group and group in df.columns and df[group].nunique() >= 2:
        if cfg.get("test_groups"):
            test_mask = df[group].isin(cfg["test_groups"])
            return df[~test_mask], df[test_mask], f"held-out {group}: {sorted(cfg['test_groups'])}"
        gss = GroupShuffleSplit(n_splits=1, test_size=test_size, random_state=seed)
        train_idx, test_idx = next(gss.split(df, groups=df[group]))
        held = sorted(df.iloc[test_idx][group].unique().tolist())
        return df.iloc[train_idx], df.iloc[test_idx], f"held-out {group}: {held}"
    train, test = train_test_split(df, test_size=test_size, random_state=seed,
                                   stratify=df[cfg["label"]])
    return train, test, "random frame split (no group column)"


# ---------------------------------------------------------------- model + metrics

def build_model(cfg: dict):
    spec = cfg.get("model", {"type": "logistic_regression"})
    cls = MODELS.get(spec["type"])
    if cls is None:
        raise SystemExit(f"unknown model type {spec['type']!r}; choose from {sorted(MODELS)}")
    params = {"random_state": cfg.get("seed", 42), **(spec.get("params") or {})}
    return make_pipeline(StandardScaler(), cls(**params))


def balance_mode(cfg: dict) -> str | None:
    """'person', 'person_target' or None. balance_people: true is the older spelling of 'person'."""
    mode = cfg.get("balance") or ("person" if cfg.get("balance_people") else None)
    if mode not in (None, "person", "person_target"):
        raise SystemExit(f"balance must be 'person' or 'person_target', got {mode!r}")
    return mode


def person_weights(df: pd.DataFrame, cfg: dict) -> np.ndarray | None:
    """Per-frame training weights, scaled so they sum to the number of frames.

    balance: person         every person gets the same total weight, however many frames they
                            recorded (each frame of a person with n frames: N / (P * n)).
    balance: person_target  every person gets the same total weight; within a person, on-camera
                            and off-camera frames get half each; within each half, every scripted
                            target gets an equal share. So one long look (a 100 s reading stretch)
                            counts as much as one short look at a corner. A person with only one
                            class (e.g. no camera frames left after calibration) puts all of their
                            weight on it.
    Without balancing (or without a group column), every frame counts the same.
    """
    mode, group, label = balance_mode(cfg), cfg.get("group"), cfg.get("label")
    if not mode or not group or group not in df.columns:
        return None
    if mode == "person":
        counts = df[group].map(df[group].value_counts()).to_numpy(dtype=float)
        return len(df) / (df[group].nunique() * counts)
    if "target" not in df.columns:
        raise SystemExit("balance: person_target needs a 'target' column in the data")
    w = pd.Series(0.0, index=df.index)
    for _, person in df.groupby(group):
        classes = person.groupby(label)
        for _, cls in classes:
            targets = cls.groupby("target")
            for _, cell in targets:
                w[cell.index] = 1.0 / (len(classes) * len(targets) * len(cell))
    w = w.to_numpy()
    return w * len(df) / w.sum()


def fit_model(cfg: dict, train: pd.DataFrame):
    """Build the pipeline and fit it, passing per-frame weights to the classifier if asked."""
    model = build_model(cfg)
    weights = person_weights(train, cfg)
    step = model.steps[-1][0]
    if balance_mode(cfg) == "person_target" and "class_weight" in model.steps[-1][1].get_params():
        # the weights already balance the classes per person; scikit-learn's class_weight would be
        # computed from raw frame counts and tilt the model back towards the rarer class
        model.set_params(**{f"{step}__class_weight": None})
    extra = {f"{step}__sample_weight": weights} if weights is not None else {}
    return model.fit(train[list(cfg["features"])], train[cfg["label"]], **extra)


def score(y_true, y_pred, y_prob=None) -> dict:
    m = {
        "accuracy": accuracy_score(y_true, y_pred),
        # mean of on-camera recall and off-camera recall: unlike accuracy and F1, not dominated by
        # whichever class (e.g. long stretches of reading) makes up most of the frames
        "balanced_accuracy": balanced_accuracy_score(y_true, y_pred) if len(set(y_true)) == 2 else float("nan"),
        "precision": precision_score(y_true, y_pred, zero_division=0),
        "recall": recall_score(y_true, y_pred, zero_division=0),
        "f1": f1_score(y_true, y_pred, zero_division=0),
    }
    if y_prob is not None and len(set(y_true)) == 2:
        m["roc_auc"] = roc_auc_score(y_true, y_prob)
    return {k: round(float(v), 4) for k, v in m.items()}


def confusion(y_true, y_pred) -> dict:
    """Counts with "positive" = on camera: tp, fp (said on camera, wasn't), fn, tn."""
    tn, fp, fn, tp = confusion_matrix(y_true, y_pred, labels=[0, 1]).ravel()
    return {"tp": int(tp), "fp": int(fp), "fn": int(fn), "tn": int(tn)}


def breakdown(test: pd.DataFrame, label: str, y_pred, base, by: str | list[str]) -> list[dict]:
    """Model vs baseline for each value of `by` (a person, a scripted target, or both)."""
    cols = [by] if isinstance(by, str) else list(by)
    if any(c not in test.columns for c in cols):
        return []
    rows = []
    y_pred = np.asarray(y_pred)
    for value, idx in test.groupby(cols if len(cols) > 1 else cols[0]).indices.items():
        y = test[label].to_numpy()[idx]
        keys = dict(zip(cols, value if isinstance(value, tuple) else (value,)))
        row = {**keys, "n": len(idx), "share_on_camera": round(float(y.mean()), 3),
               "model_accuracy": round(float(accuracy_score(y, y_pred[idx])), 4)}
        if base is not None:
            row["baseline_accuracy"] = round(float(accuracy_score(y, base[idx])), 4)
        if len(set(y)) == 2:  # F1 only means something when both classes are present
            row["model_f1"] = round(float(f1_score(y, y_pred[idx], zero_division=0)), 4)
            if base is not None:
                row["baseline_f1"] = round(float(f1_score(y, base[idx], zero_division=0)), 4)
        rows.append(row)
    return rows


def top_errors(test: pd.DataFrame, cfg: dict, y_pred, y_prob, n: int = 25) -> pd.DataFrame:
    """The model's most confident mistakes, with enough context to find the frame in the video."""
    label = cfg["label"]
    wrong = test.assign(predicted=y_pred, prob_on_camera=np.round(y_prob, 3))
    wrong = wrong[wrong["predicted"] != wrong[label]]
    wrong = wrong.assign(confidence=(wrong["prob_on_camera"] - 0.5).abs()).sort_values("confidence", ascending=False)
    context = [c for c in ("person", "clip", "t_s", "t_ms", "target") if c in wrong.columns]
    cols = context + [label, "predicted", "prob_on_camera"] + list(cfg["features"])
    return wrong[list(dict.fromkeys(cols))].head(n)


def baseline_predict(df: pd.DataFrame, cfg: dict):
    """The rule the model is trying to beat, e.g. |gaze_yaw_err| <= 12 and |gaze_pitch_err| <= 15."""
    spec = cfg.get("baseline")
    if not spec:
        return None
    if spec.get("type") != "threshold":
        raise SystemExit("only baseline type 'threshold' is supported")
    ok = np.ones(len(df), dtype=bool)
    for col, limit in spec["rules"].items():
        ok &= np.abs(df[col].to_numpy(dtype=float)) <= float(limit)
    return ok.astype(int)


def versions() -> dict:
    out = {"python": platform.python_version()}
    for pkg in ("scikit-learn", "pandas", "numpy", "wandb"):
        try:
            out[pkg] = metadata.version(pkg)
        except metadata.PackageNotFoundError:
            out[pkg] = None
    return out


# ---------------------------------------------------------------- look-away events

EVENT_DEFAULTS = {"min_s": 2.0, "smooth_s": 0.5, "max_frame_gap_s": 1.0}


def find_events(t: np.ndarray, off: np.ndarray, min_s: float, smooth_s: float,
                max_frame_gap_s: float) -> list[tuple[float, float]]:
    """Sustained looking away: stretches judged 'off camera' lasting at least min_s seconds.

    Frames must be sorted by time. Each frame is first smoothed by majority vote over the frames
    within smooth_s / 2 either side, so a single misread frame neither splits a real look-away
    nor, scattered through eye contact, adds up to a fake one. Consecutive smoothed off-camera
    frames form one stretch unless more than max_frame_gap_s apart (dropped frames). Brief glances
    (stretches shorter than min_s) are deliberately not events: looking away while thinking is
    normal, and feedback should never be about it.
    """
    t, off = np.asarray(t, dtype=float), np.asarray(off, dtype=float)
    if len(t) == 0:
        return []
    half = smooth_s / 2
    lo, hi = np.searchsorted(t, t - half, "left"), np.searchsorted(t, t + half, "right")
    csum = np.concatenate([[0.0], np.cumsum(off)])
    smoothed = (csum[hi] - csum[lo]) / (hi - lo) > 0.5
    frame_dt = float(np.median(np.diff(t))) if len(t) > 1 else 0.1
    runs: list[list[float]] = []
    for ti, is_off in zip(t, smoothed):
        if not is_off:
            if runs and runs[-1][2]:
                runs[-1][2] = False                 # an on-camera frame closes the current stretch
            continue
        if runs and runs[-1][2] and ti - runs[-1][1] <= max_frame_gap_s:
            runs[-1][1] = ti
        else:
            runs.append([ti, ti, True])
    return [(a, b) for a, b, _ in runs if (b - a + frame_dt) >= min_s]


def look_table(frames: pd.DataFrame, pred: np.ndarray, label: str, group: str, o: dict) -> pd.DataFrame:
    """One row per labelled look: who, target, true label, duration and number of events in it."""
    df = frames.assign(_off=(np.asarray(pred) == 0))
    rows = []
    for (_, _), seg in df.sort_values("t_s").groupby(["clip", "look"]):
        t = seg["t_s"].to_numpy(dtype=float)
        dt = float(np.median(np.diff(t))) if len(t) > 1 else 0.1
        events = find_events(t, seg["_off"].to_numpy(), o["min_s"], o["smooth_s"], o["max_frame_gap_s"])
        rows.append({group: seg[group].iloc[0], "target": seg["target"].iloc[0],
                     "on_camera": int(seg[label].iloc[0]), "duration_s": t[-1] - t[0] + dt,
                     "events": len(events)})
    return pd.DataFrame(rows)


def event_summary(looks: pd.DataFrame, min_s: float) -> dict:
    """recall, precision and false flags per minute of eye contact over a set of looks."""
    off = looks[(looks["on_camera"] == 0) & (looks["duration_s"] >= min_s)]
    cam = looks[looks["on_camera"] == 1]
    true_ev, false_ev = int(looks.loc[looks["on_camera"] == 0, "events"].sum()), int(cam["events"].sum())
    cam_min = cam["duration_s"].sum() / 60
    return {"off_looks": len(off), "caught": int((off["events"] > 0).sum()),
            "recall": round(float((off["events"] > 0).mean()), 3) if len(off) else None,
            "camera_minutes": round(float(cam_min), 2), "false_flags": false_ev,
            "false_flags_per_min": round(false_ev / cam_min, 2) if cam_min > 0 else None,
            "precision": round(true_ev / (true_ev + false_ev), 3) if (true_ev + false_ev) else None}


def event_eval(frames: pd.DataFrame, pred: np.ndarray, label: str, group: str, opts: dict) -> dict | None:
    """Evaluate predictions the way feedback would use them: as sustained look-away events.

    Each labelled look is scored separately (frames between looks were dropped when the table was
    built). An off-camera look counts as caught if at least one event falls inside it; any event
    inside a camera look is a false flag, the mistake users would see as "you looked away" when
    they didn't.

      recall              share of off-camera looks (at least min_s long) that were flagged
      precision           share of events that fell in real off-camera looks
      false_flags_per_min false events per minute of real eye contact
    """
    if not {"clip", "look", "t_s", "target"} <= set(frames.columns):
        return None
    o = {**EVENT_DEFAULTS, **(opts or {})}
    looks = look_table(frames, pred, label, group, o)
    per_target = [{"target": tgt, "looks": len(g), "flagged_share": round(float((g["events"] > 0).mean()), 3)}
                  for tgt, g in looks.groupby("target")]
    per_person = [{group: p, **event_summary(g, o["min_s"])} for p, g in looks.groupby(group)]
    return {"settings": o, **event_summary(looks, o["min_s"]), "per_target": per_target, "per_person": per_person}


# ---------------------------------------------------------------- operating point

OPERATING_DEFAULTS = {"max_false_flags_per_min": 0.2,
                      "thresholds": [0.5, 0.4, 0.3, 0.2, 0.15, 0.1, 0.05],
                      "min_s": [2.0, 3.0, 4.0]}


def sweep_operating_points(frames: pd.DataFrame, prob_on: np.ndarray, base: np.ndarray | None,
                           label: str, group: str, cfg: dict) -> dict | None:
    """How recall and false flags trade off as the decision settings change.

    A frame is called 'looking away' when the model's probability of eye contact is below the
    threshold (0.5 is the default decision). Lower thresholds need more confidence before calling
    a look-away, so fewer false flags and fewer catches. Each threshold is combined with each
    minimum event length.

    The chosen setting is the one with the best recall whose false flags per minute stay within
    max_false_flags_per_min. Picking it on the same predictions it's reported on would flatter it,
    so 'held_out_choice' also picks it separately for each person using only the OTHER people's
    looks, applies it to that person, and adds up the results: an honest estimate of how the
    choice would do on someone new.
    """
    if not {"clip", "look", "t_s", "target"} <= set(frames.columns):
        return None
    op = {**OPERATING_DEFAULTS, **(cfg.get("operating") or {})}
    ev = {**EVENT_DEFAULTS, **(cfg.get("events") or {})}
    limit = op["max_false_flags_per_min"]
    tables = {}
    for thr in op["thresholds"]:
        pred = (np.asarray(prob_on) >= thr).astype(int)
        for min_s in op["min_s"]:
            tables[(thr, min_s)] = look_table(frames, pred, label, group, {**ev, "min_s": min_s})

    def best(looks_by_setting: dict) -> tuple | None:
        ok = []
        for key, looks in looks_by_setting.items():
            sm = event_summary(looks, key[1])
            if sm["false_flags_per_min"] is not None and sm["false_flags_per_min"] <= limit and sm["recall"] is not None:
                ok.append((sm["recall"], key[0], -key[1], key))     # best recall; ties: higher threshold, shorter min
        return max(ok)[3] if ok else None

    rows = [{"threshold": k[0], "min_s": k[1], **event_summary(v, k[1])} for k, v in tables.items()]
    chosen = best(tables)
    result = {"max_false_flags_per_min": limit, "sweep": rows,
              "chosen": None if chosen is None else {"threshold": chosen[0], "min_s": chosen[1],
                                                     **event_summary(tables[chosen], chosen[1])}}
    # honest estimate: choose for each person on the others, apply to that person
    per_person, picked = [], []
    for person in sorted(frames[group].unique()):
        others = {k: v[v[group] != person] for k, v in tables.items()}
        key = best(others)
        if key is None:
            per_person.append({group: person, "threshold": None, "min_s": None})
            continue
        mine = tables[key][tables[key][group] == person]
        picked.append(mine.assign(_min_s=key[1]))
        per_person.append({group: person, "threshold": key[0], "min_s": key[1], **event_summary(mine, key[1])})
    if picked:
        allp = pd.concat(picked, ignore_index=True)
        off = allp[(allp["on_camera"] == 0) & (allp["duration_s"] >= allp["_min_s"])]
        cam = allp[allp["on_camera"] == 1]
        cam_min = cam["duration_s"].sum() / 60
        result["held_out_choice"] = {
            "recall": round(float((off["events"] > 0).mean()), 3) if len(off) else None,
            "false_flags": int(cam["events"].sum()),
            "false_flags_per_min": round(int(cam["events"].sum()) / cam_min, 2) if cam_min > 0 else None,
            # recall and false flags above only cover people a setting could be chosen for
            "people_with_setting": len(picked), "people_total": len(per_person),
            "per_person": per_person}
    elif per_person:
        result["held_out_choice"] = {"recall": None, "false_flags": None, "false_flags_per_min": None,
                                     "people_with_setting": 0, "people_total": len(per_person),
                                     "per_person": per_person}
    if base is not None:
        result["rule"] = [{"min_s": m, **event_summary(look_table(frames, base, label, group, {**ev, "min_s": m}), m)}
                          for m in op["min_s"]]
    return result


def cross_validate(df: pd.DataFrame, cfg: dict) -> dict | None:
    """Leave-one-person-out: hold out each person in turn. With few people a single split is noisy."""
    group, label, features = cfg.get("group"), cfg["label"], list(cfg["features"])
    if cfg.get("cv") != "leave_one_group_out" or not group or df[group].nunique() < 3:
        return None
    folds, held_out, oof_model, oof_base, oof_prob = [], [], [], [], []
    for train_idx, test_idx in LeaveOneGroupOut().split(df, groups=df[group]):
        train, test = df.iloc[train_idx], df.iloc[test_idx]
        if train[label].nunique() < 2:
            continue
        model = fit_model(cfg, train)
        pred = model.predict(test[features])
        prob = model.predict_proba(test[features])[:, list(model.classes_).index(1)]
        fold = {group: str(test[group].iloc[0]), "n": len(test), "model": score(test[label], pred)}
        base = baseline_predict(test, cfg)
        if base is not None:
            fold["baseline"] = score(test[label], base)
            oof_base.append(base)
        folds.append(fold)
        held_out.append(test)
        oof_model.append(pred)
        oof_prob.append(prob)

    def summarize(key: str) -> dict:
        out = {}
        for metric in ("accuracy", "balanced_accuracy", "precision", "recall", "f1"):
            vals = [f[key][metric] for f in folds if key in f and not np.isnan(f[key][metric])]
            if vals:
                out[f"{metric}_mean"] = round(float(np.mean(vals)), 4)
                out[f"{metric}_std"] = round(float(np.std(vals)), 4)
        return out

    result = {"folds": folds, "model": summarize("model")}
    if any("baseline" in f for f in folds):
        result["baseline"] = summarize("baseline")
    # Every frame predicted once, by a model that never saw that person ("out-of-fold"):
    # per-target results over all people, and per person and target.
    if held_out and "target" in df.columns:
        oof = pd.concat(held_out, ignore_index=True)
        pred = np.concatenate(oof_model)
        base = np.concatenate(oof_base) if len(oof_base) == len(held_out) else None
        result["per_target"] = breakdown(oof, label, pred, base, "target")
        result["per_person_target"] = breakdown(oof, label, pred, base, [group, "target"])
        events = {"model": event_eval(oof, pred, label, group, cfg.get("events"))}
        if base is not None:
            events["baseline"] = event_eval(oof, base, label, group, cfg.get("events"))
        if events["model"] is not None:
            result["events"] = events
            result["operating_point"] = sweep_operating_points(oof, np.concatenate(oof_prob), base,
                                                               label, group, cfg)
    return result


def git_commit() -> str | None:
    """GIT_COMMIT (baked into the training image at build time), else ask git (local runs)."""
    if os.environ.get("GIT_COMMIT"):
        return os.environ["GIT_COMMIT"]
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,
                                timeout=5, cwd=Path(__file__).parent).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True,
                               timeout=5, cwd=Path(__file__).parent).stdout.strip()
        return f"{commit}-dirty" if commit and dirty else (commit or None)
    except (OSError, subprocess.SubprocessError):
        return None


# ---------------------------------------------------------------- W&B

def wandb_key_available() -> bool:
    """WANDB_API_KEY directly, or fetched from Secret Manager when WANDB_SECRET is set."""
    if os.environ.get("WANDB_API_KEY") or os.environ.get("WANDB_MODE") == "offline":
        return True
    secret = os.environ.get("WANDB_SECRET")
    if not secret:
        return False
    from google.cloud import secretmanager

    payload = secretmanager.SecretManagerServiceClient().access_secret_version(name=secret).payload
    os.environ["WANDB_API_KEY"] = payload.data.decode("utf-8").strip()
    return True


def log_to_wandb(cfg: dict, info: dict, metrics: dict, model_dir: Path) -> str | None:
    import wandb

    wb = cfg.get("wandb") or {}
    run = wandb.init(project=wb.get("project", "grc-training"), entity=os.environ.get("WANDB_ENTITY") or None,
                     name=info["run_name"], job_type="train", tags=wb.get("tags", []),
                     config={**cfg, "data_sha256": info["data_sha256"], "n_train": info["n_train"],
                             "n_test": info["n_test"], "split": info["split"],
                             "git_commit": info["git_commit"], "versions": info["versions"]})
    run.summary.update({f"model/{k}": v for k, v in metrics["model"].items()})
    if metrics.get("baseline"):
        run.summary.update({f"baseline/{k}": v for k, v in metrics["baseline"].items()})
    cv = metrics.get("cv") or {}
    for who, ev in ((cv.get("events") or {}).items()):
        if ev:
            run.summary.update({f"events_{who}/{k}": v for k, v in ev.items()
                                if k in ("recall", "precision", "false_flags_per_min")})
    opp = cv.get("operating_point") or {}
    if opp.get("chosen"):
        run.summary.update({f"operating/{k}": v for k, v in opp["chosen"].items()
                            if k in ("threshold", "min_s", "recall", "false_flags_per_min", "precision")})
    if opp.get("held_out_choice"):
        run.summary.update({f"operating_held_out/{k}": v for k, v in opp["held_out_choice"].items()
                            if k in ("recall", "false_flags_per_min")})
    for who in ("model", "baseline"):
        run.summary.update({f"cv_{who}/{k}": v for k, v in (cv.get(who) or {}).items()})

    def table(rows: list[dict]):
        cols = list(dict.fromkeys(k for r in rows for k in r))
        return wandb.Table(columns=cols, data=[[r.get(c) for c in cols] for r in rows])

    cm_rows = [{"who": who, **cm} for who, cm in (metrics.get("confusion") or {}).items()]
    tables = {"confusion": cm_rows, "per_person": metrics.get("per_person"),
              "per_target": metrics.get("per_target"),
              "cv_per_target": cv.get("per_target"), "cv_per_person_target": cv.get("per_person_target"),
              "operating_sweep": opp.get("sweep"),
              "events_per_target": [{"who": w, **r} for w, ev in (cv.get("events") or {}).items() if ev
                                    for r in ev["per_target"]],
              "events_per_person": [{"who": w, **r} for w, ev in (cv.get("events") or {}).items() if ev
                                    for r in ev["per_person"]],
              "cv_folds": [{"person": f.get(cfg.get("group")), "n": f["n"],
                            **{f"model_{k}": v for k, v in f["model"].items()},
                            **{f"baseline_{k}": v for k, v in (f.get("baseline") or {}).items()}}
                           for f in cv.get("folds", [])]}
    run.log({name: table(rows) for name, rows in tables.items() if rows})
    errors_csv = model_dir / "errors.csv"
    if errors_csv.exists() and errors_csv.stat().st_size:
        run.log({"top_errors": wandb.Table(dataframe=pd.read_csv(errors_csv))})

    artifact = wandb.Artifact(name=cfg.get("name", "model").replace(" ", "-"), type="model")
    for f in ("model.joblib", "metrics.json", "run_info.json", "errors.csv"):
        if (model_dir / f).exists():
            artifact.add_file(str(model_dir / f))
    run.log_artifact(artifact)
    url = getattr(run, "url", None)
    run.finish()
    return url


# ---------------------------------------------------------------- main

def run(cfg: dict, data_uri: str, output_uri: str, use_wandb: str = "auto", workdir: Path | None = None) -> dict:
    workdir = workdir or Path(tempfile.mkdtemp())
    workdir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    run_name = f"{cfg.get('name', 'model')}-{stamp}"

    if data_uri == "demo":
        data_path = workdir / "demo.csv"
        demo_data(seed=cfg.get("seed", 42)).to_csv(data_path, index=False)
    else:
        data_path = fetch(data_uri, workdir)
    df = prepare(load_table(data_path), cfg)
    train, test, split_desc = split(df, cfg)
    if train[cfg["label"]].nunique() < 2:
        raise SystemExit("the training split has only one class; record more varied data")

    features, label = list(cfg["features"]), cfg["label"]
    model = fit_model(cfg, train)
    y_prob = model.predict_proba(test[features])[:, 1]
    y_pred = model.predict(test[features])
    metrics = {"model": score(test[label], y_pred, y_prob)}
    base = baseline_predict(test, cfg)
    if base is not None:
        metrics["baseline"] = score(test[label], base)
    metrics["confusion"] = {"model": confusion(test[label], y_pred)}
    if base is not None:
        metrics["confusion"]["baseline"] = confusion(test[label], base)
    metrics["per_person"] = breakdown(test, label, y_pred, base, cfg.get("group") or "person")
    metrics["per_target"] = breakdown(test, label, y_pred, base, "target")
    cv = cross_validate(df, cfg)
    if cv:
        metrics["cv"] = cv

    info = {"run_name": run_name, "data": data_uri, "data_sha256": sha256_short(data_path),
            "n_rows": len(df), "n_train": len(train), "n_test": len(test), "split": split_desc,
            "class_balance": round(float(df[label].mean()), 3),
            "git_commit": git_commit(), "versions": versions(), "config": cfg,
            "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}

    out = workdir / "out"
    out.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, out / "model.joblib")
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2, default=str))
    top_errors(test, cfg, y_pred, y_prob).to_csv(out / "errors.csv", index=False)
    (out / "run_info.json").write_text(json.dumps(info, indent=2, default=str))

    # Save first: the model and metrics must survive even if W&B is down or the key is missing.
    publish(out, output_uri)
    url, wandb_error = None, None
    if use_wandb != "off":
        try:
            if use_wandb == "on" or wandb_key_available():
                url = log_to_wandb(cfg, info, metrics, out)
        except Exception as exc:  # W&B or Secret Manager unavailable: warn, don't lose the run
            wandb_error = f"{type(exc).__name__}: {exc}"
            print(f"WARNING: W&B logging failed, results were still saved to {output_uri}: {wandb_error}",
                  file=sys.stderr)

    summary = {k: metrics[k] for k in ("model", "baseline", "confusion") if k in metrics}
    if cv:
        summary["cv"] = {k: cv[k] for k in ("model", "baseline") if k in cv}
    print(json.dumps({"run": run_name, "split": split_desc, **summary, "wandb": url,
                      "output": output_uri}, indent=2))
    return {"metrics": metrics, "info": info, "wandb_url": url, "wandb_error": wandb_error}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, required=True)
    ap.add_argument("--data", help="override the config's data (local path, gs://, or 'demo')")
    ap.add_argument("--output-dir", help="where to save the model; default $AIP_MODEL_DIR or ./outputs/<name>")
    ap.add_argument("--wandb", choices=["auto", "on", "off"], default="auto",
                    help="auto = log when a W&B key is available")
    args = ap.parse_args(argv)

    cfg = yaml.safe_load(args.config.read_text())
    data_uri = args.data or cfg.get("data")
    if not data_uri:
        raise SystemExit("no data: set `data` in the config or pass --data")
    output_uri = (args.output_dir or os.environ.get("AIP_MODEL_DIR")
                  or str(Path("outputs") / cfg.get("name", "model")))
    run(cfg, data_uri, output_uri, args.wandb)


if __name__ == "__main__":
    main(sys.argv[1:])
