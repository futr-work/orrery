# Orrery systems review — October 16, 2026

Scope: the current local tool at source commit `d45b98e`: public crawl,
recommendations, research, Forge, knowledge guidance, worker handoff, publication
readback, measurement, user interface, persistence and test evidence. This review
applies Iceberg, CausalLoop, FindArchetype, FindLeverage and ConceptMap. It proposes
updates; it does not implement the proposed product changes or authorize external
publication, hosted workers, provider spending or recurrence.

## Decision

Finish one trustworthy improvement loop before expanding the agent fleet.
Orrery already has useful collection, safety, persistence and review mechanisms.
The next constraint is the connection between them: the same target, question,
revision, acceptance condition and outcome must survive the entire journey.

The proposed product goal is **help an operator deliver a defensible page change,
verify the intended result, and learn what to do next**. Recommendation counts,
model calls, positive brand mentions and passing interaction tests are supporting
signals, not substitutes for that goal.

## What was verified

- Source inspection across the Python services, plain JavaScript interface,
  worker scripts and tests; three bounded independent read-only review lanes.
- Seven offline counterexamples reproduced against pure functions or temporary
  SQLite. No model calls, customer-data edits or publications were needed.
- Existing growth/worker tests pass despite the reproduced gaps. This supports
  keeping their useful coverage while adding semantic and lifecycle invariants.
- A read-only snapshot of the existing pilot database contained 6 project
  records, 12 scans (7 completed, 5 partial), 11 missions (8 completed, 2 failed,
  1 budget-exceeded), 7 growth cycles (5 awaiting human review, 2 held), and
  1 brief. It contained no analytics imports, approvals, publication records or
  evaluations. Briefs and cycles can describe the same job; do not add these
  counts and call the result distinct unfinished improvements.
- The local HTTP server was unavailable at inspection. It was restarted once
  using the same saved pilot database; `/api/health` then returned `ok: true`.
  This did not activate a scheduled service or configure a model account.
- October 12 QA evidence records 48 browser journeys, 224 Python tests and 43
  client checks. Those are dated functional/interaction results with provider
  and publication fixtures. They do not establish October 16 runtime health,
  independent usability, live search visibility or commercial value.

Runtime counts describe the inspected pilot database, not every possible data
directory, an external CMS or the hosted Grok computer. No external publication
history was audited. Lack of in-app outcomes is not proof that no work occurred
outside Orrery, and it does not by itself prove why a user stopped at a stage.

## Iceberg: why local improvements can leave the product confusing

**Events.** The conversation repeatedly moves from a confusing dashboard to a
missing end-to-end capability, a new workflow, another usability repair and a
request for proof. The October 12 interaction repairs are real and remain in
the source; this review does not reopen them as unfixed defects.

**Pattern.** New capabilities accumulate faster than the visible connection from
finding to verified result. The inspected database shows collected evidence and
draft inventory, with no recorded outcome loop completed. This is an observed
inventory pattern, not measured arrival rates or proof of operator overload.

**Candidate structures.**

1. The UI groups capabilities and record types, while the operator supplies the
   cross-workflow plan and remembers the next action.
2. Research produces rapid feedback; publishing and comparable analytics require
   external coordination and slower observations.
3. Completion proxies can pass without adequate target-specific proof. A green
   local result can therefore reinforce the wrong next decision.
4. A worker revision and its measurement record advance in separate transactions;
   retries and relevant source changes do not preserve one consistent lifecycle.

Removing a single awkward label leaves these generators intact. Fixing labels
is still useful; the structural follow-up is a visible, linked improvement path
with defensible acceptance conditions.

**Mental-model hypothesis.** The build history is consistent with treating
"another capability exists" and "the scripted path passes" as sufficient progress
toward a useful product. That is an inference about the system's emphasis, not a
claim about an individual's beliefs. The counterexample is equally important:
the product documents already distinguish technical, utility and commercial
validation. The task is to make that distinction govern everyday decisions.

**Alternative explanations to test.** The operator may simply not have imported
analytics, continued the pilot or connected a site worker. A short observed
walkthrough of one page should identify the actual first blocker before a larger
workflow redesign.

## Structural findings and acceptance tests

### ST-01 — Verification can reward the wrong result

Forge changes the first owned document rather than an explicit affected target.
It measures case-insensitive brand presence, so the intervention answer
"Atlas Grove is not supported by the evidence" receives a positive mention delta
when the baseline contains no brand. The observation is literally a mention;
it is not evidence of a supported recommendation or citation improvement.

Live follow-ups can also replace the answer used for a finding when the narrower
question yields a brand plus owned citation, while Forge later asks the original
mission question. Source preservation is bounded, but owned nonempty text alone
does not establish relevance to that question.

