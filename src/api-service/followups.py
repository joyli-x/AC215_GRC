"""Result-page exercises from saved measurements and the original grader's feedback.

These are single-answer retries, separate from the tracked round's related-question API.
No second model call is needed: a suggested new question comes from the saved evaluation.
"""
from math import isfinite

from learner_memory import DIMENSIONS


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def exercises(result, summary):
    evaluation = result.get("evaluation") or {}
    graded = evaluation.get("evaluation", evaluation)
    scores = {k: v for k, v in (graded.get("scores") or {}).items()
              if k in DIMENSIONS and number(v) and 1 <= v <= 5}
    out = []

    def add(kind, area, metric, op, target, baseline, instruction):
        out.append({"kind": kind, "area": area, "instruction": instruction, "baseline": baseline,
                    "goal": {"metric": metric, "op": op, "target": target}})

    if scores:
        area = graded.get("highest_priority_weakness")
        if area not in scores:
            area = min(scores, key=scores.get)
        baseline = scores[area]
        if baseline < 5:
            add("content", area, f"content.scores.{area}", ">=", min(5, baseline + 1), baseline,
                graded.get("retry_instruction") or f"Answer again, focusing on {area.replace('_', ' ')}.")

    fillers = summary.get("filler_count")
    if number(fillers) and fillers >= 3:
        add("delivery", "fillers", "filler_count", "<", 3, fillers,
            "Replace filler words with a short, silent pause.")
    duration = summary.get("duration_s")
    if number(duration) and duration > 120:
        add("delivery", "length", "duration_s", "<", 90, duration,
            "Lead with the result, then give only the details that prove it.")
    pace = summary.get("speaking_rate_wpm")
    if number(pace) and (pace < 110 or pace > 170):
        add("delivery", "pace", "speaking_rate_wpm", "between", [120, 160], pace,
            "Aim for an even pace; breathe at the end of each sentence.")
    pauses = summary.get("long_pause_count")
    if number(pauses) and pauses >= 2:
        add("delivery", "pauses", "long_pause_count", "<=", 1, pauses,
            "Plan three beats before answering: situation, action, result.")

    # Only sustained, visible look-aways count; a missing face is not zero eye contact.
    start, end, longest = None, None, 0
    for window in (result.get("visual") or {}).get("windows", []):
        ratio, s, e = (window.get(k) for k in ("gaze_on_camera_ratio", "start", "end"))
        if (window.get("face_visible") and number(ratio) and ratio < 0.5
                and number(s) and number(e) and e > s):
            start = start if end is not None and s <= end else s
            end = e
            longest = max(longest, end - start)
        else:
            start, end = None, None
    if longest >= 6:
        add("eye_contact", "eye contact", "lookaway_s", "<=", 4, longest,
            "Glance away to think, then return to the camera for your main point.")

    picked = out[:2]
    followup = graded.get("recommended_follow_up")
    if isinstance(followup, str) and followup.strip() and scores:
        # This is free text, so it must not inherit the original bank question_id when graded.
        picked.append({"kind": "content", "area": "follow-up", "optional": True,
                       "question": {"question_id": "", "question_text": followup.strip()},
                       "instruction": "Answer the interviewer's follow-up as you would in the room."})
    return picked
