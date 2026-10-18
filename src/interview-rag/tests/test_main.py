import unittest
from unittest.mock import patch

import main


class ApiContractTests(unittest.TestCase):
    def setUp(self):
        self.client = main.app.test_client()

    def test_select_requires_both_documents(self):
        response = self.client.post("/v1/questions/select", json={"job_description": "x"})
        self.assertEqual(response.status_code, 400)

    def test_evaluate_requires_question_and_answer(self):
        response = self.client.post("/v1/answers/evaluate", json={"question": "Tell me..."})
        self.assertEqual(response.status_code, 400)

    @patch.object(main, "_generate_json")
    def test_evaluation_discards_unverified_evidence_and_repairs_priority(self, generate):
        generate.return_value = {
            "scores": {key: 5 for key in main.EVALUATION_RUBRIC},
            "evidence": [
                {"dimension": "specificity", "quote": "exact phrase", "explanation": "ok"},
                {"dimension": "structure", "quote": "invented phrase", "explanation": "bad"},
            ],
            "uncertainty": [],
            "highest_priority_weakness": None,
        }
        response = self.client.post(
            "/v1/answers/evaluate",
            json={"question": "Tell me about a time.", "answer_text": "An exact phrase is here."},
        )
        self.assertEqual(response.status_code, 200)
        evaluation = response.get_json()["evaluation"]
        self.assertEqual(len(evaluation["evidence"]), 1)
        self.assertEqual(evaluation["evidence_validation"]["discarded_count"], 1)
        self.assertIn(evaluation["highest_priority_weakness"], main.EVALUATION_RUBRIC)

    def test_legacy_route_is_explicitly_deprecated(self):
        response = self.client.post("/v1/rag/query", json={})
        self.assertEqual(response.status_code, 410)

    @patch.object(main, "_select_questions")
    @patch.object(main, "_retrieve")
    @patch.object(main, "_extract_profile")
    def test_selection_contract(self, profile, retrieve, select):
        profile.return_value = {"role_families": ["software_engineer"]}
        retrieve.return_value = [{"question_id": "q1"}]
        select.return_value = ([{"question_id": "q1", "question_text": "Tell me..."}], "coverage")
        response = self.client.post(
            "/v1/questions/select",
            json={"job_description": "Build APIs", "resume_text": "Built a service", "num_questions": 1},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["questions"][0]["question_id"], "q1")


if __name__ == "__main__":
    unittest.main()
