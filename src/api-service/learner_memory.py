"""Evidence-linked coaching observations; never infer biography from an answer score."""
from collections import defaultdict

DIMENSIONS = ("relevance", "structure", "specificity", "individual_contribution",
              "evidence", "reflection", "concision")


def valid_scores(evaluation):
    scores = evaluation.get("scores") if isinstance(evaluation, dict) else None
    return (isinstance(scores, dict) and set(scores) == set(DIMENSIONS)
            and all(type(v) is int and 1 <= v <= 5 for v in scores.values()))


def summarize(document):
    values = defaultdict(list)
    attempts = list(document.get("attempts", {}).values())
    for attempt in attempts:
        for area, score in attempt["scores"].items():
            values[area].append((score, attempt["session_id"]))
    observations = []
    for area in DIMENSIONS:
        rows = values[area]
        if rows:
            observations.append({"dimension": area, "mean_score": round(sum(x[0] for x in rows) / len(rows), 3),
                                 "observations": len(rows), "source_sessions": [x[1] for x in rows[-5:]]})
    return {
        "attempt_count": len(attempts),
        "recurring_weaknesses": sorted([x for x in observations if x["observations"] >= 2 and x["mean_score"] <= 3],
                                       key=lambda x: x["mean_score"]),
        "consistent_strengths": sorted([x for x in observations if x["observations"] >= 2 and x["mean_score"] >= 4],
                                       key=lambda x: -x["mean_score"]),
        "recent_observations": [{k: a[k] for k in ("session_id", "question_id", "scores", "strengths",
                                                   "content_feedback", "evidence", "uncertainty", "created_at")}
                                for a in attempts[-5:]],
        "notice": "Coaching observations from practice answers, not verified personal traits or hiring predictions.",
    }


def context(document):
    """Bound prompt size; full history remains in the private document."""
    summary = summarize(document)
    return {"recurring_weaknesses": [x["dimension"] for x in summary["recurring_weaknesses"][:3]],
            "consistent_strengths": [x["dimension"] for x in summary["consistent_strengths"][:3]],
            "recent_question_ids": [x["question_id"] for x in summary["recent_observations"]]}


def public_memory(document):
    return {k: document[k] for k in ("schema_version", "revision", "updated_at", "profile")} | {
        "candidate_profile": document.get("candidate_profile"),
        "coaching_memory": summarize(document)}


def baseline_attempts(document, practice):
    """First valid answer to each original question; retries cannot rewrite the baseline."""
    first = {}
    for attempt in document["attempts"].values():
        if attempt["practice_id"] == practice["practice_id"] and attempt["question_id"] in practice["question_ids"]:
            first.setdefault(attempt["question_id"], attempt)
    return [first[qid] for qid in practice["question_ids"] if qid in first]


def weakest(attempts):
    # Python's stable min preserves the original question order for ties. No rounding before ranking.
    return min(attempts, key=lambda a: sum(a["scores"].values()))
