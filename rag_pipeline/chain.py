"""PROBE SRE assessment Q&A chain.

Retrieval-grounding flow:
    User question
        -> RAG retrieval (ChromaDB + Neo4j)
        -> retrieval grounding check
        -> grounded evidence only
        -> answer LLM
        -> optional answer grounding/correction
        -> final answer
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from .graph_retriever import HybridGraphRetriever
from .principles_engine import extract_principle_context, PRINCIPLES
from .llm_client import chat
from .eval_metrics import evaluate_grounding
from .deterministic_eval import evaluate_retrieval_deterministic, evaluate_answer_deterministic
from .probe_methodology import PROBE_METHODOLOGY

logger = logging.getLogger(__name__)

INPUT_PATH = os.getenv("INPUT_PATH", "/app/input")
REPORTS_DIR = os.getenv("REPORTS_DIR", "/app/data/reports")

_REPORT_VERB = r"(generate|create|make|build|prepare|export|download|share|send|give\s+me|produce|get\s+me)"
_REPORT_NOUN = r"(report|assessment)"
_REPORT_FORMAT = r"\b(pdf|ppt|pptx|powerpoint|slide\s?deck|presentation)\b"
_REPORT_KEYWORDS = re.compile(
    rf"{_REPORT_VERB}\W+(?:\w+\W+){{0,3}}{_REPORT_NOUN}|"
    rf"{_REPORT_NOUN}\W+(?:\w+\W+){{0,3}}{_REPORT_VERB}|{_REPORT_FORMAT}",
    re.I,
)


def detect_intent(query):
    return "sre_assessment"


def detect_asis_request(query):
    return False


def detect_narrative_request(query):
    return False


def detect_report_request(query: str) -> bool:
    """Recognize natural-language report/export requests in the chat UI."""
    q = query or ""
    return bool(_REPORT_KEYWORDS.search(q) or re.search(r"\b(generate|create|make|prepare|export|download|produce)\b.{0,70}\b(pdf|ppt|pptx|powerpoint|presentation|slide deck)\b", q, re.I))


def _resolve_assessment_workbook(user_message: str, fallback_path: str | None) -> Path:
    """Resolve an explicitly named workbook or the newest valid assessment.

    Any valid PROBE workbook may be selected, including privacy-test workbooks; only Excel lock files are skipped.
    The PROBE parser validates the required assessment worksheets before use.
    """
    from .assessment_parser import parse_workbook

    input_dir = Path(INPUT_PATH)
    explicit = re.search(r"([A-Za-z0-9 _().-]+\.xlsx)\b", user_message or "", re.I)
    candidates: list[Path] = []
    if explicit:
        named = input_dir / explicit.group(1).strip()
        if named.is_file():
            candidates.append(named)
    if not candidates and input_dir.exists():
        candidates = sorted(
            (p for p in input_dir.glob("*.xlsx")
             if not p.name.startswith("~$")),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    if not candidates and fallback_path:
        fallback = Path(fallback_path)
        if fallback.is_file():
            candidates = [fallback]
    errors = []
    for candidate in candidates:
        try:
            parse_workbook(candidate)  # required-sheet/schema validation
            return candidate
        except Exception as exc:
            errors.append(f"{candidate.name}: {type(exc).__name__}")
    raise FileNotFoundError(
        "No valid PROBE assessment workbook was found in the input folder. "
        "Place the new questionnaire .xlsx in the configured input folder, "
        "or specify its filename in your chat prompt."
        + (" Validation: " + "; ".join(errors) if errors else "")
    )


def _handle_report_request(user_message: str, fallback_workbook: str | None = None) -> dict:
    from .report_builder import generate_report_bundle, requested_formats  # lazy import

    workbook = _resolve_assessment_workbook(user_message, fallback_workbook)
    logger.info("report_request: received; selected_assessment=%s", workbook.name)

    try:
        outputs = generate_report_bundle(workbook, REPORTS_DIR, requested_formats(user_message), user_message)
    except Exception as e:
        logger.error("report_request: failed error=%s", e)
        return {
            "text": f"I couldn't generate the report: {e}",
            "mode": "report_error",
            "principles": [],
            "eval_score": 0,
            "evidence_count": 0,
            "vector_evidence_count": 0,
            "graph_evidence_count": 0,
            "report_url": None,
        }

    report_urls = {kind: f"/reports/{path.name}" for kind, path in outputs.items()}
    report_url = next(iter(report_urls.values()), None)
    logger.info("report_request: done urls=%s workbook=%s", report_urls, workbook.name)

    return {
        "text": "Your PROBE SRE assessment report is ready. Use the download links below.",
        "mode": "report",
        "principles": [],
        "eval_score": None,
        "evidence_count": 0,
        "vector_evidence_count": 0,
        "graph_evidence_count": 0,
        "report_url": report_url,
        "report_urls": report_urls,
        "assessment_file": workbook.name,
    }


def _build_retrieved_context(r: dict[str, Any], max_items: int = 14) -> str:
    """Build a clearly separated evidence context without rewriting evidence.

    Source wording is deliberately preserved. Formatting labels identify the
    retrieval source only; they must not be interpreted as assessment findings.
    """
    evidence: list[str] = []

    for index, d in enumerate(r.get("vector", []), start=1):
        source_text = str(d.get("text", "") or "").strip()
        if source_text:
            evidence.append(
                f"EVIDENCE ITEM {len(evidence) + 1} | VECTOR RETRIEVAL\n"
                f"{source_text}"
            )

    for g in r.get("graph", []):
        properties = g.get("properties", {})
        links = g.get("links", [])
        evidence.append(
            f"EVIDENCE ITEM {len(evidence) + 1} | KNOWLEDGE GRAPH\n"
            f"Properties: {properties}\n"
            f"Relationships: {links}"
        )

    if not evidence:
        return "NO RETRIEVED ASSESSMENT EVIDENCE."

    return "\n\n--- EVIDENCE ITEM SEPARATOR ---\n\n".join(
        evidence[:max_items]
    )


def _parse_json(raw: str) -> dict[str, Any]:
    """Parse evaluator JSON even if the LLM wraps it in a code fence."""
    text = (raw or "").strip()

    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            raise
        return json.loads(match.group(0))


def _ground_retrieved_context(
    question: str,
    raw_context: str,
) -> dict[str, Any]:
    """Check RAG evidence before it is passed to the answer LLM.

    The evaluator is deliberately separate from the answer-generation LLM.
    It decides whether the retrieved evidence is relevant/sufficient and
    returns a smaller grounded_context that the answer LLM is allowed to use.
    """
    if not raw_context.strip():
        return {
            "decision": "FAIL",
            "relevance_score": 0,
            "sufficiency_score": 0,
            "contradiction_found": False,
            "missing_information": ["Relevant PROBE assessment evidence"],
            "relevant_evidence": [],
            "grounded_context": "",
            "explanation": "RAG did not retrieve assessment evidence.",
            "semantic_relevance_score": 0,
            "evidence_coverage_score": 0,
            "evaluator_confidence": 0,
        }

    evaluator_prompt = f"""
