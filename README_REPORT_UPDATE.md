# PROBE report presentation and percentage update

This incremental patch updates the chat-driven PDF/PowerPoint report output. Copy the included files into the matching project paths. Existing `SKILL.md`, `rag_pipeline/pii_privacy_eval.py`, and `rag_pipeline/assessment_parser.py` remain in place.

## Changes

- Principle scores are displayed as percentages on a 0–100% scale, calculated as source score ÷ 7 × 100. The workbook scoring model is not modified.
- Report tables use percentage values instead of `/7` score labels.
- PDF and PowerPoint now include programmatically generated visual charts for principle readiness and category/metric readiness, in addition to visual summary cards and tables. These charts are built from validated assessment metrics; no LLM image generation or narrative is used. Changing the LLM model is not required for this visual report design.
- Any valid PROBE workbook can be selected, including `dummy_customer_pii.xlsx` and other PII test fixtures. Only Excel temporary lock files are skipped.
- Existing privacy evaluator fail-closed behaviour is retained.

## Apply

Extract the ZIP into the project root and allow it to overwrite the included files. Then rebuild:

```powershell
docker compose up -d --build
```

Check services:

```powershell
Invoke-RestMethod http://localhost:8501/health
Invoke-RestMethod http://localhost:8501/privacy/health
```

See `docs/PROBE_CHAT_REPORT_PROMPT_GUIDE.md` for prompts and output/privacy behaviour.
