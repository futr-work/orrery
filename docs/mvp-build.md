# Orrery MVP build

The user explicitly ended BMAD planning and requested an MVP on 2026-10-03.
Build a runnable local single-operator research tool now. Keep prior requirements
as context, not a reason to request more planning approvals.

## Delivery
Python 3.11+ standard library backend, SQLite outside the checkout, plain HTML/CSS/JS.
No package installation, external account provisioning, deployment, or recurring work.
Run: python3 orrery.py --port 8787 --data-dir /absolute/runtime/path
Default bind is loopback only. Source prototype/orrery.html is preserved unchanged.

Three modes/capabilities:
- sandbox: rule-based research workers over an authored fictional corpus. Answers,
  gaps, follow-up tasks and Forge deltas are computed; every result is labeled rehearsal.
- live: OpenAI Responses API web search plus source investigation and a bounded,
  evidence-triggered follow-up. API observations are distinct from consumer ChatGPT.
- controlled Forge: frozen evidence baseline versus a factual candidate passage,
  computed locally in rehearsal or using the model against fixed evidence in live mode.
  Never call a controlled replay a live search/visibility improvement.

Persistence: projects, mission records, tasks/events, raw answers/citations, sources,
findings, decisions, experiments, budgets. Returning to a mission does not relaunch it.

