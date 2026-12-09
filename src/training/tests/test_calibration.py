"""make_gaze_table.py --calibrate: relative angles from each clip's first camera look."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import make_gaze_table as mgt  # noqa: E402


def clip(tmp_path, name, offset_yaw, looks):
    t = np.arange(0, 20000, 100)
    yaw = np.full(len(t), offset_yaw, dtype=float)
    yaw[t >= 10000] += 30.0                      # looking away in the second half
    df = pd.DataFrame({"t_ms": t, "usable": True, **{c: yaw for c in mgt.ANGLE_COLUMNS}})
    path = tmp_path / f"{name}.parquet"
    df.to_parquet(path)
    return path


LOOKS = [("camera", 0.0, 5.0, 1), ("screen_center", 5.0, 10.0, 1), ("side", 10.0, 15.0, 0), ("camera", 15.0, 20.0, 1)]


def labels(*clips):
    return pd.DataFrame([dict(clip=c, person=c.split("_")[0], start_s=s, end_s=e, target=t, on_camera=o)
                         for c in clips for t, s, e, o in LOOKS])


def test_relative_angles_remove_each_persons_offset(tmp_path):
    frames = {"a_1": clip(tmp_path, "a_1", 8.0, LOOKS), "b_1": clip(tmp_path, "b_1", -5.0, LOOKS)}
    table = mgt.build(frames, labels("a_1", "b_1"), calibrated=True)
    before = table[table["t_s"] < 10]
    assert np.allclose(before["rel_gaze_yaw_err"], 0.0)          # same for both people after calibration
    assert set(np.round(before["gaze_yaw_err"])) == {8.0, -5.0}   # raw angles still differ


def test_calibration_frames_are_dropped(tmp_path):
    table = mgt.build({"a_1": clip(tmp_path, "a_1", 3.0, LOOKS)}, labels("a_1"), calibrated=True)
    assert table["t_s"].min() >= 5.0                              # first camera look used up
    assert (table["target"] == "camera").any()                    # the final camera look is still there


def test_clip_without_camera_look_is_dropped(tmp_path):
    lab = labels("a_1", "b_1")
    lab = lab[~((lab["clip"] == "b_1") & (lab["target"] == "camera"))]
    frames = {"a_1": clip(tmp_path, "a_1", 0.0, LOOKS), "b_1": clip(tmp_path, "b_1", 0.0, LOOKS)}
    table = mgt.build(frames, lab, calibrated=True)
    assert set(table["clip"]) == {"a_1"}


def test_per_person_json_labels_load_like_csv(tmp_path):
    doc = {"person": "yide", "clips": [{"file": "yide_01_x.mp4", "segments": [
        {"start": 0.0, "end": 5.0, "target": "camera", "on_camera": True},
        {"start": 5.0, "end": 10.0, "target": "screen_script", "on_camera": False}]}]}
    path = tmp_path / "yide_gaze_labels.json"
    path.write_text(__import__("json").dumps(doc))
    labels = mgt.load_labels([path])
    assert list(labels.columns) == mgt.LABEL_COLUMNS
    assert labels["clip"].tolist() == ["yide_01_x", "yide_01_x"]      # file name without extension
    assert labels["on_camera"].tolist() == [1, 0]


def test_too_short_first_camera_look_falls_through_to_the_next(tmp_path):
    looks = [("camera", 0.0, 1.6, 1), ("side", 1.6, 10.0, 0), ("camera", 10.0, 16.0, 1), ("camera", 16.0, 20.0, 1)]
    lab = pd.DataFrame([dict(clip="a_1", person="a", start_s=s, end_s=e, target=t, on_camera=o) for t, s, e, o in looks])
    table = mgt.build({"a_1": clip(tmp_path, "a_1", 0.0, looks)}, lab, trim_s=0.75, calibrated=True)
    assert not table.empty                                   # clip kept, calibrated from the 10-16 s look
    assert not ((table["t_s"] >= 10.0) & (table["t_s"] < 16.0)).any()
    assert ((table["t_s"] >= 16.0) & (table["target"] == "camera")).any()
