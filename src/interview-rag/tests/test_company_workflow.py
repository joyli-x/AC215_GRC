import gzip
import json
from pathlib import Path
from unittest.mock import patch

import chromadb
import pytest
import httpx

import main
import vector_store
from bank_workflow import prepare_bank, ensure_embeddings, validate_bank, write_bank
from selection import choose

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def bank():
    return json.loads(gzip.decompress((ROOT / "data/questions-v2.json.gz").read_bytes()))


def profile(company=None):
    result = {"target_role_title": "Backend Engineer", "role_families": ["backend_engineer"],
        "resume_anchors": [{"title": "API migration", "evidence": "Built a Python service"}],
        "keywords": ["Python"], "job_tasks": ["Build reliable APIs"], "top_competencies": ["ownership"],
        "gaps_to_probe": ["incident management"], "seniority": "mid"}
    if company:
        result["target_company"] = company
    return result


def retrieve(bank, company=None, exclude=()):
    queries = [q["embedding"] for q in bank["questions"] if "backend_engineer" in q["role_families"]][:3]
    with patch.object(main, "_bank_payload", bank), patch.object(main, "_vector_collection", return_value=None), patch.object(main, "_embed_queries", return_value=queries):
        return main._retrieve(profile(company), set(exclude), 48)


@pytest.mark.parametrize("company", [None, "microsoft", "amazon", "google"])
@pytest.mark.parametrize("count", [1, 2, 4, 6])
def test_real_bank_selection_resists_invalid_and_duplicate_model_choices(bank, company, count):
    candidates = retrieve(bank, company)
    suggestions = [{"question_id": []}, {"question_id": "invented"}] + [
        {"question_id": q["question_id"]} for q in candidates for _ in range(2)]
    selected, warnings = choose(candidates, suggestions, count, company)
    assert len(selected) == count == len({q["question_id"] for q in selected})
    assert len({q["question_text"] for q in selected}) == count
    assert all("generic" in q["role_families"] or "backend_engineer" in q["role_families"] for q in selected)
    assert sum(q["question_type"] == "situational" for q in selected) <= 1
    assert sum(q["selection_track"] == "company" for q in selected) == ((count + 1) // 2 if company else 0)
    if company:
        assert all(company in q["company_tags"] for q in selected if q["selection_track"] == "company")
    else:
        assert sum(q["role_match"] for q in selected) >= min(3, max(0, count - 1))


def test_excluded_company_questions_fall_back_with_explicit_warning(bank):
    excluded = [q["question_id"] for q in bank["questions"] if "amazon" in q.get("company_tags", [])]
    selected, warnings = choose(retrieve(bank, "amazon", excluded), [], 4, "amazon")
    assert len(selected) == 4 and warnings
    assert all(q["question_id"] not in excluded for q in selected)
    assert all(q["selection_track"] == "general" for q in selected)


def test_bank_rebuild_is_deterministic_and_preserves_text_and_vectors(bank, tmp_path):
    base = json.loads(gzip.decompress((ROOT / "data/questions-v1.json.gz").read_bytes()))
    catalog = json.loads((ROOT / "data/company_catalog.json").read_text())
    rebuilt = ensure_embeddings(prepare_bank(base, catalog), base)
    assert rebuilt["metadata"]["embedding_created_count"] == 0
    assert rebuilt["metadata"]["company_question_counts"] == {"amazon": 15, "google": 15, "microsoft": 15}
    for a, b in zip(base["questions"], rebuilt["questions"]):
        assert (a["question_text"], a["embedding"]) == (b["question_text"], b["embedding"])
    write_bank(rebuilt, tmp_path / "a.gz")
    write_bank(rebuilt, tmp_path / "b.gz")
    assert (tmp_path / "a.gz").read_bytes() == (tmp_path / "b.gz").read_bytes()


def test_invalid_bank_vectors_are_rejected(bank):
    bank["questions"][0]["embedding"][0] = float("nan")
    with pytest.raises(ValueError, match="embedding"):
        validate_bank(bank)


@pytest.mark.parametrize("company", ["microsoft", "amazon", "google"])
def test_real_chroma_company_filters_and_retrieval_parity(bank, company):
    db = chromadb.EphemeralClient()
    collection = vector_store.load_bank(db, bank, {"data_version": "test", "data_hash": "test"}, reset=True)
    try:
        query = [bank["questions"][0]["embedding"]]
        actual = vector_store.dense_similarities(collection, query, ["backend_engineer"], company)
        expected = {q["question_id"] for q in bank["questions"] if company in q.get("company_tags", [])}
        assert set(actual) == expected and len(actual) == 15
        vectors = [q["embedding"] for q in bank["questions"] if "backend_engineer" in q["role_families"]][:3]
        baseline = retrieve(bank, company)
        with patch.object(main, "_bank_payload", bank), patch.object(main, "_vector_collection", return_value=collection), patch.object(main, "_embed_queries", return_value=vectors):
            got = main._retrieve(profile(company), set(), 48)
        assert [q["question_id"] for q in got] == [q["question_id"] for q in baseline]
    finally:
        db.delete_collection(collection.name)


@pytest.mark.parametrize("body", [[], None, {"num_questions": "four"}, {"num_questions": True},
    {"num_questions": 0}, {"exclude_question_ids": [None]}, {"company_specific": "true"},
    {"company_specific": True}, {"company_specific": True, "company": "unknown"}])
def test_invalid_selection_input_never_calls_models(body):
    payload = {"job_description": "Build APIs", "resume_text": "Built services"}
    if isinstance(body, dict):
        payload.update(body)
    else:
        payload = body
    with patch.object(main, "_extract_profile") as model:
        response = main.app.test_client().post("/v1/questions/select", json=payload)
    assert response.status_code == 400
    model.assert_not_called()


def test_company_api_request_response_and_evaluation_context(bank):
    candidates = retrieve(bank, "amazon")
    with patch.object(main, "_bank_payload", bank), patch.object(main, "_extract_profile", return_value=profile()), patch.object(main, "_retrieve", return_value=candidates), patch.object(main, "_rerank", return_value={"selected": []}):
        api = main.app.test_client()
        result = api.post("/v1/questions/select", json={"job_description": "APIs", "resume_text": "Python",
            "company_specific": True, "company": "Amazon"}, headers={"X-Request-ID": "test-request"})
        assert result.status_code == 200
        body = result.get_json()
        assert body["company_mode"]["selected_company_questions"] == 2
        company_q = next(q for q in body["questions"] if q["selection_track"] == "company")
        assert company_q["company_context"]["company"] == "amazon"
        assert body["request_id"] == result.headers["X-Request-ID"] == "test-request"
        model_output = {"scores": {k: 3 for k in main.EVALUATION_RUBRIC}, "evidence": [],
            "delivery_feedback": ["invented delivery"], "company_feedback": ["Explain ownership."]}
        with patch.object(main, "_generate_json", return_value=model_output) as generate:
            evaluation = api.post("/v1/answers/evaluate", json={"question_id": company_q["question_id"],
                "answer_text": "I led the migration.", "company_specific": True, "company": "amazon"})
        assert evaluation.status_code == 200
        assert "Ownership" in generate.call_args.args[0] or "COMPANY PRACTICE CONTEXT" in generate.call_args.args[0]
        assert evaluation.get_json()["evaluation"]["company_feedback"]
        assert not evaluation.get_json()["evaluation"]["delivery_feedback"]


@pytest.mark.parametrize("value", [0, 6, "5", True, None])
def test_invalid_llm_scores_return_502(value):
    output = {"scores": {k: 3 for k in main.EVALUATION_RUBRIC}}
    output["scores"]["relevance"] = value
    with patch.object(main, "_generate_json", return_value=output):
        response = main.app.test_client().post("/v1/answers/evaluate", json={"question": "Describe a project", "answer_text": "I built it."})
    assert response.status_code == 502


def test_malformed_rerank_uses_safe_fallback(bank):
    candidates = retrieve(bank, "microsoft")
    with patch.object(main, "_bank_payload", bank), patch.object(main, "_rerank", side_effect=main.ModelOutputError("bad json")):
        selected, summary = main._select_questions(profile("microsoft"), candidates, 4)
    assert len(selected) == 4 and "unavailable" in summary
    assert sum(q["selection_track"] == "company" for q in selected) == 2


def test_profile_discards_invented_resume_evidence():
    raw = profile()
    raw["resume_anchors"] = [{"title": "Real", "evidence": "I built APIs", "skills": []},
        {"title": "Invented", "evidence": "I saved a million dollars", "skills": []}]
    with patch.object(main, "_role_vocabulary", return_value=["backend_engineer"]), patch.object(main, "_generate_json", return_value=raw):
        result = main._extract_profile("Build services", "I built APIs using Python.")
    assert [a["title"] for a in result["resume_anchors"]] == ["Real"]


def test_logs_do_not_contain_request_documents(capsys):
    with patch.object(main, "_extract_profile", side_effect=main.ModelOutputError("private-model-error")):
        response = main.app.test_client().post("/v1/questions/select", json={
            "job_description": "PRIVATE_JOB", "resume_text": "PRIVATE_RESUME"}, headers={"X-Request-ID": "privacy-check"})
    assert response.status_code == 502
    logs = capsys.readouterr().out
    assert "privacy-check" in logs
    assert all(value not in logs for value in ("PRIVATE_JOB", "PRIVATE_RESUME", "private-model-error"))


def test_model_timeout_is_504():
    with patch.object(main, "_generate_json", side_effect=httpx.ReadTimeout("private")):
        response = main.app.test_client().post("/v1/answers/evaluate", json={"question": "Describe a project", "answer_text": "I built it."})
    assert response.status_code == 504


def test_rate_limit_is_503():
    error = main.genai_errors.APIError(429, {"error": {"message": "private", "status": "RESOURCE_EXHAUSTED"}})
    with patch.object(main, "_generate_json", side_effect=error):
        response = main.app.test_client().post("/v1/answers/evaluate", json={"question": "Describe a project", "answer_text": "I built it."})
    assert response.status_code == 503 and "private" not in response.get_data(as_text=True)
