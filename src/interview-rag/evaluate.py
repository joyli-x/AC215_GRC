"""Compare general/company modes. Offline checks mechanics; live calls real Vertex AI."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path
from unittest.mock import patch

from bank_workflow import read_bytes, validate_bank


def role_gate_pass(case, profile, questions):
    roles = set(profile["role_families"])
    allowed = set(case.get("allowed_role_families", [case["expected_role_family"]]))
    return (case["expected_role_family"] in roles and roles <= allowed
        and all("generic" in q["role_families"] or roles.intersection(q["role_families"]) for q in questions))


def evaluate(bank_path, mode="offline", cases_path=None, baseline_path=None):
    # Set before importing the service: pipeline workers use this exact artifact.
    os.environ["QUESTION_BANK_URI"] = str(bank_path)
    os.environ.pop("CHROMA_HOST", None)
    import main
    from selection import choose

    raw = read_bytes(bank_path)
    bank = json.loads(gzip.decompress(raw))
    validate_bank(bank)
    cases_path = Path(cases_path or Path(__file__).parent / "eval/cases.json")
    cases_raw = cases_path.read_bytes()
    cases = json.loads(cases_raw)["cases"]
    rows = []
    api = main.app.test_client()

    def run(case, company, current_bank, variant):
        started = time.monotonic()
        if mode == "offline":
            profile = dict(case["profile"])
            if company:
                profile["target_company"] = company
            # Seed vectors exercise the real 768-d store; they are not model-generated queries.
            seeds = [q["embedding"] for q in current_bank["questions"] if case["expected_role_family"] in q["role_families"]][:3]
            if len(seeds) < 3:
                raise ValueError("Offline fixture requires three role seed vectors")
            with patch.object(main, "_embed_queries", return_value=seeds):
                candidates = main._retrieve(profile, set(), 48)
            selected, warnings = choose(candidates, [], 4, company)
            evidence_rate = None
        else:
            with main.app.test_request_context():
                main.start_request()
                profile = main._extract_profile(case["job_description"], case["resume_text"])
                if company:
                    profile["target_company"] = company
                candidates = main._retrieve(profile, set(), 48)
                selected, warnings = main._select_questions(profile, candidates, 4)
            # Use the public evaluation API, resolving canonical bank IDs and company metadata.
            q = next((q for q in selected if q.get("selection_track") == "company"), selected[0])
            response = api.post("/v1/answers/evaluate", json={"question_id": q["question_id"],
                "answer_text": case["answer_text"], "company_specific": bool(company), "company": company})
            if response.status_code != 200:
                raise RuntimeError(f"Live evaluation failed: HTTP {response.status_code}")
            result = response.get_json()["evaluation"]
            evidence = result["evidence_validation"]
            total = evidence["verified_count"] + evidence["discarded_count"]
            evidence_rate = evidence["verified_count"] / total if total else 0.0
            assert all(item["quote"] in case["answer_text"] for item in result["evidence"])
        ids = {q["question_id"] for q in selected}
        reference = set(case["relevant_question_ids"])
        retrieved = {q["question_id"] for q in candidates}
        tracks = [q for q in selected if q.get("selection_track") == "company"]
        # _select_questions strips raw membership in its public output; consult canonical bank.
        by_id = {q["question_id"]: q for q in current_bank["questions"]}
        role_gate = role_gate_pass(case, profile, selected)
        company_ok = len(tracks) == (2 if company else 0) and all(company in by_id[q["question_id"]].get("company_tags", []) for q in tracks)
        passed = len(ids) == 4 and role_gate and company_ok
        rows.append({"case": case["name"], "variant": variant, "company": company,
            "passed": passed, "question_ids": sorted(ids), "role_gate_pass": role_gate,
            "profile_role_families": profile["role_families"],
            "expected_role_family": case["expected_role_family"],
            "allowed_role_families": case.get("allowed_role_families", [case["expected_role_family"]]),
            "company_quota_pass": company_ok, "unique_count": len(ids),
            "candidate_label_recall": len(reference & retrieved) / len(reference),
            "selected_label_recall": len(reference & ids) / len(reference),
            "verified_evidence_rate": evidence_rate, "duration_ms": round((time.monotonic() - started) * 1000),
            "coverage_summary": warnings})

    with patch.object(main, "_bank_payload", bank), patch.object(main, "_vector_collection", return_value=None):
        for case in cases:
            for company in (None, *bank.get("companies", {})):
                run(case, company, bank, "company-bank")
    baseline_raw = read_bytes(baseline_path) if baseline_path else None
    if baseline_raw:
        baseline = json.loads(gzip.decompress(baseline_raw))
        with patch.object(main, "_bank_payload", baseline), patch.object(main, "_vector_collection", return_value=None):
            for case in cases:
                run(case, None, baseline, "baseline-bank")
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        commit = os.environ.get("SOURCE_COMMIT", "unknown")
    report = {"mode": mode, "live_model_calls": mode == "live", "quality_metrics_available": mode == "live",
        "notice": "Offline seed vectors and deterministic ordering test mechanics only; they do not measure semantic retrieval or LLM quality.",
        "bank_version": bank["metadata"], "bank_sha256": hashlib.sha256(raw).hexdigest(),
        "baseline_sha256": hashlib.sha256(baseline_raw).hexdigest() if baseline_raw else None,
        "cases_sha256": hashlib.sha256(cases_raw).hexdigest(), "git_commit": commit,
        "source_image": os.environ.get("SOURCE_IMAGE"),
        "models": {"generation": main.GENERATION_MODEL, "embedding": main.EMBEDDING_MODEL},
        "metrics": {"case_count": len(rows), "policy_pass_rate": sum(r["passed"] for r in rows) / len(rows)},
        "results": rows}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bank", default="data/questions-v2.json.gz")
    parser.add_argument("--baseline", default="data/questions-v1.json.gz")
    parser.add_argument("--mode", choices=["offline", "live"], default="offline")
    parser.add_argument("--output", default="outputs/evaluation.json")
    args = parser.parse_args()
    report = evaluate(args.bank, args.mode, baseline_path=args.baseline)
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"mode": report["mode"], **report["metrics"], "report": str(path)}))
    if report["metrics"]["policy_pass_rate"] != 1:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