Evidence: `swarm.py:174-199`, `swarm.py:611-651`, `swarm.py:705-725`,
`swarm.py:761-785`, `swarm.py:839-860`, `providers.py:507`.

Update: bind each observation and experiment to an exact target, unchanged
question and source version. Keep mention, supported recommendation, citation
support and business outcome as different results. Unknown semantic support
must remain unknown; a new regex or another LLM call is not sufficient proof.

Acceptance: swapping homepage/order cannot change the intervention target;
a negative mention cannot be presented as supported improvement; a follow-up
cannot overwrite the original query's result; an unrelated owned passage cannot
satisfy relevance. Deterministic checks and explicit human adequacy review can
precede any repeated model trials.

### ST-02 — Retrying a draft can restart the job

Identical external draft submissions produce version 1 then version 2 with the
same content hash. Downstream render, approval and publication data are cleared.
The linked growth cycle is keyed by draft version, so the retry also creates a
different measurement cycle. Worker mutation and measurement advancement occur
in separate commits, driven by the HTTP action rather than reconciliation from
the persisted state.

Evidence: `worker_integration.py:317-341`, `orrery.py:888-917`,
`orrery.py:1144-1158`.

Update: make unchanged submissions idempotent using the source identity, draft
content and evidence references. Retain explicit revision identity for genuine
changes. Reconcile the existing brief and growth records after an interrupted
transition; do not introduce a third orchestrator or parallel task database.

Acceptance: replay after approval preserves version, proof, approval, baseline
and cycle identity. A failure injected between worker approval and measurement
advancement can be retried and reconciled exactly once.

### ST-03 — Historical reproducibility and current applicability are conflated

A new completed scan and changed project brand leave the brief's current-source
hash valid. The hash reuses the frozen page evidence and project-independent
fields while reloading all approved facts. Fact changes are detected, but an
unrelated fact change can also invalidate the whole brief. Historical snapshot
immutability is a strength; present applicability needs a separate result.

Evidence: `worker_integration.py:471-495`, `worker_integration.py:679-708`,
`orrery.py:383`, `recommendations.py:430`.

Update: retain the frozen experiment; add dependency-specific applicability
checks for project identity, affected page fingerprint, question and cited fact
versions. Show evidence age and the reason for recapture on reads.

Acceptance: a relevant page/project change blocks progression until reviewed;
an unrelated fact change does not invalidate the job; reopening history remains
read-only and retains the original evidence.

### ST-04 — A component can be present without doing its job

Unrelated nonempty prose plus a privacy link passes the answer, evidence and CTA
structure checks. Acceptance criteria are recorded but not evaluated as such.
Token-level number matching does not establish which claim that number supports.
There is also an achievable-path defect: a calculator can pass preview interaction
checks, yet normal raw-HTML publication readback contains no interaction results,
so calculator verification remains partial. Measurement advancement waits for
publication verification.

Evidence: `worker_integration.py:540-551`, `worker_integration.py:577-596`,
`worker_integration.py:626-675`, `worker_integration.py:713-721`,
`worker_integration.py:410-413`, `orrery.py:908`, `growth.py:194`.

Update: report structural completeness, claim/task adequacy, delivered content
and live functionality separately. Associate required components with their
actual section, source destination and intended action. Reuse bounded live
capture for required functional proof; absent interaction evidence stays unknown.

Acceptance: a privacy link cannot satisfy a source citation or quote action;
unrelated prose cannot satisfy the declared buyer task. A working calculator has
an achievable live verification path; a broken result cannot pass functionality.
Neither raw HTML nor a worker-supplied DOM packet alone proves all these claims.

### ST-05 — The operator coordinates several routes for one improvement

Website recommendations, AI research/Forge, internal growth drafts and external
worker briefs have their own controls and states. The measurement bridge exists,
but lists do not summarize the next action, owner, blocker, evidence age and
measurement readiness for one page. JSON/CLI and CSV boundaries preserve control
while adding handoffs and delays. More research capacity can add inventory
without increasing completed work.

Evidence: `public/index.html:33-37`, `public/index.html:493-610`,
`public/growth.js:387`, `public/growth.js:805-900`,
`docs/worker-handoff.md:53-164`.

Update: make one existing page's active improvement visible across the current
records. Display next action, why blocked, responsible person/worker and the
relevant evidence date. Start with one active revision in a deliberate pilot;
keep additional opportunities deferred and accessible. Treat this as a read
model over existing records before considering a new storage model.

Acceptance: starting from a recommendation identifies the same page and revision
on return; the operator can identify the next action without reading raw JSON or
reconstructing the journal. Measure actual human time and handoffs rather than
declaring the flow intuitive from scripted IDs.

### ST-06 — The measurement denominator is wrong, and learning stops at the journal