## JSON API contract
All mutation requests require X-CSRF-Token from GET /api/bootstrap. Reject foreign
Origins/Hosts. Return JSON errors as {error: readable_message}; do not leak secrets.
Backend owns orrery.py, swarm.py, providers.py. Frontend owns public/index.html,
public/app.js, public/style.css. Tests own tests/*.py. Root owns docs/metadata.

GET /api/bootstrap ->
{csrf_token, projects: [Project], capabilities: {openai_configured, live_available,
 model: "gpt-4.1-mini", local_only: true}}
POST /api/config {openai_api_key: string} -> {openai_configured: bool}
Key is process-memory only; never persist, return, export, or log it.
POST /api/projects {name, brand, domain, scenario:"software"|"product"|"local"} -> Project
Repeated matching brand/normalized website creation reuses the saved ID; a conflicting scenario requires an explicit edit.
POST /api/projects/:id {name, brand, domain, scenario} -> updated Project with the same ID
GET /api/projects -> [Project]
GET /api/projects/:id/missions -> [Mission]
POST /api/missions {project_id, intent, mode:"sandbox"|"live", max_calls:8,
 max_seconds:120, max_cost_usd:0.50, client_request_id:string} -> Mission (queued)
GET /api/missions/:id -> Mission
POST /api/missions/:id/cancel {} -> Mission
POST /api/missions/:id/decision {status:"accepted"|"rejected"|"deferred", note:string} -> Mission
POST /api/missions/:id/forge {finding_id:string, candidate?:string} -> Mission
GET /api/missions/:id/export?format=json|markdown -> download
GET /api/health -> {ok:true}

Project: {id,name,brand,domain,scenario,created_at}
Mission: {id,project_id,intent,mode,status,created_at,updated_at,
 project_snapshot:{id,name,brand,domain,scenario,created_at},
 stopping_reason,error?,tasks:[],events:[],answers:[],sources:[],findings:[],
 budget:{max_calls,calls,max_seconds,elapsed_seconds,max_cost_usd,
 reserved_usd,estimated_usd,billed_usd:null}, decision:null|{status,note,recorded_at},
 forge:null|Forge}
status: queued|running|completed|partial|cancelled|budget_exceeded|failed
Task: {id,role:"Coordinator"|"Buyer"|"Source"|"Verifier"|"Forge",title,
 status:"queued"|"running"|"completed"|"failed"|"cancelled",trigger,result,
 started_at?,completed_at?}
Event: {id,timestamp,role,message,kind}
Answer: {id,query,text,citations:[{url,title,quote,source_id?}],
 engine,collection_mode,collected_at,brand_present:bool,owned_citation:bool}
Source: {id,url,title,text,kind:"owned"|"competitor"|"third-party",
 is_synthetic:bool,collected_at,status?}
Finding: {id,type,title,severity,status:"supported"|"hypothesis"|"inconclusive",
 summary,evidence:[{answer_id?,source_id?,quote}],proposed_action,verification_plan}
Forge: {id,status:"running"|"completed"|"failed",candidate,baseline_answer,
 intervention_answer,baseline_brand_present,intervention_brand_present,
 delta,mode:"rehearsal"|"api-controlled",conditions,error?}

The backend may add fields, but cannot rename these without coordinating.
Editing a project preserves the original project snapshot on old missions, including legacy records backfilled before the edit. Research, source ownership, Forge, and exports use that snapshot.

## Acceptance
1. Create and persist projects; use three fictional, non-medical rehearsal scenarios.
2. Launch a computed mission; observe role/task history and a justified adaptive follow-up.
3. Return supported/inconclusive/no-finding outcomes from evidence, not prewritten findings.
4. Cancel/limit work; refuse new dispatches after stop; no hidden live fallback to rehearsal.
5. Preserve answers, sources, findings, costs, decisions and experiments across server restarts.
6. Deduplicate repeated submissions; different intentional client_request_id creates new work.
7. Forge actually compares baseline/intervention under fixed conditions; no forced positive delta.
8. Export safe Markdown and JSON including provenance and mode labels.
9. No key is needed for rehearsal; live is unavailable until key configured.
10. Verify API, integration, browser flows, responsive UI and console behavior.

## Implementation boundaries
Max prompt/response/source sizes and finite worker concurrency/timeouts. Live requests
use max_tool_calls:1, bounded output, and store:false. Keep citation annotations separate
from consulted source URLs. Plain mentions are not verified URL citations.
Use current documented gpt-4.1-mini token prices (input .40/output 1.60 per million)
and web_search fees (10 per thousand plus fixed 8000 input tokens) for cost estimates.
A conservative per-provider-request reservation of .08 USD is the initial policy;
restrict model, input bytes and output/tool count to fit that bound. Display estimates,
never claim provider-billed totals. Source fetches count toward outbound call caps.
Fail closed if budget/cancel/deadline prevents admission. Requests already dispatched
can finish and stay accounted for. No paid remote calls in automated tests.
Public page fetching must reject private/loopback/reserved hosts and unsafe redirects.
HTML is text-extracted without executing scripts. Display short third-party excerpts
and source links, not complete scraped articles. Rehearsal corpus text is authored.
For source/test injection, ORRERY_TEST_MODE=1 may enable a local stub endpoint;
production never accepts an arbitrary provider endpoint from the browser.

## Parallel ownership
Each contributor is not alone in the codebase. Do not revert others' changes.
Use /Users/admin/orca/workspaces/agent-workspace/operator-live/bin/aw run orrery
for repository commands. Do not commit; root stages coherent owned-file batches.
Tests exercise externally meaningful behavior. No unrelated modules or dependencies.


## NVIDIA recommendation evidence protocol

NVIDIA is a captured-source prototype, separate from the OpenAI web-search mode.
A mission freezes the matching saved scan at admission. Its fact pack reserves
an affected route, a healthy article control and the homepage before extra
excerpts, preserving schema types, raw body counts and valid JSON within 6,500
bytes. Crawl counts cover captured pages; URL examples and paragraph excerpts
are explicitly sampled. The full URL ledger remains in the saved scan.

`quality.py` derives typed raw-title, homepage-canonical, sparse raw-body and
proven two-node canonical-cycle checks. NVIDIA selects and prioritizes those
checks. The validator requires known supporting source IDs, rejects unsupported
premises, and supplies public action/verification text from trusted templates.
New ideas outside those checks are withheld, not promoted to verified advice.
A sparse raw body is a delivery-inspection cue, never a minimum-content target.
Rendered content, indexing and consumer-engine citations remain unmeasured.

Each mission saves a quality report and the original model drafts. Supported
observations have `status=supported_observation`; proposed repairs and effects
are unmeasured. UI and exports keep model drafts distinct from checked findings.
Historical missions remain intact and labeled as unchecked proposals.

Repeated issue IDs are merged across passes. A complete catalog stops after
one analyzer call. Otherwise a coordinator can select one uncovered issue;
human clarification requests, repeated questions and unsupported actions stop.
One follow-up is allowed, and no new supported finding ends the loop. Existing
call/time/cost admission controls apply to every model request. NVIDIA local
estimated charge is zero; provider billing and quota are not reconciled.

Evaluation covers sparse and healthy source retention, wrong-target/word-count/
schema/circular claims, complete-catalog stopping, useful adaptation, repeated
follow-up stopping, a one-call budget, export provenance, report reopening and
mobile usability. Fake-provider browser tests run without paid remote calls;
a separate bounded live replay verifies the real NVIDIA adapter and dashboard.


## Single-site improvement loop MVP (2026-10-08)

The next implemented workflow connects existing pages to user-supplied page-level
GSC and PostHog exports, then prepares a sourced revision and records its outcome.
It runs on explicit user actions. No recurring jobs or CMS publishing are activated.

- Import bounded CSVs with declared source domain and date ranges; PostHog also
  records the conversion goal and traffic segment. Preserve parsed aggregate
  metrics only. Missing data is unknown; imports do not authenticate a property.
- Prioritize a small existing-page queue using captured evidence and metrics.
  Priority is a heuristic, not a visibility score or a causal conclusion.
- Freeze the selected page, scan, baseline imports, project identity and excerpts
  in a revision cycle. Audit, planning, writing, verification and journal outputs
  are explicit. Manual guided drafting needs no key; NVIDIA is an explicit mode.
- Native drafting has finite call/time/concurrency limits, no retry loop and no
  silent fallback. Source/provenance checks do not prove every factual claim.
  All drafts require human review; unsupported output is held with a reason.
- Approve the specific revision/version and export it for manual publication.
  Recording publication is a user report, never a claim that Orrery changed a site.
- Evaluate non-overlapping, comparable follow-up exports against frozen baselines.
  Preserve goal and segment identity. Report observed deltas and inadequate data;
  do not infer causation or promise rankings. Keep originals for rollback.
- Verify import rejection, ownership, stale revisions, restart persistence,
  bounded model failures, end-to-end import/draft/review/measurement, and mobile UI.
