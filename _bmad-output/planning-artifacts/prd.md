---
stepsCompleted: [1, 2]
inputDocuments:
  - 'docs/inputs/orrery-concept.md'
  - 'docs/inputs/api-research-2026-10-02.md'
  - 'prototype/orrery.html'
  - 'docs/inputs/sounding-prior-work.md'
workflowType: 'prd'
lastStep: 2
currentStep: 'step-03-success'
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

Adaptive missions are evaluated against a simpler investigation using matched objective, scope, tool access, and budget. Evaluation considers findings that survive independent source checks, unsupported claims, user actionability, and cost per useful finding. Numeric acceptance thresholds will be established in Success Criteria.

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