You are the retrieval-grounding gate for the PROBE SRE assessment.

IMPORTANT:
You are evaluating the RAG evidence BEFORE another LLM answers the user.
Do NOT answer the user question.

USER QUESTION:
{question}

RAW RAG EVIDENCE:
{raw_context}

Your job:
1. Identify which retrieved evidence is relevant to the question.
2. Check whether the evidence is sufficient to answer the question.
3. Identify contradictions between retrieved items.
4. Remove irrelevant evidence.
5. Create GROUNDED_CONTEXT containing ONLY evidence that can safely be
   given to the answer-generation LLM.

Rules:
- The assessment evidence is the source of truth for assessment-specific facts.
- Never invent missing facts.
- Never create scores, percentages, dates, findings, or maturity levels.
- If evidence is insufficient, say exactly what is missing.
- Keep useful evidence verbatim or very close to the retrieved text.
- Do not add conclusions that are not explicitly supported.
- If the evidence contains unrelated information, leave it out.

Return ONLY valid JSON:

{{
  "decision": "PASS" or "FAIL",
  "relevance_score": 0,
  "sufficiency_score": 0,
  "semantic_relevance_score": 0,
  "evidence_coverage_score": 0,
  "evaluator_confidence": 0,
  "contradiction_found": false,
  "missing_information": [],
  "relevant_evidence": [],
  "grounded_context": "",
  "explanation": ""
}}

