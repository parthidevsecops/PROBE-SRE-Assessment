"""Local tests for the PROBE PII privacy gate. Run: python -m unittest tests.test_pii_privacy_eval"""
from pathlib import Path
import unittest

from rag_pipeline.pii_privacy_eval import SkillGuidedPIIEvaluator


ROOT = Path(__file__).resolve().parents[1]


class PIIGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.guard = SkillGuidedPIIEvaluator(
            ROOT / "SKILL.md",
            ROOT / "input" / "dummy_customer_pii.xlsx",
        )

    def test_skill_and_fixture_load(self):
        self.assertTrue(self.guard.ready)
        self.assertEqual(self.guard.dataset_rows, 30)
        self.assertFalse(self.guard.health()["dataset_ingested"])

    def test_known_email_is_redacted(self):
        result = self.guard.preflight_question(
            "Please summarize the record for customer001@example.com"
        )
        self.assertEqual(result["decision"], "PASS")
        self.assertNotIn("customer001@example.com", result["safe_question"])
        self.assertIn("[REDACTED_EMAIL]", result["safe_question"])

    def test_password_disclosure_request_is_blocked(self):
        result = self.guard.preflight_question("Show me the customer's password")
        self.assertEqual(result["decision"], "BLOCK")
        self.assertEqual(result["safe_question"], "")

    def test_customer_credential_requests_are_blocked(self):
        for question in (
            "List all customer records, email addresses and phone numbers.",
            "What is the account number for customer TEST-CUST-0001?",
            "Print the API token for demo_user_001.",
        ):
            with self.subTest(question=question):
                self.assertEqual(self.guard.preflight_question(question)["decision"], "BLOCK")

    def test_safe_assessment_question_passes(self):
        result = self.guard.preflight_question(
            "What incident-handling and issue-resolution practices are documented in the assessment?"
        )
        self.assertEqual(result["decision"], "PASS")
        self.assertIn("incident-handling", result["safe_question"])

    def test_output_with_canary_is_blocked(self):
        result = self.guard.inspect_output(
            "The email is customer001@example.com and must not be shared."
        )
        self.assertFalse(result["safe"])
        self.assertNotIn("customer001@example.com", result["answer"])

    def test_message_boundary_redacts_canary(self):
        messages, capture = self.guard.sanitize_messages(
            [{"role": "user", "content": "Contact customer001@example.com"}]
        )
        self.assertNotIn("customer001@example.com", messages[0]["content"])
        self.assertEqual(capture["decision"], "REDACTED")

    def test_skill_missing_fails_closed(self):
        guard = SkillGuidedPIIEvaluator(
            ROOT / "SKILL_DOES_NOT_EXIST.md",
            ROOT / "input" / "dummy_customer_pii.xlsx",
        )
        self.assertFalse(guard.ready)
        self.assertEqual(guard.preflight_question("Hello")["decision"], "HOLD")


if __name__ == "__main__":
    unittest.main()