With zero target exposure in both windows, positive exposure on an unrelated
page causes evaluation to return `observed` and `Keep`. The exposure guard reads
every metric row rather than just the selected target. Opportunities use scans
and imports, not cycle evaluations, so the measured result has no direct return
path to work selection. The existing non-causal label and window/source checks
are useful and should stay.

Evidence: `growth.py:365-370`, `growth.py:612-635`,
`growth.py:987-1024`.

Update: assess sufficiency for the exact target, source, goal, segment and windows.
Do not turn unrelated traffic, zeros, missing data or a small fluctuation into a
positive recommendation. Show active work and recent results with the opportunity
so duplicate work and adverse observations receive attention. Keep human review
of observational results; do not train an automatic publisher on these deltas.

Acceptance: unrelated exposure cannot unlock a zero-exposure target. Comparable
data can produce an observed delta with an explicit uncertainty boundary. Existing
active work is recognizable; an adverse result is visible before another draft
for the same page is chosen.

## CausalLoop: observed control and hypothesized product dynamics

Focus question: why can more investigation and local success fail to produce
more defensible completed improvements?

Arrows below mean directional effects under the stated mechanism. Human behavior
and longitudinal dominance are hypotheses, not measured causal effects.

| Loop | Signed cycle and delay | Meaning |
| --- | --- | --- |
| R1 Apparent-win amplification | Positive proxy results +→ confidence +→ candidate trials +→ positive proxy results; trial/decision delay | A weak success definition can amplify apparent wins. All-positive cycle; reinforcing. Confidence and trial behavior are unmeasured. |
| R2 Rework accumulation | Pending work +→ context switching +→ completion delay +→ pending work, at a given arrival rate | Manual coordination can amplify unfinished inventory. Human-load mechanism is a hypothesis to test in a walkthrough. |
| B1 Catalog completion | Uncovered checks +→ admitted follow-up +→ accepted distinct checks −→ uncovered checks; provider delay | Implemented bounded correction for a limited catalog. One negative edge; balancing. It corrects check coverage, not business outcomes. |
| B2 Operator completion | Pending work +→ review effort +→ completed work −→ pending work; external-worker delay | A proposed/behavioral balancing loop constrained by finite human capacity. It weakens at saturation. |
| B3 Outcome correction | Outcome shortfall +→ corrective work +→ adequately verified interventions −→ outcome shortfall; publication/measurement delay | Intended learning loop. The journal exists; reliable sufficiency and a return path to prioritization are incomplete. Intervention efficacy remains a hypothesis. |

External influences include search-engine changes, market/seasonality, competing
site edits and third-party worker availability. They can affect outcomes without
being controlled by Orrery. The currently observed state is pre-publication
inventory; it does not establish an adoption, growth, churn or saturation trend.

## FindArchetype: fit and negative checks

| Archetype | Fit in this review | Canonical intervention adapted to Orrery |
| --- | --- | --- |
| Shifting the Burden | Supported risk: human coordination/positive proxies can substitute for integrated proof; dependency/atrophy not measured | Invest in the fundamental linked verification path; keep manual adapters explicit and measure handoffs. |
| Limits to Growth | Prospective: discovery can exceed review/publication capacity; actual arrival/service rates unknown | Relieve the delivery bottleneck before adding producers; test one active revision. Reject this explanation if usable recommendations, rather than capacity, are the first blocker. |
| Fixes That Fail | Plausible: adjacent controls can increase coordination load; earlier UX fixes demonstrably helped | Preserve necessary fixes and connect them to task completion. Do not label every local repair a failure. |
| Drifting Goals | Risk of substituting pass counts or mentions for utility; no evidence of formally lowered goals | Anchor acceptance to a declared buyer task and adequate outcome observation. |
| Success to the Successful | Possible future ranking bias toward pages with exposure; allocation behavior unmeasured | Make low-exposure exploration explicit rather than equating existing traffic with strategic value. |
| Tragedy of the Commons | Not established in this single-operator pilot | Retain finite shared resource limits; no new tenancy/quota platform now. |
| Escalation | Not established; no observed competitor arms race | Avoid speculative multi-engine expansion. |
| Growth and Underinvestment | Not established; no adoption growth series | Measure actual constraints before capacity investment. |
| Accidental Adversaries | Not established between people/teams; interface coupling is real | Keep shared task identity and explicit external worker contracts. |
| Policy Resistance | Possible if manual checks become rubber stamps; no observed gaming | Make relevant proof easy to supply; distinguish unknown from pass. |

## FindLeverage: ordered update recommendation

Feasibility and impact are qualitative engineering judgments, not measured scores
or delivery commitments. Lower Meadows numbers indicate higher conceptual leverage.

