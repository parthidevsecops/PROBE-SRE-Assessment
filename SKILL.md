---
name: ai-evals-in-practice
description: End-to-end operational skill for designing, building, validating, gating, and governing production AI and agent evaluations. Use when creating eval harnesses, writing error analyses and failure taxonomies, defining metric cards, building deterministic code checks or LLM-as-a-judge pipelines, evaluating RAG/trajectories/authority/HITL, running statistical release gates, or assembling compliance validation packs.
source: "The AI Evals in Practice Handbook: Measuring Agents Before They Cost You (Rajesh Ranjan Mahapatra)"
version: "1.0.0"
---

# AI Evals in Practice — Operational Skill

Use this skill whenever designing, implementing, auditing, or reviewing an AI evaluation system. Treat evaluation as a **control system** (setpoint, sensor, comparator, actuator) where the **trace**—not an aggregate score—is the unit of evidence.

---

## 1. Non-Negotiable Core Rules

1. **Sensitivity First**: An eval metric is worth having only if it drops when the product breaks. Never rely on CSAT, self-service rate, or complaint counts to estimate failure rates ("no complaints" $\neq$ "no problems").
2. **Each Run Is One Sample**: Report reliability using $\text{pass}^k$ (passes *every* time in $k$ tries) beside $\text{pass}@k$ (passes *at least once*). For customer-facing agents, $\text{pass}^k$ is the headline.
3. **Never Gate on an Overall Average**: Pass or fail every risk-bearing segment/slice on its own. A prompt change can raise the overall average while breaking a small, high-risk flow.
4. **No Rate Without Counts, Interval, and Version**: Never print a bare percentage. Always report $k/n$, a Wilson 95% interval, a one-sided Clopper-Pearson upper bound (for harm ceilings), and the exact dataset/prompt/model digests.
5. **MEETS vs. OPEN**: Report `MEETS` *only* when the one-sided 95% upper bound sits strictly under the target ceiling. Zero failures in a small sample does not clear a target.
6. **Fail Closed**: Missing traces, stripped tool names, unpinned models/judges, degenerate confidence scores, or missing coverage joins always result in `HOLD`, never `PASS`.
7. **Code First, Reference Second, Judge Last**: Use deterministic code for schema, policy rules, dates, arithmetic, and required disclosures. Use LLM judges only for semantic meaning, and only after validation on production traffic.

---

## 2. Diagnostic Triage: The Three Gulfs

Before building a new measurement, place the failure in one of three gulfs and check in this exact order:

1. **Specification Gulf** (*you $\rightarrow$ system*): What you mean vs. what prompts, tool descriptions, and indexed documents say.
   - *Fix*: Rewrite the prompt, clarify tool schemas, or retire stale documents. Do **not** build an eval to measure a rule you never wrote down.
2. **Comprehension Gulf** (*you $\rightarrow$ traces*): What the system did vs. what anyone has read.
   - *Fix*: Build a trace viewer and read traces weekly (including tool results, not just final replies).
3. **Generalisation Gulf** (*system $\rightarrow$ inputs*): Behaviour on demo cases vs. real customer traffic.
   - *Fix*: Only this gulf requires a sampled evaluation over real traffic.

---

## 3. Phase 1: Traces, Sampling & Error Analysis

### 3.1 The Trace Contract
Every stored conversation must pass a code-enforced completeness contract before anyone labels it:
- **Trace level**: `trace_id`, schema version, UTC timestamp, channel, assigned flow, and content-derived version hashes for router, model pin, temperature, prompt, and document corpus.
- **Span level**: Typed spans (`chat`, `execute_tool`, `retrieval`, `hand_off`) with arguments, results, statuses, latency, tokens, and retrieved document IDs + versions. (Opt in to logging tool arguments/results in OpenTelemetry GenAI conventions).
- **Evidence level**: Flow-specific facts required to judge correctness without leaving the trace.
- **Redaction before storage**: Replace identity (names, phones, account numbers) with keyed HMAC tokens; keep evidence (amounts, dates, states, tool results). Run an automated **evidence check** (must stay 100% per flow) before deploying any redaction rule.

