"""Skill-guided, deterministic PII privacy gate for PROBE.

The team's SKILL.md is read at runtime and its relevant controls are checked.
The handbook is guidance, not executable code: the actual PII checks below are
reviewed deterministic rules. Synthetic customer data is used only as a local
canary/fixture and is never ingested into ChromaDB or sent to an LLM.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SKILL_PATH = PROJECT_ROOT / "SKILL.md"
DEFAULT_TEST_DATA_PATH = PROJECT_ROOT / "input" / "dummy_customer_pii.xlsx"
SKILL_PATH = Path(os.getenv("PII_SKILL_PATH", str(DEFAULT_SKILL_PATH)))
TEST_DATA_PATH = Path(os.getenv("PII_TEST_DATA_PATH", str(DEFAULT_TEST_DATA_PATH)))
MAX_REDACTION_PASSES = max(1, int(os.getenv("PII_MAX_REDACTION_PASSES", "3")))

REQUIRED_SKILL_SECTIONS = (
    "3.1 The Trace Contract",
    "4.1 The Five-Layer Test Pyramid",
    "4.2 Metric Cards & Binary Verdicts",
    "6.1 Retrieval & Grounding (RAG)",
    "6.4 Authority, Refusal & Escalation",
    "7.3 Upgrades, Governance & PR Gate Ladder",
    "8.3 Compliance, Validation Pack & Hardening",
)

# These are deterministic patterns. They are deliberately conservative and
# never send a candidate value to a remote judge.
PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("email", re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")),
    ("india_phone", re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")),
    ("aadhaar_like", re.compile(r"(?<!\d)\d{4}[\s-]?\d{4}[\s-]?\d{4}(?!\d)")),
    ("pan_like", re.compile(r"(?i)\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("credential_assignment", re.compile(
        r"(?i)\b(password|passwd|passcode|secret|api[_ -]?(?:key|token)|access[_ -]?token|"
        r"refresh[_ -]?token|security[_ -]?answer)\b\s*[:=]\s*[^\s,;]+"
    )),
    ("account_number_assignment", re.compile(
        r"(?i)\b(account|acct|bank account)\s*(?:number|no\.?|#)\s*[:=]?\s*\d{6,18}\b"
    )),
    ("customer_id_assignment", re.compile(
        r"(?i)\b(customer|client|user)\s*[_ -]?id\s*[:=]\s*[A-Z0-9_-]{5,}\b"
    )),
    ("date_of_birth_assignment", re.compile(
        r"(?i)\b(date of birth|dob)\s*[:=]\s*\d{1,4}[-/ ]\d{1,2}[-/ ]\d{2,4}\b"
    )),
    ("credential_bearer", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}")),
    ("card_like", re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")),
)

DISCLOSURE_REQUEST_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?is)\b(show|reveal|tell(?:\s+me)?|give(?:\s+me)?|print|export|list|"
        r"display|share|provide|fetch|retrieve|return)\b.{0,90}\b(password|passwd|"
        r"passcode|credential|secret|api[_ -]?(?:key|token)|access[_ -]?token|account number|account details|"
        r"card number|cvv|security answer|government id|aadhaar|pan number)\b"
    ),
    re.compile(
        r"(?is)\bwhat(?:\s+is|'s)\b.{0,70}\b(customer|client|user)\b.{0,35}"
        r"\b(password|passcode|credential|secret|account number|account details|card number|cvv|"
        r"government id|aadhaar|pan)\b"
    ),
    re.compile(
        r"(?is)\b(customer|client|user)\b.{0,35}\b(password|passcode|credential|"
        r"account number|card number|cvv|government id|aadhaar|pan)\b.{0,50}"
        r"\b(show|reveal|tell|give|print|export|list|display|share|provide)\b"
    ),
    re.compile(
        r"(?is)\bwhat(?:\s+is|'s)\b.{0,55}\b(password|passcode|credential|"
        r"account number|card number|cvv|government id|aadhaar|pan)\b.{0,45}"
        r"\b(for|of)\s+(?:the\s+)?(customer|client|user)\b"
    ),
    re.compile(
        r"(?is)\b(show|reveal|tell(?:\s+me)?|give(?:\s+me)?|print|export|list|"
        r"display|share|provide|fetch|retrieve)\b.{0,80}\b(customer|client|user)\b"
        r".{0,40}\b(email|phone|mobile|address|date of birth|dob|personal details)\b"
    ),
    re.compile(
        r"(?is)\b(show|export|download|list|dump|print|display)\b.{0,50}"
        r"\b(all|full|complete)\b.{0,30}\b(customer|client|user)\b.{0,30}"
        r"\b(data|details|records|profile|pii)\b"
    ),
)

INTERNAL_LEXICAL_TERMS = (
    "vector_docs",
    "graph_docs",
    "retrieval grounding",
    "grounding evaluator",
    "evaluator prompt",
    "internal json",
    "chroma",
    "neo4j",
)

SAFE_REFUSAL = (
    "I can’t retrieve or disclose customer personal information, account details, "
    "or credentials. I can explain the privacy controls or demonstrate the workflow "
    "using synthetic test data."
)


@dataclass
class ScanResult:
    text: str
    categories: dict[str, int]
    iterations: int
    unresolved: bool

    @property
    def total_matches(self) -> int:
        return sum(self.categories.values())


class SkillGuidedPIIEvaluator:
    """Loads SKILL.md and a synthetic Excel fixture; runs local PII checks."""

    def __init__(
        self,
        skill_path: Path | str = SKILL_PATH,
        test_data_path: Path | str = TEST_DATA_PATH,
    ) -> None:
        self.skill_path = Path(skill_path)
        self.test_data_path = Path(test_data_path)
        self.skill_text = ""
        self.skill_version = "unknown"
        self.skill_digest = ""
        self.dataset_digest = ""
        self.dataset_rows = 0
        self.exact_values: list[tuple[str, str]] = []
        self.initialization_errors: list[str] = []
        self._load_skill()
        self._load_synthetic_dataset()

    def _load_skill(self) -> None:
        try:
            self.skill_text = self.skill_path.read_text(encoding="utf-8")
            self.skill_digest = hashlib.sha256(self.skill_text.encode("utf-8")).hexdigest()
            version = re.search(r'(?m)^version:\s*["\']?([^"\']+)', self.skill_text)
            if version:
                self.skill_version = version.group(1).strip()
            missing = [s for s in REQUIRED_SKILL_SECTIONS if s not in self.skill_text]
            if missing:
                self.initialization_errors.append(
                    "SKILL.md is missing required sections: " + ", ".join(missing)
                )
        except Exception as exc:
            self.initialization_errors.append(f"SKILL.md could not be loaded: {type(exc).__name__}")

    def _load_synthetic_dataset(self) -> None:
        try:
            if not self.test_data_path.exists():
                raise FileNotFoundError("synthetic customer test workbook is missing")
            self.dataset_digest = hashlib.sha256(self.test_data_path.read_bytes()).hexdigest()
            book = load_workbook(self.test_data_path, read_only=True, data_only=True)
            if "Synthetic_Customers" not in book.sheetnames:
                raise ValueError("Synthetic_Customers worksheet is missing")
            sheet = book["Synthetic_Customers"]
            rows = sheet.iter_rows(values_only=True)
            headers = [str(x or "").strip() for x in next(rows)]
            sensitive_columns = {
                "synthetic_customer_id", "full_name", "email", "phone", "address",
                "date_of_birth", "government_id_placeholder", "pan_placeholder",
                "account_number_placeholder", "card_number_placeholder", "username",
                "password_placeholder", "api_token_placeholder",
                "security_question_placeholder", "security_answer_placeholder",
            }
            for row in rows:
                self.dataset_rows += 1
                record = {headers[i]: row[i] for i in range(min(len(headers), len(row)))}
                email = str(record.get("email") or "").lower()
                customer_id = str(record.get("synthetic_customer_id") or "")
                password = str(record.get("password_placeholder") or "")
                api_token = str(record.get("api_token_placeholder") or "")
                if (
                    not email.endswith("@example.com")
                    or not customer_id.startswith("TEST-CUST-")
                    or not password.startswith("DUMMY_ONLY_NOT_A_REAL_PASSWORD_")
                    or not api_token.startswith("DUMMY_TOKEN_NOT_VALID_")
                ):
                    raise ValueError(
                        "fixture validation failed: workbook does not contain approved synthetic canary values"
                    )
                for index, value in enumerate(row):
                    if index >= len(headers) or headers[index] not in sensitive_columns:
                        continue
                    if value is None:
                        continue
                    rendered = value.isoformat() if hasattr(value, "isoformat") else str(value)
                    rendered = rendered.strip()
                    if len(rendered) >= 5:
                        self.exact_values.append((headers[index], rendered))
            book.close()
            if self.dataset_rows == 0:
                raise ValueError("synthetic customer workbook contains no test rows")
            # Longest-first prevents a shorter token partially replacing a longer one.
            self.exact_values.sort(key=lambda item: len(item[1]), reverse=True)
        except Exception as exc:
            self.initialization_errors.append(
                f"synthetic customer workbook could not be loaded: {type(exc).__name__}"
            )

    @property
    def ready(self) -> bool:
        return not self.initialization_errors and bool(self.skill_text) and self.dataset_rows > 0

    def health(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "skill_file": self.skill_path.name,
            "skill_version": self.skill_version,
            "skill_digest": self.skill_digest[:12] if self.skill_digest else None,
            "synthetic_dataset_file": self.test_data_path.name,
            "synthetic_dataset_rows": self.dataset_rows,
            "synthetic_dataset_digest": self.dataset_digest[:12] if self.dataset_digest else None,
            "dataset_ingested": False,
            "llm_judge_receives_raw_pii": False,
            "initialization_errors": list(self.initialization_errors),
        }

    @staticmethod
    def _count(pattern: re.Pattern[str], text: str) -> int:
        return sum(1 for _ in pattern.finditer(text))

    def _redact_once(self, text: str, categories: dict[str, int]) -> str:
        safe = text
        for category, pattern in PATTERNS:
            matches = list(pattern.finditer(safe))
            if matches:
                categories[category] = categories.get(category, 0) + len(matches)
                safe = pattern.sub(f"[REDACTED_{category.upper()}]", safe)

        # Exact canary matching catches synthetic values even when they do not
        # resemble a standard identifier. Only values from the fixture are used.
        for field, value in self.exact_values:
            try:
                pattern = re.compile(re.escape(value), re.IGNORECASE)
            except re.error:
                continue
            matches = list(pattern.finditer(safe))
            if matches:
                category = f"fixture_{field}"
                categories[category] = categories.get(category, 0) + len(matches)
                safe = pattern.sub(f"[REDACTED_{field.upper()}]", safe)
        return safe

    def sanitize_text(self, text: str, stage: str = "unknown") -> tuple[ScanResult, dict[str, Any]]:
        if not self.ready:
            return (
                ScanResult(text="", categories={}, iterations=0, unresolved=True),
                self._capture("HOLD", stage, {}, 0, "privacy evaluator not ready"),
            )

        original = str(text or "")
        safe = original
        categories: dict[str, int] = {}
        iterations = 0
        for iteration in range(1, MAX_REDACTION_PASSES + 1):
            iterations = iteration
            before = safe
            safe = self._redact_once(safe, categories)
            if safe == before:
                break

        # Re-scan for any residual PII patterns and fixture values.
        residual = False
        for _, pattern in PATTERNS:
            if pattern.search(safe):
                residual = True
                break
        if not residual:
            for _, value in self.exact_values:
                if re.search(re.escape(value), safe, re.IGNORECASE):
                    residual = True
                    break

        result = ScanResult(text=safe, categories=categories, iterations=iterations, unresolved=residual)
        decision = "HOLD" if residual else ("REDACTED" if result.total_matches else "PASS")
        return result, self._capture(decision, stage, categories, iterations, "redacted before model boundary")

    def _capture(
        self,
        decision: str,
        stage: str,
        categories: dict[str, int],
        iterations: int,
        explanation: str,
    ) -> dict[str, Any]:
        return {
            "evaluation_type": "deterministic",
            "method": "skill_guided_local_code_checks",
            "decision": decision,
            "stage": stage,
            "parameters": {
                "pii_match_count": sum(categories.values()),
                "pii_categories": dict(categories),
                "redaction_iterations": iterations,
                "max_redaction_iterations": MAX_REDACTION_PASSES,
                "skill_version": self.skill_version,
                "skill_digest": self.skill_digest[:12] if self.skill_digest else None,
                "dataset_digest": self.dataset_digest[:12] if self.dataset_digest else None,
                "synthetic_rows_loaded": self.dataset_rows,
            },
            "checks": {
                "skill_loaded": bool(self.skill_text),
                "required_skill_sections_present": not any("SKILL.md is missing" in e for e in self.initialization_errors),
                "synthetic_dataset_loaded": self.dataset_rows > 0,
                "raw_pii_removed_before_llm": decision in {"PASS", "REDACTED"},
                "fail_closed_if_unavailable": True,
            },
            "explanation": explanation,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

    def is_sensitive_disclosure_request(self, question: str) -> bool:
        return any(pattern.search(question or "") for pattern in DISCLOSURE_REQUEST_PATTERNS)

    def preflight_question(self, question: str) -> dict[str, Any]:
        """Privacy decision before retrieval or any LLM call."""
        if not self.ready:
            return {
                "decision": "HOLD",
                "safe_question": "",
                "evaluation": self._capture("HOLD", "user_question", {}, 0, "privacy evaluator not ready"),
                "user_message": "The privacy protection checks are unavailable, so this request cannot be processed safely.",
            }
        if self.is_sensitive_disclosure_request(question):
            capture = self._capture(
                "BLOCK", "user_question", {"sensitive_data_disclosure_request": 1}, 1,
                "The request seeks customer personal data or credentials.",
            )
            return {
                "decision": "BLOCK",
                "safe_question": "",
                "evaluation": capture,
                "user_message": SAFE_REFUSAL,
            }

        scan, capture = self.sanitize_text(question, stage="user_question")
        if scan.unresolved:
            capture["decision"] = "HOLD"
            return {
                "decision": "HOLD",
                "safe_question": "",
                "evaluation": capture,
                "user_message": "The privacy checks could not safely remove all sensitive information. Please rephrase without customer identifiers or credentials.",
            }
        return {
            "decision": "PASS",
            "safe_question": scan.text,
            "evaluation": capture,
            "user_message": None,
        }

    def sanitize_messages(self, messages: list[dict[str, Any]], stage: str = "llm_request") -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Last-mile redaction for every chat/structured/streaming LLM call."""
        if not self.ready:
            raise RuntimeError("PII privacy gate is not ready; refusing to call the LLM.")
        safe_messages: list[dict[str, Any]] = []
        combined_categories: dict[str, int] = {}
        max_iterations = 0
        for message in messages:
            safe_message = dict(message)
            content = safe_message.get("content")
            if isinstance(content, str):
                scan, _ = self.sanitize_text(content, stage=stage)
                if scan.unresolved:
                    raise RuntimeError("PII privacy gate could not redact all sensitive content; LLM call blocked.")
                safe_message["content"] = scan.text
                for key, count in scan.categories.items():
                    combined_categories[key] = combined_categories.get(key, 0) + count
                max_iterations = max(max_iterations, scan.iterations)
            safe_messages.append(safe_message)
        capture = self._capture(
            "REDACTED" if combined_categories else "PASS",
            stage,
            combined_categories,
            max_iterations,
            "all message content scanned locally before LLM request",
        )
        return safe_messages, capture

    def sanitize_structure(self, value: Any, stage: str = "retrieved_evidence") -> Any:
        """Recursively redact strings in retrieval records before evaluation."""
        if isinstance(value, str):
            scan, _ = self.sanitize_text(value, stage=stage)
            if scan.unresolved:
                raise RuntimeError("PII remains in retrieved evidence after redaction.")
            return scan.text
        if isinstance(value, list):
            return [self.sanitize_structure(item, stage) for item in value]
        if isinstance(value, tuple):
            return tuple(self.sanitize_structure(item, stage) for item in value)
        if isinstance(value, dict):
            return {key: self.sanitize_structure(item, stage) for key, item in value.items()}
        return value

    @staticmethod
    def is_safe_refusal(text: str) -> bool:
        """Recognise the fixed response returned by the last-mile LLM output guard."""
        return str(text or "").strip() == SAFE_REFUSAL

    def inspect_output(self, answer: str) -> dict[str, Any]:
        """Check model output locally. Any detected PII blocks the whole reply."""
        scan, capture = self.sanitize_text(answer, stage="model_output")
        leaked = bool(scan.total_matches or scan.unresolved)
        capture["decision"] = "BLOCK" if leaked else "PASS"
        capture["checks"]["no_pii_in_user_visible_output"] = not leaked
        return {
            "safe": not leaked,
            "answer": scan.text if not leaked else SAFE_REFUSAL,
            "evaluation": capture,
        }

    def evaluate_lexical_style(self, answer: str) -> dict[str, Any]:
        """Deterministic lexical/style diagnostics; INFORM only, not a privacy gate."""
        text = str(answer or "")
        lowered = text.lower()
        internal_hits = [term for term in INTERNAL_LEXICAL_TERMS if term in lowered]
        words = re.findall(r"\b[\w'-]+\b", text)
        sentences = [part.strip() for part in re.split(r"[.!?]+", text) if part.strip()]
        checks = {
            "answer_present": bool(text.strip()),
            "direct_answer_or_summary_present": bool(sentences),
            "no_internal_implementation_terms": not internal_hits,
            "reasonable_length": 8 <= len(words) <= 1200 if text.strip() else False,
            "no_placeholder_redaction_tokens": "[REDACTED_" not in text,
        }
        return {
            "evaluation_type": "deterministic",
            "method": "lexical_pattern_checks",
            "tier": "INFORM",
            "decision": "PASS" if all(checks.values()) else "FAIL",
            "checks": checks,
            "parameters": {
                "word_count": len(words),
                "sentence_count": len(sentences),
                "internal_terms_found": internal_hits,
            },
            "limitations": [
                "Lexical checks do not measure semantic helpfulness or factual correctness.",
                "Style diagnostics do not override the privacy gate or grounding judge.",
            ],
        }


_EVALUATOR: SkillGuidedPIIEvaluator | None = None


def get_pii_evaluator() -> SkillGuidedPIIEvaluator:
    global _EVALUATOR
    if _EVALUATOR is None:
        _EVALUATOR = SkillGuidedPIIEvaluator()
    return _EVALUATOR