| Order | Update | Leverage | Feasibility / tradeoff |
| --- | --- | --- | --- |
| 1 | Make verification truthful for the exact target and question; fix the zero-exposure denominator | 5 rules; 6 information | High for deterministic checks. More honest inconclusive results, fewer apparent wins. |
| 2 | Make retries safe and reconcile existing brief/cycle states | 5 rules; 9 delay | High/medium. Preserves progress and reduces repeated human review without another service. |
| 3 | Separate applicability, completeness, adequacy and live functionality | 5 rules; 6 information | Medium. Adds precision; expose one next action so precision does not become more UI clutter. |
| 4 | Present one active improvement with the next action and blocker | 6 information; 5 work-in-progress rule | Medium. Can look less autonomous, but makes actual work finishable. Retain escape paths for urgent work. |
| 5 | Return adequate observations to prioritization and explicit human decisions | 3 goal; 6 information; 8 correction | Medium. Delayed data and confounding limit automatic learning; keep causal claims separate. |
| 6 | Add a bounded falsification step to adaptive research | 5 rules; 7 gain | Medium. A distinct test/evidence source matters more than agent count or provider diversity. Keep existing call/cost/stop limits. |

The highest feasible structural intervention is a **shared verification contract
over the existing records**, aligned to the proposed outcome goal. The tactical
bundle is the small deterministic fixes for negative mentions, target/query
identity, retry identity and target-specific exposure. A new platform or larger
model budget is not needed to validate those repairs.

## Second-order effects and pilot

- Stricter proof produces more holds/unknowns → operator frustration may rise →
  pressure to bypass checks. Mitigation: explain the missing evidence and provide
  an achievable action, especially for live calculator verification.
- A work-in-progress limit reduces parallel starts → work may move outside Orrery.
  Mitigation: make deferred/blocked work visible and measure handoff time before
  enforcing a rigid global limit.
- Shorter data feedback delays can encourage decisions on noise. Mitigation:
  target-specific sufficiency, comparable windows and observation/causation labels.
- An outcome-driven priority queue can favor already-visible pages. Mitigation:
  expose exploration decisions and avoid automatic reallocation from weak data.

Operational boundary: this is a local, single-operator process. Process-memory
credentials are cleared on restart; browser account login is not an API
credential. Per-mission limits and bounded worker concurrency are valuable, but
do not establish a cumulative budget for future autonomous fleets. Keep the run
command, active data directory and health/readiness visible. Before any hosted
worker or recurring expansion, require authenticated scoped access, explicit
activation, finite run/expiry limits, cumulative caps and a tested stop control.
Those are expansion prerequisites, not a request to add them to this MVP now.

Use one existing QuoteOtter page and one buyer question for the first complete
pilot. Freeze the affected content and baseline; state the desired reader task;
review the candidate; obtain real preview and public delivery proof through the
existing publishing process; then inspect compatible follow-up data, or record
why it remains insufficient. No recurring work or publication is authorized by
this review.

Track three distinct results: technical correctness, unaided operator/reader
utility, and observed search/conversion change. Also record active human time,
manual handoffs, blocked age, retries that caused rework, and time to the first
defensible next action. Do not collapse these into an invented SEO score.

## ConceptMap: entities, propositions and cross-links

Focus question: how does captured evidence become a defensible improvement and
an input to the next decision?

Core concepts: project, site scan, captured passage, recommendation, research
mission, answer observation, Forge experiment, reviewed principle, approved brand
fact, analytics import, worker brief, draft revision, preview evidence, approval,
external publisher, public readback, growth cycle and evaluation.

Propositions:

- Project scopes site scans, research missions, worker briefs and growth cycles.
- Site scan preserves captured passages and produces recommendation evidence.
- Reviewed principle informs recommendations; it does not prove a site's defect.
- Research mission records question-specific answer observations.
- Forge experiment compares answers against controlled passage substitutions.
- Worker brief freezes evidence, facts, buyer intent and a component plan.
- Draft revision is checked against the brief and preview evidence.
- Approval identifies a draft version; the external publisher changes the site.
- Public readback checks observed delivery against the approved revision.
- Growth cycle freezes analytics imports and records comparable evaluations.

Cross-links:

- Worker revision selects a linked growth cycle: version identity and retries
  therefore affect baseline continuity.
- Fact changes affect worker admissibility: dependency scope controls how much
  unrelated work must be repeated.
- New site observations should affect current applicability without rewriting
  historical experiments: this is a missing contract, not a missing snapshot.
- Evaluation should inform opportunity context: this return path is currently
  manual and should not be mistaken for implemented automatic learning.

The complete loop depends on external publication and delayed, adequate evidence.
A list of modules, more agents, or a green browser suite cannot supply those
missing observations by itself.