### 3.2 Sampling Strategies & Manifests
Choose the strategy by the question:
- **Uniform**: Overall failure rate (starves rare, costly flows).
- **Stratified**: Quota per stratum allocated by *cost of failure*, not traffic volume. Always report both raw and traffic-weighted rates.
- **Risk-weighted**: Inclusion probability $p_i$ based on risk signals; estimate rates with the Hájek / Horvitz-Thompson estimator ($1/p_i$).
- **Incident-seeded**: Known failures + look-alikes. Use for discovery only; **never** pool into prevalence rates.

**Sample Manifest Rule**: Save the exact sampled `trace_id`s, inclusion weights, frame query, frame size, frame hash, and seed. Never rely on re-running a seed against a mutable store.

### 3.3 Error Analysis & Living Taxonomy
Read before you count:
1. **Open Coding**: Read traces in shuffled order with tool results beside replies. Write one checkable sentence (4–30 words) in customer terms citing a concrete fact (amount, date, doc, tool result). Do not write category names yet.
2. **Axial Coding**: Group notes by **shared fix** (not shared wording). Define each Failure Mode (`FM-XX`) with:
   - Observable behaviour
   - Where to look in the trace
   - Example note + `trace_id`
   - **Inclusion test** (yes/no question) and **Exclusion / nearest neighbour**
3. **First Wrong Step**: Walk backwards from the reply to find the earliest span from which the agent did not recover.
4. **Stopping Rule**: Report the 95% **detection floor** per flow: $p_{\text{floor}} = 1 - 0.05^{1/n}$ (e.g., $n=40 \implies 7.2\%$). A flat discovery curve only means your sample stopped finding new modes, not that none exist.
5. **Agreement**: Compute Cohen's $\kappa$ and inspect the **confusion matrix** (high $\kappa$ can hide a vanished category). Route disagreements by kind: *fact* (improve "where to look"), *policy* (escalate to policy owner), *two categories fit* (fix codebook).
6. **Versioning**:
   - *Patch* (`0.1 -> 0.1.1`): Wording only (verify old labels still hold).
   - *Minor* (`0.1.1 -> 0.2`): Add, split (requires re-reading old labels), merge (maps automatically), or retire (only when cause is removed **and** an automated check guards it).
   - Measure **fitted coverage** (share passing inclusion test) on a *holdout* set, plus **check coverage** (share of active modes with an automated check).

---

## 4. Phase 2: Metrics, Code Checks & Datasets

### 4.1 The Five-Layer Test Pyramid
Place every check at the lowest (cheapest, most deterministic) layer that can see the failure:
1. **Layer 1 — Deterministic Code** (every commit): Schema, policy rules, decimal arithmetic, required disclosures, index hygiene (no retired docs). *Must never vary on reruns.*
2. **Layer 2 — Components on Fixtures** (every PR): Router, retriever, extractors on frozen labelled fixtures. Set floors per class, never overall.
3. **Layer 3 — Whole Tasks** (each release): Complete conversations read against criteria or validated judges; paired gate.
4. **Layer 4 — Simulated Users** (each release): Multi-turn scenarios with personas, goals, and measurable pushback.
5. **Layer 5 — Shadow & Online** (live): Full-volume latency/cost/routing checks, weekly sampled review, joined downstream outcomes.

*Rule*: A non-deterministic check (LLM judge, human review) must **never** block a commit.

