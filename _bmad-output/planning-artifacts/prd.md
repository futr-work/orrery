---
stepsCompleted: [1, 2, 3]
inputDocuments:
  - 'docs/inputs/orrery-concept.md'
  - 'docs/inputs/api-research-2026-10-02.md'
  - 'prototype/orrery.html'
  - 'docs/inputs/sounding-prior-work.md'
workflowType: 'prd'
lastStep: 3
currentStep: 'step-04-journeys'
successStatus: 'approved-review-improvements'
successApprovedAt: '2026-10-03T00:44:18-07:00'
successApproval: 'User explicitly requested applying the five Success Criteria review improvements'
successNumericTargetsStatus: 'provisional; audit protocol and numeric limits must be selected before execution'
initializationStatus: 'complete'
discoveryStatus: 'approved'
discoveryApprovedAt: '2026-10-02T23:08:23-07:00'
discoveryApproval: 'User requested update PRD with the Party Mode suggestions'
documentCounts:
  briefs: 0
  research: 1
  brainstorming: 1
  projectDocs: 1
  prototypes: 1
projectName: 'Orrery'
implementationBaseline: 'Sounding precursor available for reuse; code not imported'
repository: 'https://github.com/hdiesel323/Orrery'
repositoryStateAtInitialization: 'empty'
createdAt: '2026-10-02T21:43:16-07:00'
sourcePrototypeSha256: '245e7fdb76131760acd582b83dfad1c6b40e40decb1ba34fc8153168018f34eb'
---

# Product Requirements Document - Orrery

**Author:** Admin
**Date:** 2026-10-02

## Executive Summary

Orrery is an SEO/AEO research and optimization platform powered by coordinated, adaptive agent swarms. A user gives it a domain, buying intent, or visibility objective. Specialized agents investigate that objective together, share evidence, and change their subsequent work as findings emerge.

The swarm is the central product mechanism. The research workspace provides persistent projects, domain and competitor context, source exploration, comparisons, and exportable findings. Hyperquery launches an investigation; Forge develops and evaluates potential improvements. The broader platform direction remains, while initial validation concentrates on one complete, bounded mission.

Orrery builds on Sounding's on-demand diagnostic, typed Jev judgments, page judge, cache and admission boundaries, and Agent Export. Those components become tools available to agents. The swarm execution layer, collection provenance, and experiment records are additional implementation work. Sounding's existing model clients and live product behavior require validation before becoming Orrery's operational baseline.

The first commercial customer segment, pilot users, pricing, detailed release scope, numeric success thresholds, and final architecture/provider selection remain open.

### What Makes This Special

#### Mission output contract

A mission returns an inspectable result containing:

- The objective, scope, and collection context.
- A supported visibility finding, or an explicit no-finding/inconclusive outcome.
- The answer and source evidence supporting the finding, with uncertainty stated.
- A specific proposed repair when the evidence justifies one.
- A verification result or a concrete verification plan.
- Execution status, consumed budget, and cost where known; estimates are labeled.

The result should help the user decide what to change and how to evaluate it. Agent activity provides context for that decision.

#### Observable swarm adaptation

The mission maintains a scoped objective, persistent tasks, shared evidence, runtime budgets, and stopping conditions. Each newly assigned or materially changed task records the finding or unresolved question that prompted it. Findings from one agent can redirect the work of others within the mission's scope and limits.

Functional responsibilities include mission coordination, buyer investigation, source/page investigation, challenge/verification, and Forge experimentation. These are capability assignments. Agent counts, model routing, runtime topology, and orchestration technology remain architecture decisions.

For example, a buyer agent encounters an outdated pricing claim. A source agent identifies the cited page, other agents inspect the current offer and affected questions, and the mission redirects work toward that contradiction. Forge develops a factual clarification, while verification evaluates what the evidence and experiment actually support.

Fetching, parsing, caching, deduplication, and budget enforcement use deterministic tools where appropriate. Agents perform interpretation and adaptive planning where those capabilities add value.

#### Evidence and collection records

Raw collection records are preserved separately from versioned interpretations. Each finding links to the query, collection interface, timestamp, raw answer, available citations, supporting passages, and verification result. Model and location context are recorded where available; unavailable metadata remains unknown.

