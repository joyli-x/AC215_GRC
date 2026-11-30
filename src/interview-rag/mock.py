"""MOCK=1 downstream contracts for CI, without Gemini, credentials or ChromaDB.

The gateway remains real: cookies, rounds, persistence, ranking and memory execute
normally. Only model/service outputs are deterministic fixtures.
"""
import os

from flask import jsonify, request

from personalization import INSTRUCTIONS

_QUESTIONS = [
    {"question_id": f"mock-{i}", "question_text": text, "role_families": ["generic"],
     "competencies": ["collaboration"], "source_url": "https://example.org/mock-questions"}
    for i, text in enumerate([
        "Tell me about a time you led a team through a hard deadline.",
        "Describe a conflict with a teammate and how you resolved it.",
        "Tell me about a decision you made with incomplete information.",
        "Describe a project where you learned a difficult skill.",
        "Describe another disagreement and your individual contribution.",
        "Tell me about a change you made after receiving feedback.",
        "Describe how you communicated a difficult decision.",
        "Tell me about a time you improved a process.",
        "Describe how you handled a project setback.",
        "Tell me about a time you helped someone learn.",
    ], 1)
]


def enabled() -> bool:
    return os.environ.get("MOCK") == "1"


def install(app) -> None:
    @app.before_request
    def _mock():
        if not enabled():
            return None
        path = request.path
        payload = request.get_json(silent=True)
        payload = payload if isinstance(payload, dict) else {}
        if path == "/health":
            return jsonify({"status": "ok", "mock": True})
        if path == "/v1/companies":
            return jsonify({"companies": []})
        if path == "/v1/questions/select" and request.method == "POST":
            count = payload.get("num_questions", 4)
            if type(count) is not int or not 1 <= count <= 6:
                return jsonify(error="num_questions must be an integer from 1 to 6"), 400
            excluded = payload.get("exclude_question_ids", [])
            questions = [q for q in _QUESTIONS if q["question_id"] not in excluded][:count]
            if len(questions) < count:
                return jsonify(error="Mock bank exhausted"), 422
            return jsonify({"questions": questions, "candidate_profile": {"role_families": ["generic"],
                            "resume_anchors": []}, "bank_version": {"version": "mock-v1"}, "mock": True})
        if path == "/v1/questions/similar" and request.method == "POST":
            area = payload.get("target_dimension")
            if area not in INSTRUCTIONS:
                return jsonify(error="Invalid target_dimension"), 400
            excluded = set(payload.get("exclude_question_ids", [])) | {payload.get("question_id")}
            question = next((q for q in _QUESTIONS if q["question_id"] not in excluded), None)
            if question is None:
                return jsonify(error="Mock bank exhausted", reason="no_related_question"), 422
            return jsonify(question=question, instruction=INSTRUCTIONS[area], warnings=[], mock=True)
        if path == "/v1/answers/evaluate" and request.method == "POST":
            qid = payload.get("question_id") or "mock-1"
            score = 2 if qid == "mock-2" else 4
            scores = dict.fromkeys(INSTRUCTIONS, score)
            scores["specificity"] = max(1, score - 1)
            answer = payload.get("answer_text", "")
            return jsonify(evaluation={"scores": scores,
                "evidence": [{"dimension": "specificity", "quote": answer[:80], "explanation": "Mock evidence.",
                              "verified_in_answer": True}] if answer else [],
                "strengths": ["Described an action."], "content_feedback": ["Explain a concrete result."],
                "delivery_feedback": [], "company_feedback": [], "uncertainty": ["Mock model response."],
                "highest_priority_weakness": "specificity", "retry_instruction": INSTRUCTIONS["specificity"],
                "recommended_follow_up": None},
                question={"question_id": qid}, rubric=INSTRUCTIONS, model="mock", mock=True)
        return None