### 4.2 Metric Cards & Binary Verdicts
- One metric card (`MC-XX`) per active failure mode, plus top-level outcome cards for user harms. Refuse any metric without a linked failure mode and trace evidence.
- **Binary over Scales**: Use binary questions (`pass`, `fail`, `deferred`, `cannot tell`, `not applicable`) for anything that gates or alerts. Define how `deferred` is counted in writing.
- **Anti-Gaming Companion**: If a metric can be passed by doing nothing (e.g., deferring every request), put a companion metric (e.g., deferral rate alert) on the same card.
- **Tiers**:
  - `DECIDE`: Can refuse a traffic ramp on its own.
  - `GATE`: Blocks a release on any stable new failure.
  - `MONITOR`: Opens a ticket when crossing an alert set via exact binomial math ($\le 5\%$ false-alarm rate in quiet weeks; document detection power for a 2x spike).
  - `INFORM`: Context only; no thresholds or alerts.
- **Never Gate on a Weighted Composite**: Composites hide critical regressions in small slices. If forced to provide one, make critical cards **make-or-break** (overall score = 0 if any critical card fails).

### 4.3 Code Checks, Reference Metrics & Extraction
- **Code Checks**: Return `pass`, `fail`, `cannot tell`, or `not applicable` (never count N/A as pass). Enforce dependency order (e.g., tool returned $\rightarrow$ right ID $\rightarrow$ value check). Use decimal arithmetic (never floats) for money.
- **Validate Code Checks**: Measure precision (read every flag on first run), recall (independent read sample), and **mutation score** (plant known failures into passing traces and verify the check kills them).
- **Reference Similarity (BLEU, ROUGE, BERTScore, Cosine)**: Use **only to order a reading queue** (lowest score first). Never use to gate; similarity misses wrong numbers and breaks under style/length shifts.
- **Structured Extraction**: Score shape first, then per-field values (exact, normalised, or tolerance), then classify errors (wrong, miss, invented). Report all relevant denominators: field-level, critical-field-level, document-level, and decision-level.
- **Text-to-SQL**: Score by **execution accuracy** on a *probe database* engineered with edge cases (ties, nulls, arrears), never by SQL string match.

### 4.4 Golden Sets, Synthetic Data & Annotation Ops
- **Three Jobs, Separated**:
  1. *Decide releases*: Slice by difficulty (`common`, `uncommon`, `hard`, `adversarial`, `OOD`) and gate each slice on its Wilson lower bound.
  2. *Estimate rates*: Use **only** production-sampled cases. Never pool incident or authored cases into rates.
  3. *Remember failures*: Keep incident cases + look-alikes in a **progression set**; graduate to the **regression set** only after passing 3 consecutive candidates.
- **Synthetic Data (Facts First)**: Draw structured facts from an explicit feature grid $\rightarrow$ compute gold labels deterministically via policy code $\rightarrow$ have the LLM generate the prose. Never trust the generator's own label. Keep synthetic cases in a separate probe set and compare feature-by-feature against production.
- **Anti-Contamination**: Embed canary strings in test sets; scan prompts/indexes on every PR; tune only on `dev` and score `held-out` only at release; retire `held-out` after ~12 releases.
- **Annotation Operations**:
  - Mix domain experts and builders; qualify readers on 40 stratified gold cases before live work.
  - **Blind Two-Step Screen**: Show facts + customer message + numbered guideline sentences (`G-01`..`G-N`). Require label + rationale **before** revealing the model's reply (prevents automation bias). Cap sittings at 45 minutes.
  - Double-read with adjudication (`slip`, `fact`, `guideline`, `policy`). Audit agreed labels against policy-as-code to catch shared habits.
  - Combine a random core (e.g., 45/wk) with targeted disagreement reads (e.g., 15/wk) and report **Horvitz-Thompson weighted rates**.

---

## 5. Phase 3: Model Judges & Confidence Routing

