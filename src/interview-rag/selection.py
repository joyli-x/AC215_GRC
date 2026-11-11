"""Deterministic selection rules, applied after the model's proposed ordering."""
import re


def text_key(question):
    return re.sub(r"\W+", " ", question["question_text"].lower()).strip()


def choose(candidates, suggestions, count, company=None):
    by_id = {q["question_id"]: q for q in candidates}
    reasons = {}
    ordered = []
    for suggestion in suggestions if isinstance(suggestions, list) else []:
        if not isinstance(suggestion, dict):
            continue
        qid = suggestion.get("question_id")
        if isinstance(qid, str) and qid in by_id and qid not in reasons:
            ordered.append(by_id[qid])
            reasons[qid] = suggestion
    ordered += [q for q in candidates if q["question_id"] not in reasons]
    selected, seen = [], set()
    requested = (count + 1) // 2 if company else 0
    company_pool = [q for q in ordered if company and company in q.get("company_tags", [])]
    distinct, repeated, competencies = [], [], set()
    for q in company_pool:
        competency = q.get("company_competencies", {}).get(company)
        (repeated if competency in competencies else distinct).append(q)
        competencies.add(competency)
    company_pool = distinct + repeated
    # A company question can be reused in the general bank, but never twice in a session.
    company_count = min(requested, len({text_key(q) for q in company_pool}))
    general_pool = [q for q in ordered if q not in company_pool]
    situational = 0

    def add(pool, n, track):
        nonlocal situational
        added = 0
        for q in pool:
            key = text_key(q)
            if key in seen or (q.get("question_type") == "situational" and situational >= 1):
                continue
            item = dict(q)
            choice = reasons.get(q["question_id"], {})
            item.update(selection_track=track,
                        selection_reason=str(choice.get("selection_reason") or "Selected by retrieval and coverage rules.")[:500],
                        target_resume_anchor=str(choice.get("resume_anchor") or "")[:300])
            selected.append(item)
            seen.add(key)
            situational += q.get("question_type") == "situational"
            added += 1
            if added == n:
                break
        return added

    if company_count:
        company_count = add(company_pool, company_count, "company")
    general_count = count - company_count
    role_pool = [q for q in general_pool if q.get("role_match")]
    role_min = min(len({text_key(q) for q in role_pool}), max(1, general_count - 1)) if general_count else 0
    if role_min:
        add(role_pool, role_min, "general")
    remaining = count - len(selected)
    if remaining:
        add(general_pool, remaining, "general")
    if len(selected) != count:
        raise ValueError("Not enough distinct matching questions after coverage rules")
    warnings = []
    if company_count < requested:
        warnings.append(f"Only {company_count} company practice questions available; filled remaining slots from the general bank.")
    return selected, warnings
