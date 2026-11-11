#!/usr/bin/env python3
"""Run a live question-selection and answer-evaluation test against Cloud Run."""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


RUBRIC_KEYS = {
    "relevance",
    "structure",
    "specificity",
    "individual_contribution",
    "evidence",
    "reflection",
    "concision",
}


def command(*args: str) -> str:
    return subprocess.check_output(args, text=True).strip()


def start_proxy() -> tuple[subprocess.Popen[str], str]:
    project = os.environ.get("GOOGLE_CLOUD_PROJECT", "ac215-peter")
    region = os.environ.get("CLOUD_RUN_REGION", "us-central1")
    service = os.environ.get("SERVICE_NAME", "interview-rag")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    process = subprocess.Popen(
        [
            "gcloud",
            "run",
            "services",
            "proxy",
            service,
            f"--region={region}",
            f"--project={project}",
            f"--port={port}",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    for _ in range(60):
        if process.poll() is not None:
            output = process.communicate()[0]
            raise RuntimeError(f"Cloud Run proxy exited early: {output}")
        try:
            with urllib.request.urlopen(base_url + "/health", timeout=2):
                return process, base_url
        except (OSError, urllib.error.URLError):
            time.sleep(0.25)
    process.terminate()
    raise RuntimeError("Timed out waiting for the Cloud Run proxy")


def post(
    base_url: str,
    path: str,
    payload: dict[str, Any],
    token: str | None,
) -> dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(
        base_url + path,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
    )
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{path} returned HTTP {exc.code}: {body}") from exc


def choose_evaluation_question(
    questions: list[dict[str, Any]], preferred_terms: list[str]
) -> dict[str, Any]:
    lowered_terms = [term.lower() for term in preferred_terms]
    for question in questions:
        text = str(question.get("question_text", "")).lower()
        if any(term in text for term in lowered_terms):
            return question
    return questions[0]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--case",
        type=Path,
        default=Path("examples/backend_engineer_case.json"),
    )
    parser.add_argument("--company", choices=["microsoft", "amazon", "google"])
    args = parser.parse_args()
    case = json.loads(args.case.read_text(encoding="utf-8"))

    proxy: subprocess.Popen[str] | None = None
    configured_url = os.environ.get("SERVICE_URL", "").strip()
    if configured_url:
        base_url = configured_url.rstrip("/")
        identity_token: str | None = command("gcloud", "auth", "print-identity-token")
    else:
        proxy, base_url = start_proxy()
        identity_token = None

    try:
        selection = post(
            base_url,
            "/v1/questions/select",
            {
                "job_description": case["job_description"],
                "resume_text": case["resume_text"],
                "num_questions": case.get("num_questions", 4),
                "company_specific": bool(args.company),
                "company": args.company,
            },
            identity_token,
        )

        questions = selection.get("questions", [])
        assert len(questions) == case.get("num_questions", 4), selection
        role_family = case["expected_role_family"]
        assert role_family in selection["candidate_profile"]["role_families"], selection
        role_matches = sum(bool(question.get("role_match")) for question in questions)
        general = [q for q in questions if q.get("selection_track") != "company"]
        if args.company:
            assert selection["company_mode"]["selected_company_questions"] == (len(questions) + 1) // 2
            assert all(q["company_context"]["company"] == args.company for q in questions if q.get("selection_track") == "company")
        assert sum(bool(q.get("role_match")) for q in general) >= max(0, len(general) - 1), selection

        selected_question = choose_evaluation_question(
            questions,
            case.get("preferred_question_terms", []),
        )
        evaluation_response = post(
            base_url,
            "/v1/answers/evaluate",
            {
                "question": selected_question,
                "answer_text": case["answer_text"],
                "company_specific": bool(selected_question.get("company_context")),
                "company": args.company,
            },
            identity_token,
        )
        evaluation = evaluation_response["evaluation"]
        assert set(evaluation["scores"]) == RUBRIC_KEYS, evaluation
        assert evaluation["highest_priority_weakness"] in RUBRIC_KEYS, evaluation
        assert all(item.get("verified_in_answer") for item in evaluation["evidence"]), evaluation

        print(f"PASS: {case['name']}")
        print(f"Endpoint: {base_url}")
        print(f"Role: {selection['candidate_profile']['target_role_title']}")
        print(f"Role-specific selections: {role_matches}/{len(questions)}")
        for index, question in enumerate(questions, 1):
            print(
                f"  {index}. [{question['source_type']}/{question['question_type']}] "
                f"{question['question_text']}"
            )
        print(f"Evaluated: {selected_question['question_text']}")
        print("Scores: " + json.dumps(evaluation["scores"], sort_keys=True))
        print("Priority: " + evaluation["highest_priority_weakness"])
        print("Evidence validation: " + json.dumps(evaluation["evidence_validation"]))
    finally:
        if proxy is not None:
            proxy.terminate()
            try:
                proxy.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proxy.kill()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        raise
