---
stepsCompleted: [1, 2, 3, 4, 5, 6, 7]
stepsSkipped: [5]
inputDocuments:
  - 'docs/inputs/orrery-concept.md'
  - 'docs/inputs/api-research-2026-10-02.md'
  - 'prototype/orrery.html'
  - 'docs/inputs/sounding-prior-work.md'
workflowType: 'prd'
lastStep: 7
currentStep: 'implementation-mvp'
planningStatus: 'superseded-by-user-request-for-immediate-mvp'
planningStoppedAt: '2026-10-03T14:08:10-07:00'
projectTypeRequirementsStatus: 'approved'
projectTypeRequirementsApprovedAt: '2026-10-03T13:26:45-07:00'
projectTypeRequirementsApproval: 'User selected C to save the B2B SaaS requirements and continue'
launchModelStatus: 'invite-only pilot remains a working recommendation; commercial launch model open'
innovationStatus: 'approved'
innovationApprovedAt: '2026-10-03T12:21:51-07:00'
innovationApproval: 'User selected C to save the innovation analysis and continue'
innovationMarketNoveltyStatus: 'hypothesis; not established'
innovationSourceReviewDate: '2026-10-03'
domainRequirementsStatus: 'skipped'
domainSkipReason: 'General low domain complexity; no specialist customer industry selected; BMAD optional-step rule'
journeyStatus: 'approved'
journeyApprovedAt: '2026-10-03T11:42:18-07:00'
journeyApproval: 'User accepted all six review improvements with Y and selected C to save'
journeyCount: 7
journeyPersonasStatus: 'fictional illustrations; first customer segment remains open'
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

## User Journeys

These personas are fictional illustrations grounded in the agreed product direction. The first customer segment remains open; the SEO-lead example can be adapted for an agency analyst or an internal operator. Roles describe responsibilities and access boundaries rather than separate products or a fixed runtime topology.

### Journey 1: Maya, SEO Lead — From an Empty Project to a Useful Decision

Maya has healthy page-audit results but cannot explain why buying answers favor a competitor. She starts an empty project, enters her domain, confirms the brand identity, and describes the buying intent and audience. She reviews suggested competitors and source context, distinguishes supplied information from collected evidence, and checks available answer coverage and mission limits before launching Hyperquery.

An initial price-based explanation is challenged by source verification. Shared evidence changes the question, and the coordinator redirects work toward a targeted follow-up. Maya can inspect the triggering observation and why the plan changed. Where a gap is supported, its finding links the captured answer, source passages, collection context, and remaining uncertainty; unsupported explanations stay unconfirmed.

Maya reviews findings by relevance to her objective, evidence adequacy, and expected action effort. She selects a useful next action, records her reason, and saves or exports the result. Her breakthrough is a decision she can explain and verify.

**Requires:** guided project setup, confirmed brand context, scoped mission launch, coverage and limits, challenged hypotheses, observable coordination, finding prioritization, evidence inspection, and recorded decisions.

### Journey 2: Maya — Leave, Return, Recover, or Stop

Maya leaves the app while her explicitly launched mission runs within its original limits and deadline. Returning or reconnecting restores the same mission and its accounting. A repeated launch submission identifies the existing request rather than duplicating paid work; a deliberate new investigation has its own scope and limits.

A provider becomes unavailable and a source cannot be verified. Orrery preserves completed evidence and shows missing coverage, unresolved claims, consumed budget, and pending charges. Maya can stop remaining work or request a bounded follow-up for the missing portion. Queued work stops; dispatched requests remain accounted for. The follow-up links to the original evidence and applies freshness rules.

When adequate collection finds no supported issue, the mission ends with a scoped no-finding result and its reason. Maya can distinguish a clean outcome from an inconclusive one and decide whether more investigation is worthwhile.

**Requires:** durable mission identity, leave-and-return status, duplicate-launch prevention, honest partial outcomes, evidence adequacy, cancellation, complete accounting, linked follow-up, freshness, and justified stopping.

### Journey 3: Jamie, Content Owner — Test a Candidate before Choosing Implementation

