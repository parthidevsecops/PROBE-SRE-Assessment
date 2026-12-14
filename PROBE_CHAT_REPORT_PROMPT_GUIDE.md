# PROBE SRE report generation from the chat UI

## Workflow for every new assessment

1. Put the new PROBE questionnaire/assessment `.xlsx` file in the configured input folder (`INPUT_PATH`, `/app/input` in Docker).
2. Keep the file as a valid PROBE assessment workbook. The report path validates the required `Q`, `A`, `Map`, `Scoring`, `Reasoning`, and `Additional` worksheets.
3. Open the PROBE chat UI and enter one of the prompts below. The chat selects the newest valid assessment workbook in the input folder unless a workbook filename is explicitly included in the prompt.
4. Download the PDF and/or PowerPoint links returned in the chat.

All valid PROBE workbooks are eligible, including `dummy_customer_pii.xlsx` and other privacy-test workbooks. Only Excel temporary lock files are skipped. The report still exports approved metric fields only.

## Ready-to-use prompts

### Both PDF and PowerPoint — complete report

`Generate the PROBE SRE assessment report in both PDF and PowerPoint using the latest assessment workbook. Include all available foundational, operational, outcomes, service impact, fault tolerance, failure management and resilience measurements. Show metric values, units, readiness percentages and principle scores as percentages (0–100%) only.`

### PDF only

`Create a PDF report for the latest PROBE assessment. Include foundational and operational readiness, with visual metric cards, percentage charts and measurement tables.`

### PowerPoint only

`Prepare a PowerPoint presentation for the latest PROBE assessment, focusing on outcomes, service impact, fault tolerance, failure management and resilience.`

### Named workbook

`Generate both PDF and PowerPoint reports from probe_q4_assessment.xlsx. Include all available SRE metrics and principle scores.`

### Specific scope

`Generate a PDF report for the latest assessment covering only foundational and operational readiness.`

If no report scope is recognized, the complete report is generated. If a requested category has no corresponding scored parameters in the workbook, no invented value is added.

## Data and privacy rules

- Report values are sourced from `assessment_parser.parse_workbook()` and the workbook's scoring model.
- The export includes validated metric labels, metric scores out of 10 and readiness percentages only. Principle scores are converted from the source 0–7 scale to percentages using score ÷ 7 × 100.
- Questionnaire selections, free-text reasoning, customer names, emails, phone numbers, identifiers, credentials, and raw workbook contents are excluded.
- The skill-guided PII evaluator must be ready. If it is unavailable or a metric label cannot be safely cleared, report generation fails closed.
- The report generator does not call an LLM. Visual charts and readiness graphics are rendered programmatically from validated metric data; changing the LLM model is not required for report appearance.
- Missing scores are shown as `Not measured`; no estimate is substituted. Source principle scores are normalized to percentages for display; the original workbook scoring calculations remain unchanged.
- The report uses generic filenames and generic document metadata; source workbook filenames are not embedded in exported documents.

## Output formats

- A prompt asking for PDF only creates a PDF link.
- A prompt asking for PPT/PPTX/PowerPoint only creates a PowerPoint link.
- A prompt asking for both, or not specifying a format, creates both links.

## Deployment

After replacing the files from the update package, rebuild the application:

```powershell
docker compose up -d --build
```

Check the application and privacy evaluator before testing:

```powershell
Invoke-RestMethod http://localhost:8501/health
Invoke-RestMethod http://localhost:8501/privacy/health
```