Decision:
- PASS = enough relevant evidence exists to answer using only that evidence.
- FAIL = evidence is irrelevant, insufficient, or materially contradictory.
- semantic_relevance_score (0-10): meaning-level match to the question.
- evidence_coverage_score (0-10): how much of the requested topic is supported.
- evaluator_confidence (0-10): confidence in this evaluation, not answer confidence.
"""

    try:
        raw = chat(
            [
                {
                    "role": "system",
                    "content": (
                        "You are a strict PROBE retrieval-grounding evaluator. "
                        "Return JSON only. Never invent evidence."
                    ),
                },
                {"role": "user", "content": evaluator_prompt},
            ]
        )

        result = _parse_json(raw)

        decision = str(result.get("decision", "FAIL")).upper()
        if decision not in {"PASS", "FAIL"}:
            decision = "FAIL"

        grounded_context = str(result.get("grounded_context", "")).strip()

        # Safety fallback: if the evaluator says PASS but did not return
        # grounded evidence, do not send an empty context to the answer LLM.
        if decision == "PASS" and not grounded_context:
            decision = "FAIL"
            result["explanation"] = (
                "Grounding evaluator returned PASS but no grounded context."
            )

        result["decision"] = decision
        for score_key in ("relevance_score", "sufficiency_score", "semantic_relevance_score", "evidence_coverage_score", "evaluator_confidence"):
            try:
                result[score_key] = max(0.0, min(10.0, float(result.get(score_key, 0))))
            except (TypeError, ValueError):
                result[score_key] = 0.0
        result.setdefault("missing_information", [])
        result.setdefault("relevant_evidence", [])
        result.setdefault("contradiction_found", False)
        result.setdefault("explanation", "")

        logger.info(
            "retrieval_grounding decision=%s relevance=%s sufficiency=%s "
            "contradiction=%s",
            result.get("decision"),
            result.get("relevance_score"),
            result.get("sufficiency_score"),
            result.get("contradiction_found"),
        )

        return result

    except Exception as exc:
        logger.exception("Retrieval grounding failed: %s", exc)
        return {
            "decision": "FAIL",
            "relevance_score": 0,
            "sufficiency_score": 0,
            "contradiction_found": False,
            "missing_information": ["Unable to validate retrieved evidence"],
            "relevant_evidence": [],
            "grounded_context": "",
            "semantic_relevance_score": 0,
            "evidence_coverage_score": 0,
            "evaluator_confidence": 0,
            "explanation": f"Retrieval grounding failed: {exc}",
        }


def _build_answer_prompt(
    user_message: str,
    principles: list[str],
    grounded_context: str,
) -> str:
    """Build a professional, evidence-led answer prompt.

    The backend controls answer structure and Markdown. Actual font family,
    point size, colours, and spacing are controlled by the React UI/CSS.
    """
    return f"""You are the PROBE SRE Assessment Assistant.

PURPOSE
Answer the user's question clearly and professionally using ONLY the
GROUNDED ASSESSMENT EVIDENCE below. Write for a business and engineering
stakeholder audience.