Jamie receives Maya's selected finding with its supporting sources and a versioned candidate edit. The handoff links the finding, proposed passage, rationale, and verification plan. Jamie checks the factual claims, revises or rejects unsupported copy, and separately approves a candidate for a bounded Forge test.

Forge records the candidate version, baseline evidence, collection conditions, outcome, and uncertainty. Jamie reviews positive, unchanged, negative, or inconclusive results. An unsuccessful test can lead to revision, rejection, more evidence, or keeping the existing content. Each decision and subsequent test remains linked.

A promising controlled result informs a separate implementation decision. If the team proceeds, Jamie publishes through its existing content process and records the deployed change and date. An explicitly requested follow-up evaluates the declared live outcome. If that outcome is unclear or adverse, the team can hold, revise, or restore the content through its normal process, recording its reasoning. Sandbox and live outcomes retain their distinct meanings.

**Requires:** linked and versioned repair records, factual review, separate test and implementation decisions, bounded experiments, negative-outcome paths, implementation history, and live verification.

### Journey 4: Rowan, Workspace Owner — Govern Access and Mission Spending

Rowan is responsible for team access and research spending. Rowan assigns appropriate workspace permissions, reviews available collection capabilities, and configures mission policies and numeric limits. Users see coverage, applicable limits, and cost information before launching.

As work branches, Rowan can inspect reservations, known consumption, billed amounts, and unresolved costs. Retries and concurrent tasks must fit the remaining limits. An operation without an enforceable spend bound is held with an explanation. Rowan can stop a mission and inspect final accounting while customer administration remains separate from platform operations.

**Requires:** scoped workspace access, capability availability, configurable policies, cost disclosure, reservations and reconciliation, mission controls, and inspectable accounting.

### Journey 5: Casey, Platform Operator — Recover from a Capability Outage

Casey sees a collection capability failing across active missions and wants to restore service without uncontrolled retries or lost evidence. Within authorized platform access, Casey investigates the failure and suspends affected admissions when needed. Completed observations, partial outcomes, reservations, and pending charges remain visible.

After recovery, Casey verifies capability availability and reconciles outstanding accounting. Active missions can continue only within their existing authorization, limits, deadline, and declared retry policy. Completed or cancelled missions stay terminal; further collection uses an explicitly requested bounded follow-up.

The operational resolution is traceable: what failed, what was suspended, what recovered, which missions were affected, and which consumption remains unresolved.

**Requires:** separate platform permissions, scoped capability health, safe admission suspension, bounded recovery, preserved mission states, retry controls, and reconciliation.

### Journey 6: Sam, Support Operator — Correct a Disputed Interpretation

A user reports that a result appears to treat a brand mention as a citation, although the captured link points to a retailer. Sam receives authorized access to the affected mission and inspects the exact answer snapshot, collection context, interpretation version, citations, and verification record.

Sam checks whether presentation, extraction, or interpretation caused the confusion. A correction is reviewed and linked to the prior version while raw observations stay intact. Dependent proposed edits or experiment conclusions are identified for review. An unavailable source keeps the relevant claim unresolved.

The user receives an explanation grounded in the same evidence. Stored records support reproduction where feasible; new collection requires its own bounded mission.

**Requires:** scoped support access, traceable snapshots and interpretations, precise labels, reviewed corrections, dependency links, uncertainty preservation, and support-ready export.

### Journey 7: Devon, Integration Engineer — Preserve Meaning across an Export

Devon wants to pass the investigation into an existing content or analysis workflow. Devon exports an authorized machine-readable record containing mission and finding identities, interpretation versions, source evidence, collection dates, candidate edits, tests, and any implementation or follow-up records.

The receiving workflow preserves partial, inferred, sandbox, and live-result labels. Disputed, unsupported, or stale claims are routed for review. A static export remains an identifiable snapshot; a later correction has a linked version rather than silently rewriting the exported history. Further investigation declares its own scope and budget.

The handoff preserves the research chain. Customer-facing APIs, webhooks, direct CMS integrations, and automatic publishing remain separately scoped expansion options.