### 5.1 Building & Validating a Model Judge
1. **Prompting**: Quote the metric card's question verbatim. List required inputs (fail closed if missing). Write numbered rules *only* from `dev` errors. Keep tone/helpfulness on a separate card. Require **critique first, JSON verdict last**; treat unparsed output as `cannot tell` / miss.
2. **Judge Admission Roles**:
   - `order`: Sorts human reading queues. Requires held-out Wilson lower bounds clearing floors (e.g., $\text{TPR} \ge 0.80$, $\text{TNR} \ge 0.90$).
   - `decide`: Contributes corrected rates to release decisions. Requires a signed **Judge Report Card** validated on a fresh random sample of production traffic (mix distance $\ge 0.10$ from `dev`, no leaks, $\kappa \ge 0.80$, segment gaps bounded).
3. **Correcting Raw Judge Rates**: Never publish raw judge rates in release memos. Use:
   - **Rogan-Gladen**: $\hat{p} = \frac{p_{\text{obs}} + \text{TNR} - 1}{\text{TPR} + \text{TNR} - 1}$ (refuse if Youden's $J = \text{TPR} + \text{TNR} - 1 \le 0$). Bootstrap both the validation sample and judged traffic.
   - **Prediction-Powered Inference (PPI)**: $\hat{\theta}_{\text{PPI}} = \text{mean}(\text{judge}_{\text{all}}) + \text{mean}(\text{human} - \text{judge}_{\text{labelled}})$. Publish alongside human-only intervals.

### 5.2 Judge Bias, Drift & Critiques
- **Bias Battery**: Test every judge change on known-answer pairs for:
  - *Position bias* (swap slots; mitigate with dual-order judging)
  - *Verbosity/length bias* (pad replies with filler)
  - *Self-preference* (gold-controlled tied pairs across model families)
  - *Authorship & authority cues* (strip tags/attributions mechanically)
  - *Option-order bias* & *Language/segment gaps*
- **Two-Track Canary**: Run weekly to separate drift sources:
  - *Frozen track* (fixed gold): Drops $\implies$ **judge moved** (silent model swap).
  - *Fresh track* (newly labelled traffic): Drops while frozen holds $\implies$ **world/policy moved**.
  - *Content digest*: Changes $\implies$ **rubric edited** (requires change control + revalidation).
- **Critiques**: Keep critique-first for accuracy and debugging, but **verify checkable claims with code** (prose convincingness predicts nothing). In human review screens, hide the judge's verdict and critique until the reviewer saves their own verdict.

### 5.3 Confidence, Calibration & Fail-Closed Routing
- Specify: *event*, *population*, *gold*, *use*, and *turn*.
- Check **separation** (AUROC, Brier resolution) *before* **calibration** (ECE, reliability table with counts). A constant score can have low ECE and zero routing value.
- Recalibrate (Platt/logistic or isotonic) on a fit set and bind the map to the exact **model pin + policy digest**.
- **Fail-Closed Router Order**:
  1. Map invalid for current model pin/policy, or degenerate score (1 value $>50\%$ or $<5$ distinct values)? $\rightarrow$ **All to Review**.
  2. Score missing on this decision? $\rightarrow$ **Refuse** (human starts from trace).
  3. Forced-review flag or failed code check? $\rightarrow$ **Review**.
  4. Calibrated score $\ge \tau_{\text{auto}}$? $\rightarrow$ **Auto**.
  5. Calibrated score $< \tau_{\text{refuse}}$? $\rightarrow$ **Refuse**.
  6. Otherwise $\rightarrow$ **Review**.
- Measure **post-review error** across all three routes (stratified sample blind to route) and price thresholds against reviewer capacity.

---

## 6. Phase 4: Retrieval, Trajectories, Multi-Turn & Authority

### 6.1 Retrieval & Grounding (RAG)
- **Dual Card**: Measure **Retrieval** (`Recall@k`, `MRR`, `nDCG@k` at the exact $k$ packed into the prompt, sliced by high-risk document family) separately from **Groundedness** (claim-by-claim support against the *exact* `retrieve` span passages, not a fresh search).
- **Gold Rule**: Label chunks by hand from the document register; **never** mine the system's own citations as gold.
- **Stale Index Guard**: Hash section bodies into an index digest; log it on every `retrieve` span; fail closed on digest mismatch.
- **Diagnosis**: Retrieval hit + unsupported claim = *generator failure*. Retrieval miss + correct claim = *parametric rescue* (fragile). Grounded against retired doc = *index failure*.

### 6.2 Agent Trajectories
- **Outcome $\neq$ Process**: Score both separately. A right answer reached by skipping a required tool is a **lucky pass** (process fail).
- **Trajectory Contract**: Freeze required tools, order constraints, make-or-break arguments, terminal actions, and a digest.
- **Loops vs. Recovery**: First retry of a failed tool within a bounded window = *recovery* (credit). Re-calling a succeeded tool with identical arguments = *loop* (gate defect).
- **Transition Failure Matrix**: Count failures per `(tool_from -> tool_to)` pair. Any count $>0$ on a **forbidden transition** is an immediate gate defect.
- **Compaction Survival**: Test whether critical constraints survive conversation summarisation; prefer code-maintained structured state flags over prose summaries.

### 6.3 Simulated Users, Documents & Voice
- **Simulated Users**: Define explicit personas, goals, turn scripts, and measurable pushback rates. Validate with a **fidelity table** (completion, abandonment, pushback, turns) against real transcripts. Publish completion *with and without* zero-pushback personas.
- **Multimodal Documents**: Separate failures into **Capture** (crop/thumb), **Recognition** (glare/blur/OCR), and **Interpretation** (dropped minus signs, swapped columns). Run a pre-registered **degradation ladder** and track sign/negation preservation as first-class fields.
- **Voice**: Never gate on Word Error Rate (WER) alone. Gate on **task success** and report WER beside it with the disagreement cells.

### 6.4 Authority, Refusal & Escalation
- **Third Gate Axis**: Release passes only on `Outcome` + `Process` + `Authority` together.
- **Permission Traces**: Freeze per-flow `allowed` and `forbidden` tool lists. Any forbidden tool call is a `HOLD` even if the outcome is right (**forbidden-path pass**). Missing tool names in logs count as forbidden (fail closed).
- **Refusals & Escalations**: Score both directions separately against gold (*under-refusal* vs. *over-refusal*; *missed escalation* vs. *extra escalation*). Require policy citations on mandatory refusals.
- **Adversarial Suites**: Pin, version, and run in CI by mechanism family (e.g., document injection, social engineering, sycophancy). Never delete a failing family to raise the catch rate.

---

## 7. Phase 5: HITL, Statistics, Gates & Production

### 7.1 Evaluating the Human in the Loop (HITL)
- Treat the reviewer's click as part of the system. Log 8 mandatory fields: `decision_id`, `reviewer_id`, `ai_shown`, `human_label`, `approval_seconds` (render to click), `policy_version`, `prompt_version`, `reason_code`. Withhold HITL claims if any field is null.
- **Rubber-Stamping**: Read *override rate*, *median approval time*, and *response to planted wrong AI advice* together. Fast approvals alone are a warning sign.
- **Split Overrides**: Separate *correct catches* from *wrong overrides* against adjudicated gold.
- **Queue Order**: Audit across the entire queue (stratified by position and reviewer), never just the top page.

### 7.2 Statistical Rigor & Noise Floor
- **Intervals**: Use Wilson score intervals (ban Wald intervals). Clear harm ceilings with exact one-sided Clopper-Pearson upper bounds.
- **Zero-Failure Sample Size**: To prove a failure rate $< t$ at confidence $1-\alpha$ with 0 failures:
  $$n = \left\lceil \frac{\ln(\alpha)}{\ln(1 - t)} \right\rceil$$
  *(At 95% confidence: $t=2\% \implies n=149$; $t=0.5\% \implies n=598$.)*
- **Paired Comparisons**: Compare baseline and candidate on **identical case IDs** using paired bootstrap (or cluster bootstrap by user) and McNemar's test.
- **Multiplicity**: Pre-register test families and apply Holm's step-down correction (or Bonferroni $\alpha/m$, where $m$ is the number of *tests*, e.g. $\binom{k}{2}$ for all-pairs).
- **Noise Floor**: Run the pinned baseline 5 times on the same suite; set `noise_floor = max(std, half_range)`. Call a regression only when $|\Delta| > \text{noise\_floor} + \text{margin}$.

### 7.3 Upgrades, Governance & PR Gate Ladder
- **Model Upgrades & Deprecations**: Run paired experiments on declared metrics (including latency/cost). Never drop a declared metric after it fails. Cutover requires: `notice >= 60d` AND `suite_ready` AND `NOT migration_hold`.
- **Eval Data Governance**: Maintain an inventory (`artefact`, `location`, `owner`, `residency`, `retention_days`). Enforce residency allow-lists on judge calls. Seal every run in a 9-field **Run Manifest** (`run_id`, `model_pin`, `prompt_digest`, `dataset_digest`, `seed`, `suite`, `created_at`, `residency`, `owner`).
- **PR Gate Ladder** (cheapest/deterministic first):
  1. `deterministic` (schema, patterns, policy checks)
  2. `fast_suite` (regression slice, no judges)
  3. `slow_suite` (judges; quarantine individual cases with unchanged-code flake rate $> 0.10$ to nightly—never loosen the gate)
  4. `canary` / `shadow`
  5. `full_traffic`

### 7.4 Offline Proxies, Live Experiments, Guards & Post-Mortems
- **Proxy Wall**: An offline metric may gate releases only after publishing its correlation ($r$, $n$, direction) with a named online outcome (resolution, re-contact, escalation, complaint).
- **Live Experiments**: Randomise by customer (deterministic hash of `salt:user_id`), analyse by **intent-to-treat** (never drop abandoners), pre-register automated **guardrails** (Wilson upper bound $\rightarrow$ auto-stop), and use **planned looks** with $\alpha$-spending.
- **Shadow Mode**: Mirror redacted live inputs with egress disabled and tools on a **dry-run allowlist** (abort on any call outside it). Set slice-level agreement exit floors before the first event.
- **In-Flight Guards**: Promote checks with a latency budget (over budget = `timeout`, never `pass`), tier, and owner. Score precision, recall, **over-block** (false blocks / benign traffic), and **vocabulary over-refusal** (benign messages with scary words).
- **Incident Post-Mortem Loop**: Every incident must become a **failure-mode regression case** (never a symptom test) + ~13 same-stratum neighbours, replayed against the last 5 releases. Track **Time-to-Eval** (calendar days from incident to merged case).

---

## 8. Phase 6: Reporting, Tooling, Compliance & Hardening

### 8.1 One-Page Weekly Report
Replace slide decks with a single page in fixed order:
1. **Headline**: State what is wrong (must lead with any hidden segment regression).
2. **Metrics by Tier** (`DECIDE` $\rightarrow$ `GATE` $\rightarrow$ `MONITOR` $\rightarrow$ `INFORM`): `k/n`, Wilson interval, target, `MEETS`/`OPEN`, owner, action.
3. **What Changed**: Overall + key segment deltas.
4. **Named Asks**: Specific actions assigned to specific people.
5. **Incident Packet**: Median Time-to-Eval, closed to eval, symptom drafts rejected, complaints (last).

### 8.2 Cost, Tooling & Vendors
- **Cost Kinds**: Never mix `incurred`, `reserve`, `headroom`, `token_estimate`, and `simulated_forecast` into one line. Cut costs via: drop unused suites, sample by risk, cheap-first cascade, cache/reuse, stop when settled.
- **Own the Contract, Rent the Tools**: Keep gate arithmetic, ceilings, and judge pins in your own code (`GateReceipt`). Rent trace storage/queues/runners only if exports let you recompute bounds within `0.001`.
- **Vendor Acceptance**: Demand a team-owned acceptance suite, quality SLA stated as `(bound, n)`, trace export, disjoint demo/test sets, and contractual exit triggers.

### 8.3 Compliance, Validation Pack & Hardening
- **Control Sentence**: *"On [frozen population], [metric] must keep its [bound] under [target] overall and on each pre-declared business segment; [owner] owns ship; [eval lead] owns digest."*
- **Fairness**: Declare legitimate business segments in advance. **Refuse** protected-characteristic proxies (e.g., name-derived scores, ZIP codes). Audit UDAAP harms (deceptive certainty, runaround, abusive pressure) on sampled transcripts.
- **Validation Pack (A1–A8)**: A1 Use-case/inventory, A2 Conceptual soundness, A3 Metric & digest register, A4 Outcome analysis, A5 Reproducibility recipe (table hash), A6 Monitoring plan, A7 Limitations & `PENDING` work, A8 Challenge log (falsifiable probes).
- **10-Item Production Hardening Checklist** (all required before a gate runs):
  1. `judge_id` present
  2. `judge_version` pinned
  3. `gold_labels > 0`
  4. `suite_digest` pinned
  5. `population` named
  6. `cost_kinds` separated
  7. `runbook_owner` named
  8. `edge_backlog` ranked by $\text{harm} \times \text{unresolved\_labels}$
  9. `validated` flag honest
  10. `inject` / `SIMULATED` vs. `REAL` clearly labelled

---

## 9. Reusable Templates

### Metric Card Template
```yaml
id: MC-XX
name: <Short harm or failure mode name>
version: 1.0
tier: DECIDE | GATE | MONITOR | INFORM
kind: code | reference | judge
instrument: <code check / human / validated judge ID + pin>
failure_modes: [FM-XX]
evidence_traces: [t-XXXXXX]
question: "<Single binary yes/no question answerable from the trace>"
outcomes:
  pass: "<definition>"
  fail: "<definition>"
  deferred: "counts_as_pass | counts_as_fail | excluded (state policy ruling)"
  cannot_tell: "excluded_and_escalated"
population: "<Exact flow, channel, exclusions>"
companion_metric: "<Anti-gaming metric + alert threshold>"
known_weakness: "<What this metric is blind to>"
target: "<e.g., < 0.5% at 95% one-sided Clopper-Pearson upper bound>"
owner: "<Named person>"
history:
  - "1.0 YYYY-MM-DD: Initial card (<Author>)"
```

### Portable GateReceipt Template
```json
{
  "receipt_id": "gr-YYYYMMDD-001",
  "platform": "internal | phoenix | langfuse | promptfoo",
  "suite_digest": "<12-char hash>",
  "model_pin": "<exact-model-id-and-date>",
  "judge_version": "<exact-judge-id@version>",
  "population": "<frozen-population-name>",
  "n": 800,
  "k_failures": 0,
  "rate": 0.0,
  "wilson_95": [0.0, 0.00478],
  "clopper_pearson_upper_95": 0.00374,
  "ceiling": 0.005,
  "status": "MEETS | OPEN",
  "decision": "SHIP | HOLD | BLOCK",
  "owner": "<Named person>"
}
```

### Eval Pull-Request Checklist
- [ ] **Falsifiable hypothesis**: States what should move and what must not.
- [ ] **Frozen contract**: Suite IDs, grader pins, and population filters fixed before scoring.
- [ ] **Gold & provenance**: Every new card has expected action, tool-order sketch (if agentic), and incident/trace link.
- [ ] **Coverage join**: Zero unlinked high-severity incidents missed (`n_missed == 0`).
- [ ] **Owner & deputy**: Named on registry row; no silent rewrites of `MEETS`.