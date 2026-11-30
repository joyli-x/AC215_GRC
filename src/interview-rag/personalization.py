"""Bounded coaching memory and deterministic related-question retrieval."""
from __future__ import annotations

import math
import re

from selection import text_key

INSTRUCTIONS = {
    "relevance": "Answer the exact question first, then connect your example to its target competency.",
    "structure": "Use situation, task, your actions and result in a clear order.",
    "specificity": "Describe one concrete event, the constraints and the decisions you made.",
    "individual_contribution": "Explain your own decisions and actions separately from the team's work.",
    "evidence": "Support your result with an observable outcome; use numbers only when they are true.",
    "reflection": "Explain what you learned and how you would apply it next time.",
    "concision": "Keep the setup brief and focus on your actions and result without repeating details.",
}

DIMENSION_CUES = {
    "relevance": {"relevant", "competency", "question", "goal"},
    "structure": {"situation", "task", "action", "result", "star"},
    "specificity": {"concrete", "specific", "details", "constraints", "decisions"},
    "individual_contribution": {"own", "individual", "contribution", "actions", "decisions"},
    "evidence": {"metrics", "measurable", "outcome", "results", "evidence"},
    "reflection": {"learned", "learning", "reflection", "improve", "differently"},
    "concision": {"clear", "concise", "focused", "brief"},
}


def memory_context(value):
    """Accept only known rubric names. Free-form historical instructions never enter prompts."""
    if value is None:
        return {"recurring_weaknesses": [], "consistent_strengths": []}
    if not isinstance(value, dict):
        raise ValueError("memory_context must be an object")
    result = {}
    for key in ("recurring_weaknesses", "consistent_strengths"):
        items = value.get(key, [])
        if not isinstance(items, list) or any(not isinstance(x, str) for x in items):
            raise ValueError(f"memory_context.{key} must be a list of rubric names")
        result[key] = list(dict.fromkeys(x for x in items if x in INSTRUCTIONS))[:3]
    return result


def similar_question(bank, seed, roles, excluded, company, db_similarities=None, target_dimension=None):
    """Reuse the bank's seed vector; no new model call or synthetic question text.

    Similarity is primary; overlapping competencies and matching question type break
    near ties. Generic and target-role questions are eligible. Company alignment is
    preferred when a genuinely related company question exists, otherwise reported.
    """
    excluded = set(excluded) | {seed["question_id"]}
    excluded_text = {text_key(q) for q in bank["questions"] if q["question_id"] in excluded}
    seed_competencies = set(seed.get("competencies", []))
    vector = seed["embedding"]
    norm = math.sqrt(sum(x * x for x in vector))
    candidates = []
    for q in bank["questions"]:
        if q["question_id"] in excluded or text_key(q) in excluded_text:
            continue
        qroles = set(q.get("role_families", []))
        if roles and not (qroles & set(roles) or "generic" in qroles):
            continue
        if db_similarities is not None:
            if q["question_id"] not in db_similarities:
                continue
            semantic = db_similarities[q["question_id"]][0]
        else:
            other = q["embedding"]
            other_norm = math.sqrt(sum(x * x for x in other))
            semantic = sum(a * b for a, b in zip(vector, other)) / (norm * other_norm) if norm * other_norm else 0
        shared = seed_competencies & set(q.get("competencies", []))
        # Require meaningful semantic relation; this is an engineering threshold, not calibrated relevance.
        if semantic < 0.45 or (not shared and semantic < 0.65):
            continue
        score = semantic + 0.15 * len(shared) / max(1, len(seed_competencies))
        score += 0.03 * (q.get("question_type") == seed.get("question_type"))
        cues = DIMENSION_CUES.get(target_dimension, set())
        signal_words = set(re.findall(r"[a-z]+", " ".join(q.get("strong_answer_signals", [])).lower()))
        score += 0.05 * len(cues & signal_words) / max(1, len(cues))
        candidates.append((q, semantic, score, sorted(shared)))
    if not candidates:
        return None
    company_candidates = [row for row in candidates if company in row[0].get("company_tags", [])] if company else []
    pool = company_candidates or candidates
    q, semantic, _, shared = max(pool, key=lambda row: row[2])
    question = {k: v for k, v in q.items() if k not in {"embedding", "embedding_norm", "company_tags", "company_competencies"}}
    warnings = []
    if company and company_candidates:
        config = bank["companies"][company]
        question["company_context"] = {"company": company, "name": config["name"],
            "competency": q.get("company_competencies", {}).get(company), "provenance": config["provenance"],
            "guidance_url": config["guidance_url"], "notice": config["notice"]}
    elif company:
        warnings.append("No related unused company question was available; selected general/role practice.")
    return {"question": question, "semantic_similarity": round(semantic, 5), "shared_competencies": shared,
            "selection_reason": "Related question retrieved using the original question vector, shared competencies and the target-role filter.",
            "warnings": warnings}