Observations, hypotheses, and simulations have explicit statuses. Hidden retrieval or ranking mechanisms remain hypotheses unless exposed. A brand mention, a selected primary brand, a source URL citation, and a directly recommended brand are distinct observations.

Cache identity includes the relevant collection context. Cached snapshots carry a freshness policy and visible collection time. Partial collection, unavailable providers, and outdated observations must be represented honestly and must not become unsupported claims of a complete investigation.

#### Verification and Forge

Verification checks whether source evidence supports a finding; judge confidence alone does not establish correctness. Collection/schema checks, recorded-response regression tests, and live answer-quality evaluation are separate forms of evidence.

Adaptive missions are evaluated against a simpler investigation using matched objective, scope, tool access, and budget. Evaluation considers findings that survive independent source checks, unsupported claims, user actionability, and cost per useful finding. Success Criteria defines the evaluation protocol and separates approved validation requirements from provisional numeric targets.

Forge develops a specific proposed improvement and evaluates it against a recorded baseline in a controlled experiment. It records the conditions, intervention, outcome, and uncertainty, together with any additional live-validation plan. Native model API observations, consumer-surface samples, sandbox results, and observed business outcomes keep their separate meanings.

#### Product experience

Actionable findings are the primary interface: the gap, its evidence, the proposed change, and the next validation step. Users can inspect the swarm's mission map to see real task branches, status, evidence, and the observations that changed the plan. The map reflects recorded work rather than illustrative activity counts.

The broader workspace retains domains, competitors, missions, sources, and interventions, with saved comparisons and exports. Sounding's page judge and Agent Export provide starting components for page assessment and sharing an actionable record.

Missions enforce limits on work, concurrency, API calls, and spend. They stop when the objective is resolved, a limit is reached, or further work cannot produce useful evidence. Budget enforcement and cancellation must operate in the runtime. This discovery approval does not activate recurring operator work or approve publishing changes to customer sites.

## Project Classification

**Technical Type:** B2B SaaS (`saas_b2b`), delivered as a web application with an agent-swarm execution layer.

**Domain:** Marketing and search intelligence; BMAD's general-domain category.

**Complexity:** Low domain specialization under BMAD's classification, with substantial orchestration, data-quality, evaluation, and integration complexity.

**Project Context:** Extension of Sounding capabilities in the new Orrery product. Sounding supplies reusable tools; the swarm execution layer is additional work. No Sounding code has been imported.

The intended audience is professionals responsible for search visibility. Agency, in-house team, and internal pilot priorities remain product-scoping decisions. Sounding's earlier delivery exclusions inform the reuse assessment; Orrery's broader scope follows the current product direction.

## Success Criteria

Orrery validates trustworthy execution, useful user decisions, and commercial viability as separate milestones. The requirements below define how those milestones are evaluated. The 95% precision target, audit size, pilot participants, and numeric mission limits remain provisional until selected before execution.

### Validation Milestones

| Milestone | Evidence required | Decisions still open |
|---|---|---|
| Technical validation | Reproducible collection, source-supported findings, justified adaptation and stopping, enforced runtime limits, and complete execution accounting on a declared test set. | Supported interfaces, benchmark composition, minimum audit size, and numeric quality thresholds. |
| Product utility | A user can inspect a result, record an accepted or rejected action with a reason, and evaluate its usefulness in a follow-up mission. | First user segment, pilot cohort, workflow, and repeat-use target. |
| Commercial validation | Evidence that a defined buyer will pay for the workflow at a delivery cost compatible with the selected pricing and margin goals. | Buyer, willingness-to-pay method, pricing, commercial targets, and unit economics. |

Passing technical validation permits a product-utility pilot. A returning pilot user is an early utility signal; commercial validation requires its own evidence. Controlled Forge improvements and measured live visibility or business outcomes are reported separately.

### User Success

A user can understand the supported gap, inspect its evidence, and choose a specific next action without interpreting agent logs. Each useful finding addresses the mission objective and includes a justified repair or verification step.

Record whether the user accepts, rejects, or defers the action and why. The follow-up mission checks the declared outcome or resolves remaining uncertainty. An honest no-finding or inconclusive result can support a useful decision.

The first proposed utility signal is one pilot user documenting a useful decision and requesting another mission. This does not establish retention or customer-market fit.

