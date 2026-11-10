"""Accept a deployed private RAG and public preview using synthetic fixtures."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import time
import urllib.error
import urllib.request
import uuid

from evaluate import role_gate_pass


def request(url, payload=None, token=None, request_id=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if request_id:
        headers["X-Request-ID"] = request_id
        headers["X-Session-ID"] = "ms3-cloud-acceptance"
    req = urllib.request.Request(url, data=json.dumps(payload).encode() if payload is not None else None, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=300) as response:
            return response.status, json.load(response), dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(), dict(exc.headers)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--service-url", required=True)
    parser.add_argument("--preview-url", required=True)
    parser.add_argument("--output-dir", default="outputs/cloud-acceptance")
    args = parser.parse_args()
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    case = json.loads((Path(__file__).parent / "eval/cases.json").read_text())["cases"][0]
    token = subprocess.check_output(["gcloud", "auth", "print-identity-token"], text=True).strip()

    def run(company):
        started = time.monotonic()
        rid = "ms3-cloud-" + (company or "general") + "-" + uuid.uuid4().hex[:8]
        payload = {"job_description": case["job_description"], "resume_text": case["resume_text"],
                   "num_questions": 4, "company_specific": bool(company), "company": company}
        status, selection, _ = request(args.service_url + "/v1/questions/select", payload, token, rid)
        assert status == 200, (status, selection)
        questions = selection["questions"]
        assert len(questions) == len({q["question_id"] for q in questions}) == 4
        assert role_gate_pass(case, selection["candidate_profile"], questions)
        assert selection["company_mode"]["selected_company_questions"] == (2 if company else 0)
        company_questions = [q for q in questions if q["selection_track"] == "company"]
        assert all(q["company_context"]["company"] == company for q in company_questions)
        q = (company_questions or questions)[0]
        grade_id = rid + "-grade"
        status, grade, _ = request(args.service_url + "/v1/answers/evaluate", {
            "question_id": q["question_id"], "answer_text": case["answer_text"],
            "company_specific": bool(company), "company": company}, token, grade_id)
        assert status == 200, (status, grade)
        assert len(grade["evaluation"]["scores"]) == 7
        assert all(type(x) is int and 1 <= x <= 5 for x in grade["evaluation"]["scores"].values())
        assert all(e["verified_in_answer"] and e["quote"] in case["answer_text"] for e in grade["evaluation"]["evidence"])
        report = {"live_model_calls": True, "company": company, "passed": True,
            "service_url": args.service_url, "request": payload, "selection": selection, "evaluation": grade,
            "duration_seconds": round(time.monotonic() - started, 2)}
        (output / f"{company or 'general'}.json").write_text(json.dumps(report, indent=2) + "\n")
        print("PASS:", company or "general", "request_id:", rid, flush=True)
        return {"company": company, "passed": True, "selection_request_id": rid, "evaluation_request_id": grade_id}

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, [None, "google", "microsoft", "amazon"]))
    private_status, _, _ = request(args.service_url + "/health")
    assert private_status in (401, 403)
    catalog_status, catalog, _ = request(args.preview_url + "/companies")
    assert catalog_status == 200 and {c["id"] for c in catalog["companies"]} == {"google", "microsoft", "amazon"}
    invalid_status, _, headers = request(args.preview_url + "/questions", {
        "job_description": "Synthetic invalid input", "resume_text": "Synthetic resume", "num_questions": 0},
        request_id="ms3-cloud-invalid-input")
    assert invalid_status == 400 and headers.get("x-request-id", headers.get("X-Request-ID")) == "ms3-cloud-invalid-input"
    health_status, health, _ = request(args.preview_url + "/health")
    assert health_status == 200 and health["services"]["rag"] == "ok"
    summary = {"checked_at": datetime.now(timezone.utc).isoformat(), "live_model_calls": True,
        "passed": True, "results": results, "private_unauthenticated_status": private_status,
        "invalid_input_status": invalid_status, "preview_health": health,
        "preview_url": args.preview_url, "rag_url": args.service_url}
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print("PASS: private authentication, public catalog, invalid input, request IDs, real selection and grading", flush=True)


if __name__ == "__main__":
    main()
