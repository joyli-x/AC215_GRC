"""make_gaze_labels.py: finding spoken cues the way people actually say them."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import make_gaze_labels as mgl  # noqa: E402


def words(*spoken):
    """One word every 6 s: each cue, then a 5-ish second look."""
    out, t = [], 1.0
    for w in spoken:
        for part in w.split(" "):
            out.append({"word": part, "start": t, "end": t + 0.3, "score": 0.9})
            t += 0.4
        t += 5.6
    return out


def test_two_word_and_hyphenated_and_punctuated_cues():
    cues = mgl.find_cues(words("Camera.", "top left", "Top-right,", "bottom, left", "Notes.", "done"))
    assert [c[0] for c in cues] == ["camera", "top_left", "top_right", "bottom_left", "desk_note", "END"]


def test_left_alone_is_not_a_cue_and_order_is_free():
    cues = mgl.find_cues(words("notes", "okay left", "camera"))
    assert [c[0] for c in cues] == ["desk_note", "camera"]


def test_looks_run_from_cue_end_to_next_cue_and_last_look_gets_default_hold():
    cues = mgl.find_cues(words("camera", "bottom left"))
    rows = mgl.looks_from_cues(cues, "a_1", "a")
    assert [r["target"] for r in rows] == ["camera", "bottom_left"]
    assert rows[0]["start_s"] == round(cues[0][2], 2)   # starts when "camera" ends
    assert rows[0]["end_s"] == round(cues[1][1], 2)     # ends when "bottom" starts
    assert abs(rows[1]["end_s"] - rows[1]["start_s"] - mgl.LAST_LOOK_S) < 0.01
    assert [r["on_camera"] for r in rows] == [1, 0]


def test_json_output_adds_or_replaces_a_clip(tmp_path):
    import json
    transcript = tmp_path / "t.json"
    transcript.write_text(json.dumps({"words": words("camera", "top left", "notes")}))
    out = tmp_path / "z_gaze_labels.json"
    for video in ("z_1.mp4", "z_2.mp4", "z_1.mp4"):   # z_1 twice: replaced, not duplicated
        mgl.main([str(transcript), "--video", video, "--person", "z", "--out", str(out)])
    doc = json.loads(out.read_text())
    assert doc["person"] == "z"
    assert sorted(c["file"] for c in doc["clips"]) == ["z_1.mp4", "z_2.mp4"]
    assert [s["target"] for s in doc["clips"][0]["segments"]] == ["camera", "top_left", "desk_note"]