### Business Success

Measure mission delivery cost, accepted actions, repeat use, and cost per unique useful verified finding across all attempted missions. Failed, partial, and inconclusive missions remain in the accounting population. If no useful verified findings are produced, report total cost and a zero finding count; cost per finding is undefined.

Evaluate whether adaptation adds value over a simpler investigation with matched objective, scope, available tools, collection context, and budget ceiling. Commercial success additionally requires a selected customer, willingness-to-pay evidence, pricing, and delivery economics. Revenue, margin, customer-count, and time-based targets are not yet selected.

### Technical Success

- Preserve raw collection separately from versioned interpretations, with provenance, context, freshness, and explicit uncertainty.
- Link each new or materially changed task to its triggering observation or unresolved question and its expected contribution.
- Stop when the objective is resolved, useful next work is exhausted, scope cannot support further collection, a limit is reached, or the user cancels. Record the reason.
- Enforce scope, call, token, duration, concurrency, and spend controls in the runtime, including queued work and retries.
- Represent cached, partial, failed, unavailable, no-finding, and inconclusive outcomes accurately.
- Keep Forge baselines, interventions, conditions, results, and live-validation plans inspectable.
- Validate reused Sounding components and supported collection interfaces separately from simulated fixtures.
- Preserve these distinctions in finding cards, mission maps, and exports.

### Evaluation Protocol

Freeze the evaluation plan before scored runs: mission set, finding definitions, expected issues, negative controls, supported interfaces, collection conditions, budget ceilings, minimum audit size, metric denominators, acceptance rules, and uncertainty reporting. Include ordinary cases, cases requiring adaptation, and clean or inconclusive cases requiring stopping. Keep a held-out portion for the scored evaluation.

Use reviewers who did not produce the findings and are blinded to swarm-versus-baseline identity where practical. Define the error taxonomy and an adjudication process for disagreements. Review captured answers and source passages rather than judge confidence. Record reviewer decisions and their supporting evidence.

Evaluate extraction fidelity, finding validity, known-issue coverage, and repair actionability separately. Finding precision is audited confirmed findings supported by the evidence divided by all audited confirmed findings. Known-issue coverage is correctly detected expected issues divided by eligible expected issues in the declared benchmark. Report false findings on negative controls and abstentions separately. Actionability records whether a proposed repair addresses the supported problem; observed effectiveness requires its own experiment.