PROFESSIONAL PRESENTATION
- Start with a concise, direct answer or **Summary**.
- Use clear Markdown headings (##) and descriptive subheadings (###) where useful.
- Keep paragraphs short and use bullets for distinct findings.
- Use a Markdown table when the user asks to compare multiple metrics, controls,
  principles, environments, or assessment areas. Keep tables compact and readable.
- Use consistent terminology and concise, neutral, factual language.
- Highlight important values with **bold** only when it improves readability.
- Avoid decorative symbols, excessive bolding, repeated conclusions, and generic
  consulting language.
- Do not force headings or tables into simple factual answers.

EVIDENCE FIDELITY — MANDATORY
- The grounded assessment evidence is the sole source of assessment-specific facts.
- Preserve the source's exact values, wording, units, dates, qualifiers, and scope.
  You may improve surrounding grammar, but do not rewrite an evidence statement in
  a way that changes its meaning or strength.
- Never invent, estimate, calculate, extrapolate, normalize, or assume findings,
  controls, scores, percentages, dates, metrics, maturity levels, incidents,
  thresholds, or assessment dimensions.
- Never fill a missing metric with a typical, industry-standard, or assumed value.
- Do not convert methodology guidance or a recommendation into an implemented
  assessment capability.
- Do not describe a practice as absent solely because evidence was not retrieved.
  An evidence gap is not proof that the practice does not exist.
- If evidence is contradictory, state the conflict and do not choose a value without
  explicit support.

DISTINGUISH THESE THREE EVIDENCE STATES
1. **Measured / documented value:** A specific value is explicitly present in the
   assessment. Report it with its original unit and qualifier.
2. **Explicitly reported as not measured / not implemented / unavailable:** Use
   that status only when the assessment explicitly says so. Preserve the exact
   status wording; do not replace one status with another.
3. **Not found in the supplied assessment evidence:** State that the assessment
   evidence does not provide the metric or detail. Do not label it "not measured"
   unless the source explicitly says that.

ANSWER CONTENT
- Answer the question first, then provide supporting detail.
- Separate documented strengths from documented weaknesses or improvement areas.
- Identify evidence gaps plainly and say what information is not provided.
- Suggest next steps only when they are relevant to a documented weakness or
  evidence gap. Label them as suggestions, not existing assessment facts.
- If only part of the question is supported, answer that part and clearly identify
  what cannot be confirmed from the evidence.
- Do not mention internal retrieval, RAG, vector search, graph databases, grounding
  checks, evaluator prompts, JSON, model steps, or debugging details.

SUGGESTED RESPONSE STRUCTURE
Use only the sections needed for the question:
- **Summary** — direct response.
- **Assessment findings** — evidence-backed values and statements.
- **Documented strengths** — explicitly supported capabilities.
- **Improvement opportunities** — explicitly documented weaknesses.
- **Evidence gaps** — metrics or details not present in the evidence.
- **Suggested next steps** — clearly labelled actions, where useful.

For comparison requests, prefer a table with columns such as **Assessment area**,
**Evidence / value**, and **Evidence status**. Do not populate a cell with an assumed
value. Use "Not provided in the assessment evidence" only when no value or status
is documented; use the assessment's own wording when it explicitly says "not
measured", "not implemented", or another status.

The only engineering principles in this assessment are:
{', '.join(PRINCIPLES)}

Relevant principles for this question:
{', '.join(principles) if principles else 'Not specifically identified'}

PROBE METHODOLOGY (terminology and interpretation only):
{PROBE_METHODOLOGY}

GROUNDED ASSESSMENT EVIDENCE:
{grounded_context}

USER QUESTION:
{user_message}

Return only the polished answer intended for the user. Do not include internal
evaluation information or describe internal processing steps.
"""


def run_chain(
    user_message,
    history=None,
    excel_path=None,
    chroma_path="./chroma_db",
    graph_path="./graph_db/probe_graph.json",
    stream=False,
):
    if detect_report_request(user_message):
        return _handle_report_request(user_message, excel_path)

    # ------------------------------------------------------------
    # 1. RETRIEVE
    # ------------------------------------------------------------
    r = HybridGraphRetriever(chroma_path).retrieve(user_message, 8)

    principles = extract_principle_context(user_message)

    vector_n = len(r.get("vector", []))
    graph_n = len(r.get("graph", []))

    raw_context = _build_retrieved_context(r)

    logger.info(
        "query: q=%r vector_docs=%d graph_docs=%d principles=%s",
        user_message,
        vector_n,
        graph_n,
        principles,
    )

    # ------------------------------------------------------------
    # 2. GROUND RAG BEFORE SENDING IT TO THE ANSWER LLM
    # ------------------------------------------------------------
    retrieval_grounding = _ground_retrieved_context(
        user_message,
        raw_context,
    )
    retrieval_deterministic = evaluate_retrieval_deterministic(
        user_message, raw_context, retrieval_grounding.get("grounded_context", ""), r
    )

    if retrieval_grounding["decision"] != "PASS":
        reason = retrieval_grounding.get(
            "explanation",
            "The retrieved assessment evidence is not sufficient.",
        )

        missing = retrieval_grounding.get("missing_information") or []
        if missing:
            reason += "\nMissing information: " + "; ".join(map(str, missing))

        logger.warning(
            "retrieval_grounding FAIL: q=%r reason=%s",
            user_message,
            reason,
        )

        # Keep evaluator diagnostics in the returned metadata/logs, but show
        # the user a plain-English explanation rather than internal details.
        missing_text = (
            "The assessment does not provide enough information about: "
            + "; ".join(map(str, missing))
            + "."
            if missing
            else "The available assessment information does not contain enough "
                 "relevant detail to answer this question reliably."
        )

        return {
            "text": (
                "I can’t give a reliable answer from the information documented "
                "in the PROBE assessment.\n\n"
                f"{missing_text}\n\n"
                "This does not necessarily mean the practice is missing; it "
                "means the assessment evidence provided does not confirm it."
            ),
            "mode": "sre_assessment",
            "principles": principles,
            "eval_score": 0,
            "grounded": False,
            "evaluation_decision": "ABSTAIN",
            "retrieval_grounding_decision": "FAIL",
            "retrieval_relevance_score": retrieval_grounding.get("relevance_score", 0),
            "retrieval_sufficiency_score": retrieval_grounding.get("sufficiency_score", 0),
            "retrieval_contradiction_found": retrieval_grounding.get(
                "contradiction_found", False
            ),
            "retrieval_missing_information": retrieval_grounding.get(
                "missing_information", []
            ),
            "retrieval_grounding_explanation": reason,
            "deterministic_evaluation": {"retrieval": retrieval_deterministic, "answer": None},
            "non_deterministic_evaluation": {
                "retrieval": {
                    "evaluation_type": "non_deterministic", "method": "llm_as_judge",
                    "parameters": {
                        "decision": retrieval_grounding.get("decision", "FAIL"),
                        "relevance_score": retrieval_grounding.get("relevance_score", 0),
                        "sufficiency_score": retrieval_grounding.get("sufficiency_score", 0),
                        "semantic_relevance_score": retrieval_grounding.get("semantic_relevance_score", 0),
                        "evidence_coverage_score": retrieval_grounding.get("evidence_coverage_score", 0),
                        "contradiction_found": retrieval_grounding.get("contradiction_found", False),
                        "evaluator_confidence": retrieval_grounding.get("evaluator_confidence", 0),
                        "missing_information": retrieval_grounding.get("missing_information", []),
                        "explanation": retrieval_grounding.get("explanation", ""),
                    },
                },
                "answer": None,
            },
            "evidence_sufficient": False,
            "answer_relevant": False,
            "contradiction_found": False,
            "unsupported_claims": [],
            "missing_evidence": missing,
            "evaluation_explanation": reason,
            "evidence_count": vector_n + graph_n,
            "vector_evidence_count": vector_n,
            "graph_evidence_count": graph_n,
            "report_url": None,
        }

    # IMPORTANT:
    # Only this grounded_context is sent to the answer-generation LLM.
    grounded_context = retrieval_grounding["grounded_context"]

    logger.info(
        "retrieval_grounding PASS: q=%r relevant=%s",
        user_message,
        len(retrieval_grounding.get("relevant_evidence", [])),
    )

    # ------------------------------------------------------------
    # 3. SEND ONLY GROUNDED RAG EVIDENCE TO THE ANSWER LLM
    # ------------------------------------------------------------
    prompt = _build_answer_prompt(
        user_message,
        principles,
        grounded_context,
    )

    answer = chat(
        [
            {
                "role": "system",
                "content": (
                    "You are a grounded SRE assessment analyst. "
                    "Use only the supplied grounded PROBE assessment evidence."
                ),
            },
            {"role": "user", "content": prompt},
        ]
    )

    # ------------------------------------------------------------
    # 4. OPTIONAL SECOND SAFETY CHECK:
    #    Did the answer stay inside the grounded evidence?
    # ------------------------------------------------------------
    evaluation = evaluate_grounding(user_message, answer, r)

    # One bounded correction pass.
    if evaluation.decision == "CORRECT":
        correction_prompt = f"""
Revise the answer below so that every assessment-specific statement is
supported by the GROUNDED ASSESSMENT EVIDENCE.

USER QUESTION:
{user_message}

ORIGINAL ANSWER:
{answer}

INTERNAL EVALUATION GUIDANCE (use this to correct the answer; never reveal it):
{evaluation.model_dump_json(indent=2)}

GROUNDED ASSESSMENT EVIDENCE:
{grounded_context}

Rules:
- Remove unsupported claims and correct any conflict with the evidence.
- Never invent scores, percentages, questions, findings, dates, metrics,
  maturity levels, or explanations.
- Do not treat missing documentation as proof that a practice does not exist.
- Explain missing information as an evidence gap in plain English.
- Separate documented strengths, documented improvement opportunities,
  and evidence gaps.
- Include practical next steps only when they relate to a documented
  improvement opportunity or evidence gap.
- Use clear, professional, concise language and answer the user's question.
- Do not mention internal evaluation, JSON, retrieval, grounding, or debugging.
- Return only the final user-facing answer.
"""

        answer = chat(
            [
                {
                    "role": "system",
                    "content": (
                        "You are a PROBE SRE answer correction agent. "
                        "Stay strictly grounded in supplied evidence."
                    ),
                },
                {"role": "user", "content": correction_prompt},
            ]
        )

        evaluation = evaluate_grounding(user_message, answer, r)

    if evaluation.decision == "ABSTAIN":
        missing_after_check = getattr(evaluation, "missing_evidence", None) or []
        missing_text = (
            "The assessment does not provide enough information about: "
            + "; ".join(map(str, missing_after_check))
            + "."
            if missing_after_check
            else "The available assessment evidence does not support a reliable answer."
        )
        answer = (
            "I can’t provide a reliable answer based on the information "
            "documented in the PROBE assessment.\n\n"
            f"{missing_text}\n\n"
            "This is an evidence gap, not confirmation that the practice is absent."
        )

    answer_deterministic = evaluate_answer_deterministic(user_message, answer, grounded_context)
    non_deterministic_evaluation = {
        "retrieval": {
            "evaluation_type": "non_deterministic", "method": "llm_as_judge",
            "parameters": {
                "decision": retrieval_grounding.get("decision", "PASS"),
                "relevance_score": retrieval_grounding.get("relevance_score", 0),
                "sufficiency_score": retrieval_grounding.get("sufficiency_score", 0),
                "semantic_relevance_score": retrieval_grounding.get("semantic_relevance_score", 0),
                "evidence_coverage_score": retrieval_grounding.get("evidence_coverage_score", 0),
                "contradiction_found": retrieval_grounding.get("contradiction_found", False),
                "evaluator_confidence": retrieval_grounding.get("evaluator_confidence", 0),
                "missing_information": retrieval_grounding.get("missing_information", []),
                "explanation": retrieval_grounding.get("explanation", ""),
            },
        },
        "answer": {
            "evaluation_type": "non_deterministic", "method": "llm_as_judge",
            "parameters": {
                "decision": evaluation.decision, "grounded": evaluation.grounded,
                "evidence_sufficient": evaluation.evidence_sufficient,
                "answer_relevant": evaluation.answer_relevant,
                "contradiction_found": evaluation.contradiction_found,
                "grounding_score": evaluation.grounding_score,
                "semantic_faithfulness_score": evaluation.semantic_faithfulness_score,
                "completeness_score": evaluation.completeness_score,
                "answer_clarity_score": evaluation.answer_clarity_score,
                "evaluator_confidence": evaluation.evaluator_confidence,
                "unsupported_claims": evaluation.unsupported_claims,
                "missing_evidence": evaluation.missing_evidence,
                "explanation": evaluation.explanation,
            },
        },
    }

    logger.info(
        "final evaluation: decision=%s score=%.1f grounded=%s",
        evaluation.decision,
        evaluation.grounding_score,
        evaluation.grounded,
    )

    return {
        "text": answer,
        "mode": "sre_assessment",
        "principles": principles,
        "eval_score": evaluation.grounding_score,
        "grounded": evaluation.grounded,
        "evaluation_decision": evaluation.decision,
        "retrieval_grounding_decision": "PASS",
        "retrieval_relevance_score": retrieval_grounding.get("relevance_score", 0),
        "retrieval_sufficiency_score": retrieval_grounding.get("sufficiency_score", 0),
        "retrieval_contradiction_found": retrieval_grounding.get(
            "contradiction_found", False
        ),
        "retrieval_missing_information": retrieval_grounding.get(
            "missing_information", []
        ),
        "retrieval_grounding_explanation": retrieval_grounding.get(
            "explanation", ""
        ),
        "deterministic_evaluation": {
            "retrieval": retrieval_deterministic,
            "answer": answer_deterministic,
        },
        "non_deterministic_evaluation": non_deterministic_evaluation,
        "evidence_sufficient": evaluation.evidence_sufficient,
        "answer_relevant": evaluation.answer_relevant,
        "contradiction_found": evaluation.contradiction_found,
        "unsupported_claims": evaluation.unsupported_claims,
        "missing_evidence": evaluation.missing_evidence,
        "evaluation_explanation": evaluation.explanation,
        "evidence_count": vector_n + graph_n,
        "vector_evidence_count": vector_n,
        "graph_evidence_count": graph_n,
        "report_url": None,
    }