**Requires:** stable export structure, linked identities and versions, provenance and status preservation, scoped permissions, and downstream review.

### Journey Requirements Summary

| Journey | Capabilities revealed |
|---|---|
| First useful decision | Empty-project setup, confirmed brand context, mission scope, coverage, adaptive coordination, prioritization, evidence, and decisions. |
| Leave, return, or recover | Durable mission identity, duplicate prevention, partial outcomes, cancellation, accounting, follow-up, freshness, and stopping. |
| Content review | Versioned candidates, factual review, separate test and implementation decisions, experiments, negative outcomes, and live verification. |
| Customer administration | Workspace permissions, policies, availability, cost disclosure, reservations, accounting, and mission controls. |
| Platform operations | Capability health, safe admission suspension, bounded recovery, terminal-state preservation, and reconciliation. |
| Support and disputes | Scoped inspection, exact snapshots, reviewed corrections, dependent-result review, and preserved raw observations. |
| Export consumption | Structured records, linked versions, provenance, permissions, status preservation, and explicit extension boundaries. |

The shared record connects finding, candidate edit, baseline, experiment, implementation, and follow-up outcome. A first pilot may have one person perform several roles with appropriate permissions. These journeys retain the broader research workspace while proving one complete bounded investigation-to-decision-to-verification workflow.

## Innovation & Novel Patterns

### Detected Innovation Areas

Orrery's proposed differentiation is an evidence-driven investigation and verification loop inside a persistent SEO/AEO research workspace. Workflow automation and AI agents match BMAD's B2B SaaS innovation signals. These are hypotheses to validate, not claims of market-first novelty or implemented capability.

- **Adaptive investigation:** buyer and source investigations share observations, challenge explanations, and redirect subsequent work within a mission's scope and limits. The useful output is a supported decision with inspectable reasoning.
- **Claim-level verification:** each explanation links supporting and conflicting evidence, unresolved questions, and the observations that changed the plan. Hidden retrieval mechanisms remain hypotheses unless exposed.
- **Controlled Forge experiments:** compare a specific factual candidate passage with a frozen baseline under declared conditions. A competitor passage can be examined in the controlled corpus as a displacement probe. Keep positive, unchanged, negative, and inconclusive results; evaluate live effects separately.
- **Outcome-informed project research:** future explicitly launched missions can reuse relevant verified findings, rejected explanations, interventions, and measured outcomes with their provenance, versions, freshness, and collection context. Reuse is distinct from unverified model learning or automatic recurring work.

### Market Context & Competitive Landscape

Public vendor documentation was reviewed on October 3, 2026:

| Product | Advertised overlap with Orrery |
|---|---|
| Semrush | AI visibility measurement, competitor analysis, prompt discovery and tracking, strategic recommendations, and AI crawler checks. [AI Visibility Toolkit](https://www.semrush.com/kb/1493-ai-visibility-toolkit) |
| Profound | AEO agent workflows combining visibility data, AI models, collection and content tools, with conditional branches and iterations. [Agents overview](https://help.tryprofound.com/articles/9762251986-agents-overview) |
| Peec AI | Source analysis, competitive gaps, prioritized actions, and guidance for owned and external content opportunities. [Actions](https://peec.ai/product-actions) |

These sources establish advertised capabilities, not independently tested performance or a complete competitor inventory. Public documentation does not establish that competitors lack Orrery's proposed capabilities.

The working differentiation hypothesis is that coordinated, source-checked investigations and controlled intervention records can produce better supported decisions within a bounded cost. Prompt expansion, branching, recommendations, and an agent interface alone do not establish a market advantage. Commercial differentiation and the first buyer remain to be validated.

### Validation Approach

Use the approved Success Criteria protocol: a predeclared held-out mission set, independent source review, matched tools and scope, equivalent budget ceilings, and transparent accounting across every attempt.

Include cases requiring challenged hypotheses and adaptive task changes, alongside ordinary, clean, unavailable-source, and must-stop controls. Evaluate extraction fidelity, finding validity, known-issue coverage, actionability, and cost separately. Preserve disagreements, exclusions, failures, and uncertainty.

Forge tests must freeze the baseline, candidate version, corpus or collection conditions, intended outcome, and acceptance rule. Use repeat samples where answer variability matters. A sandbox delta establishes only the tested result; an implemented change needs its own declared live comparison.

Demonstrate a user selecting an action and reviewing a follow-up outcome. Technical validation, product utility, and willingness to pay remain separate milestones. Numeric audit and mission limits must be selected before the corresponding scored or paid execution.

### Risk Mitigation

- Keep collected text as evidence; authorized mission scope and runtime controls govern actions.
- Prevent confident but unsupported interpretations from becoming confirmed findings. Retain raw observations and reviewed interpretation versions.
- Bound coordination, retries, branching, calls, duration, and spend. Stop when further work lacks justified value or usable evidence.
- Validate collection interfaces before claiming coverage. Preserve distinctions between native API observations, consumer-surface samples, sandbox tests, and live outcomes.
- If the swarm fails the matched-baseline gate, report that result, narrow work to justified adaptive tasks, improve the coordination policy, and defer expanded coverage until quality and delivery economics are demonstrated.
- Preserve the useful Sounding diagnostic, page-judge, and export tools while validating the additional swarm layer. A simulation remains labeled until operational behavior is verified.

## B2B SaaS Specific Requirements

### Project-Type Overview

Orrery is a web-based B2B SaaS research workspace whose core mechanism is coordinated, adaptive investigation. The proposed first validation setup is an invite-only pilot with isolated workspaces, explicit entitlements, and manual billing where needed. This is a working recommendation; the first buyer and commercial launch model remain open.

The requirements below derive from the approved journeys. Role bundles, pricing, quotas, provider selection, and physical storage or execution topology remain design and scoping decisions.

### Technical Architecture Considerations

A mission is durable server-side work with an explicit identity, workspace/project scope, authorization, evidence records, and finite runtime limits. Leaving the UI or reconnecting restores the same mission. Repeated submission must not duplicate paid execution; a deliberate new mission has its own identity and limits.

Every agent task and tool call inherits the applicable data scope and mission budget. Deterministic controls enforce admission, concurrency, retries, cancellation, deadlines, entitlements, and spend bounds. A subscription entitlement does not override a stricter workspace, mission, or platform limit.

Preserve raw collection separately from versioned interpretations, linked repairs, experiments, implementation records, and follow-up outcomes. Cache reuse respects collection context, freshness, source access, and the workspace boundary. Each interface preserves the distinction between native model observations, consumer-surface samples, sandbox experiments, and live outcomes.

Storage technology, orchestration framework, identity provider, billing system, and deployment platform are architecture decisions. Validating reusable Sounding tools does not automatically select its historical hosting stack.

### Tenant Model

Use the workspace as the proposed logical tenant and authorization boundary. A workspace contains projects representing brands or domains; projects contain missions, evidence, findings, and interventions. A user may belong to multiple workspaces through explicit memberships.

Private prompts, customer context, interpretations, exports, and job/accounting records remain within their authorized workspace and project. Agent coordination shares evidence only within that scope. Reusing public source material must respect applicable access and licensing without exposing another customer's private context.

Project access can be narrower than workspace membership where the selected workflow requires it. Agency client sharing needs explicit project permissions; membership alone does not imply access to every client project. Signed-in identity and server-side authorization govern every read, write, job, and export.

A pilot may have few workspaces while still validating isolation. Physical database separation is not selected here.

### Permission Matrix

These are proposed capability bundles; one pilot user may hold several.

| Capability bundle | Permitted responsibilities | Data/access boundary |
|---|---|---|
| Workspace owner/admin | Manage membership, projects, policies, entitlements, and authorized connections; inspect mission accounting. | Owned workspace; platform operations require separate authority. |
| Researcher/analyst | Create scoped investigations, launch permitted missions and Forge tests, inspect findings, record decisions, and export permitted results. | Assigned workspace/projects and configured execution limits. |
| Reviewer/content owner | Check factual claims, review candidates and experiments, approve or reject edits, and record implementation decisions. | Assigned records; paid execution requires an explicit execution capability. |
| Viewer/export recipient | Read assigned evidence and results; export when separately permitted. | Authorized records only. |
| Support operator | Inspect a granted mission, diagnose disputes, propose reviewed interpretation corrections, and identify dependent results needing review. | Explicit support scope; raw observations remain preserved while retained. |
| Platform operator | Manage capability availability, admission controls, operational recovery, and reconciliation. | Authorized operational metadata; customer evidence access requires separate permission. |

Evaluation independence is established by the review protocol, not by a role label. Membership changes, connection changes, launches, cancellations, exports, and reviewed corrections retain an audit record. Agents cannot grant themselves permissions or enlarge their own budgets.

### Subscription Tiers and Entitlements

For the working pilot proposal, use a configurable entitlement profile rather than committing to a public pricing table. Candidate limits include workspace/project count, seats, supported collection capabilities, execution consumption, and retention/export access. Numeric allowances are not yet selected.

Future commercial tiers require the chosen buyer, willingness-to-pay evidence, delivery cost, and margin goals. Tier names, prices, included quotas, overage rules, trial terms, and upgrade/downgrade behavior remain open.

Track customer entitlements separately from provider consumption, reservations, estimates, and reconciled charges. Cost estimates must not be presented as billed amounts. Automated checkout and subscription billing depend on the selected release model; the invite-only pilot recommendation does not require a payment-provider integration.

### Integration List

| Integration area | Proposed requirement and boundary |
|---|---|
| Search and answer collection | Validate the minimum interfaces needed for the chosen mission. Retain raw answers, available sources, context, and honest partial/unavailable status. |
| Page/source extraction | Collect the passages required to support the claim from supported, authorized sources. Preserve source identity and collection time. |
| Judgment and page assessment | Validate useful Sounding/Jev capabilities and typed output semantics. Judge confidence alone does not confirm a finding. |
| Evidence exports | Provide scoped Markdown and machine-readable records with identities, versions, provenance, and verification status. |
| Connected-site analytics | Growth candidates include Search Console and GA4 for separately defined live validation, subject to customer authorization and selected scope. |
| Customer API, CMS, and webhooks | Separately scoped expansion options. Existing content processes can implement an approved edit and record its deployment. |
| Identity and billing | Identity and entitlement enforcement are required; vendors and automated billing scope remain unselected. |

The existing API research is a candidate inventory, not an approved vendor list or evidence of account access. Confirm interface behavior, source/citation semantics, access, terms, rate limits, and enforceable costs before enabling a provider. Provider credentials stay server-side and out of prompts, evidence, application logs, and exports.

### Data Handling and Compliance Requirements

Define ownership, access, retention, deletion, export, and source-licensing policies for customer data. Immutable evidence means preserving original observations while retained; it does not establish indefinite retention. Deletion or expired access must have declared behavior for dependent findings and verification records.

Minimize unnecessary personal data and preserve an audit trail appropriate to the selected scope. Authorized customer connections must have defined grants and revocation behavior.

Customer industry, launch jurisdictions, data residency, enterprise identity requirements, contractual obligations, and assurance/certification needs remain decisions for the selected buyer and release. These requirements do not establish legal compliance or a certification claim. Revisit the domain assessment if a specialized customer industry is selected.

### Implementation Considerations

Start with the approved complete bounded mission, its decision and verification handoffs, tenant isolation, access controls, durable execution identity, and cost accounting. Validate the proposed permission bundles against the seven journeys and test the denied-access and duplicate-execution boundaries.

Choose the initial collection interfaces, numeric limits, entitlement profile, data policies, and release model before their corresponding live or paid execution. Validate reused Sounding components independently of simulated fixtures.

Keep the broader research workspace and adaptive coordination central. Expand collection coverage, commercial tiers, analytics connections, and automated integrations when quality, user utility, and delivery economics support them.