Report counts, denominators, sample composition, and uncertainty alongside percentages. Related samples from the same mission or prompt family must be accounted for in the chosen sampling and uncertainty method. A 95% observed precision rate is different from a confidence bound establishing 95% underlying precision. The existing 95% target remains provisional until the audit protocol and acceptance rule are selected. [NIST's guidance on confidence intervals for proportions](https://www.itl.nist.gov/div898/handbook/prc/section2/prc241.htm) informs the statistical protocol.

Retain every attempted mission and collection attempt, including provider failures, retries, unavailable sources, and inconclusive outcomes. Define exclusions before scoring and publish excluded counts and reasons. Report ordinary, adaptive, and stopping cases separately, as well as the combined result. Deduplicate findings before counting useful results.

Compare the swarm and simpler baseline with equivalent tool access and conditions. Use repeat runs or paired frozen evidence where answer variability could affect the result. Report differences in precision, known-issue coverage, useful verified findings, elapsed time, and total cost. Include orchestration and retry costs. Declare an advantage only when the predeclared rule is satisfied.

### Evidence Completeness and Adequacy

Record completeness means required fields and links are present, with unavailable metadata explicitly unknown. Evidence adequacy means the available evidence is sufficient for the specific claim. A complete record can still be inadequate.

Every confirmed finding must meet a declared evidence requirement for its type. A citation claim requires the captured citation URL and verification against available source evidence. A recommendation claim requires the relevant captured answer passage. A brand-absence claim is scoped to the sampled answer and collection context. Private retrieval or ranking stages remain inferred unless the interface exposes them.

Unknown optional metadata is disclosed. Missing evidence essential to the claim prevents confirmation and produces a hypothesis, partial result, or inconclusive outcome. A failed source fetch alone does not establish that a citation is fabricated.

Preserve invalid citations or unsupported claims emitted by an engine in the raw observation and label their verification result. The critical-defect gate concerns Orrery fabricating evidence or presenting unsupported assertions as verified observations.

### Measurable Cost Controls

Before paid execution, configure numeric mission ceilings for calls, tokens, elapsed time, concurrency, and spend. Record the price assumptions and the source of each enforceable bound.

Reserve a trustworthy upper bound for each paid operation before dispatch. Admission checks include known incurred consumption and outstanding reservations, so concurrent work and retries cannot each consume the same remaining budget. Settle reservations against recorded usage and reconcile charges when available.

Where an enforceable spend bound cannot be established, hold the paid operation or use a verified provider-side hard cap. A cost estimate alone does not qualify as enforced spend control. Keep estimated, reserved, known incurred, billed, and unreconciled amounts distinct.

The control test set covers simultaneous requests, retry storms, limit exhaustion, elapsed-time expiry, cancellation, provider failure, and delayed charge reporting. Assert zero new admissions that breach a configured limit or occur after a recorded stop. Queued work must not dispatch after stopping; already dispatched requests may finish and remain in the ledger.

For every attempt, retain admission status, usage, reservation, cost status, and outcome without credentials. The mission reports total consumption, unresolved charges, remaining reservations, and its stopping reason.

### Measurable Outcomes

| Measure | Pilot requirement or provisional target |
|---|---|
| Record completeness | 100% of reported findings include the required record, with unknown fields explicit. |
| Evidence adequacy | 100% of confirmed findings meet the evidence requirement for their finding type. |
| Extraction fidelity | Report audited correct and incorrect extractions independently of finding precision. |
| Finding precision | Provisional target: at least 95% observed precision under the predeclared audit protocol; report sample size and uncertainty. |
| Critical evidence defects | Zero Orrery-fabricated citations, false source attribution, or hidden stages presented as observations in confirmed findings. |
| Known-issue coverage | Report detected versus eligible expected issues, omissions, false findings, and abstentions; select the acceptance threshold before scored runs. |
| Adaptation | Every declared must-adapt control case produces a justified task change linked to evidence; evaluate decision quality, not a required branch count. |
| Stopping | Every declared must-stop control case records the appropriate reason and halts new work; clean cases can finish without branching. |
| Runtime controls | Zero prohibited admissions or queued dispatches in the declared control tests, including concurrency, retries, expiry, and cancellation. |
| Accounting | Every attempted mission and paid operation is retained, including partial and failed work, with cost and reconciliation status. |
| Product utility | Provisional first signal: one user records a useful decision and requests a follow-up mission; broader adoption targets remain open. |
| Swarm advantage | Preserve baseline finding precision and improve useful verified findings or total cost per useful finding under the predeclared comparison rule. |

These measures apply to the evaluated sample and declared conditions. Live visibility improvement requires a separate comparison after an approved intervention. Commercial validation remains a separate milestone.

## Product Scope

### MVP - Minimum Viable Product

The working pilot scope retains the persistent research workspace and genuine adaptive coordination. Detailed release commitments remain open.

- A project workspace containing domain, competitor, intent, mission, and evidence context.
- One complete on-demand mission with a declared property, buying-intent family, competitor scope, and validated collection-interface set.
- Agents that share evidence, adapt tasks when justified, and stop within enforced limits.
- Initial search, page, and answer data needed by the mission, with typed judgment tools and validated Sounding components.
- Finding cards with evidence adequacy, proposed repairs, verification plans, and recorded user decisions.
- Bounded Forge experiments, saved results, and export.
- A declared baseline evaluation, adaptation and stopping controls, complete cost accounting, and honest partial/inconclusive outcomes.

Citation-specific findings require an interface exposing source evidence. Provider coverage, architecture, pilot participants, audit size, and numeric mission limits must be resolved before their corresponding live validation.

### Growth Features (Post-MVP)

Potential expansion includes engine coverage, intents, geography, languages, licensed SEO research data, connected-site analytics, historical comparisons, collaboration, and experiment reporting as collection quality, utility, and economics are validated.

### Vision (Future)

A broader research platform where bounded swarms investigate portfolio-level objectives and build project knowledge from reliable observations, interventions, and measured outcomes. Users can inspect how evidence changed the investigation and identify which improvements worked in their context.
