# Orrery worker handoff

Orrery prepares and checks a versioned handoff for an existing writing/review/site
worker pipeline. It does not publish, grant publisher credentials, or start a
schedule. All handoff operations are explicit and use no model calls.

Open **Improve pages → Worker handoff**. Select a captured page and state the
buyer task. A brief freezes the evidence, approved brand facts, topic decision
and component plan. Inspect this plan before asking a worker to implement it.
The existing growth-cycle workflow and analytics imports remain available.

## What a worker receives

- Buyer intent and an inventory-based recommendation: refresh an existing page,
  add a section, or prepare a new page. These are heuristic editorial decisions,
  not proof of search demand or a requirement to outnumber competitor pages.
- Component plans with purpose and acceptance criteria. Comparison intent can
  call for a real table; a cost question can call for an estimate helper. A
  component must help the reader, rather than merely repeat its heading.
- Captured page excerpts with IDs and URLs, and separately operator-reviewed
  brand facts with supporting quotes, reviewer, availability and source links.
  A saved fact is a review attestation, not independently authenticated truth.
- A source hash, target URL and project snapshot. A worker must preserve these
  identities when returning a draft and preview.

Do not import alleged first-two-percent weighting, a fixed folder-aging period,
randomized publishing to avoid detection, AI-fingerprint evasion, fake accounts,
or mandatory additional-topic percentages as ranking rules.

## API

All mutations use the existing `X-CSRF-Token` from `/api/bootstrap`; foreign
hosts/origins are rejected. These are single-operator, loopback APIs.

| Method | Route suffix after `/api/projects/:project_id` | Result |
| --- | --- | --- |
| GET | `/workers` | Facts, briefs, topic decisions and limits |
| POST | `/workers/facts` | Save a sourced, reviewed fact or retire it |
| POST | `/workers/briefs` | Freeze a component-aware brief |
| GET | `/workers/briefs/:brief_id` | Reopen/export the saved handoff |
| POST | `/workers/briefs/:brief_id/draft` | Check an external draft |
| POST | `/workers/briefs/:brief_id/render` | Import bounded desktop/mobile DOM evidence |
| POST | `/workers/briefs/:brief_id/live-render` | Import exact public-target desktop/mobile interaction proof |
| POST | `/workers/briefs/:brief_id/reconcile` | Retry measurement projection from the saved revision |
| POST | `/workers/briefs/:brief_id/approve` | Approve the current draft and checked preview |
| POST | `/workers/briefs/:brief_id/verify-publication` | Independently fetch the reported public URL |

The bridge expects the external publisher to preserve `brief_id`, `source_hash`,
draft hash and version. Publisher credentials remain with your current site
worker. Draft validation checks supplied evidence references, numerical tokens,
planned facts and unchanged text; it cannot prove every semantic claim.

## Local CLI

Run the client on the same host as Orrery. It uses Python's standard library,
refuses remote admin URLs and does not log the CSRF token.

```sh
python3 scripts/orrery_worker.py --project PROJECT_ID list
python3 scripts/orrery_worker.py --project PROJECT_ID brief \
  --url https://your-site.example/existing-page \
  --intent 'Compare coverage before requesting a quote' \
  --request-id coverage-review-001 > /tmp/brief.json
```

Facts can be imported with `fact --file fact.json`:

```json
{
  "claim": "Self-hosted deployment is planned",
  "source_url": "https://your-site.example/product",
  "supporting_quote": "Self-hosted deployment is planned",
  "availability": "planned",
  "reviewer": "Product owner",
  "status": "approved"
}
```

The source and claim must be reviewed for the actual brand. Do not copy example
prices, medical eligibility rules or availability claims from research summaries.

A worker returns `draft.json`:

```json
{
  "expected_source_hash": "COPY_FROM_BRIEF",
  "text": "The proposed reader-facing copy, including its actual useful changes.",
  "evidence_refs": [{"id": "e1", "supporting_quote": "EXACT_QUOTE_FROM_BRIEF"}]
}
```

```sh
python3 scripts/orrery_worker.py --project PROJECT_ID draft \
  --brief BRIEF_ID --file /tmp/draft.json > /tmp/brief.json
```

## Rendered preview capture

The server remains standard-library-only. Capture uses an already installed
Playwright runtime and Chromium/Chrome. Set `PLAYWRIGHT_MODULE_PATH` to that
installation's `playwright/index.js`; set `CHROME_EXECUTABLE` if necessary. No
dependency is installed by Orrery. Missing capture tooling leaves render checks
unavailable instead of fabricating a pass.

```sh
node scripts/capture_page.mjs --url https://your-preview.example/page \
  --brief-file /tmp/brief.json --output /tmp/orrery-capture.json
python3 scripts/orrery_worker.py --project PROJECT_ID render \
  --brief BRIEF_ID --file /tmp/orrery-capture.json
```

Capture produces desktop/mobile DOM observations and screenshot files with
hashes. It uses isolated browser contexts without your account cookies. Network
requests use pinned public addresses, admit only GET/HEAD, and enforce request,
byte and elapsed-time limits. WebSockets are blocked. An explicit `--allow-local`
admits only the same loopback preview origin for local development/tests.

Optional `--checks-file checks.json` exercises read-only interactions and verifies
their expected results, separately on both viewports:

```json
{
  "tasks": [{
    "name": "Comparison helper responds to input",
    "steps": [
      {"action": "fill", "selector": "#comparison-input", "value": "example"},
      {"action": "click", "selector": "#compare"}
    ],
    "expect": [{"selector": "#comparison-result", "text": "example"}]
  }]
}
```

At most five tasks, ten steps and five assertions per task are admitted. No
interaction test means functionality is unknown. HTTP mutations remain blocked;
test server-backed forms through your existing staging test suite. Imported DOM
packets are worker-reported observations. Orrery does not authenticate screenshot
contents, execute imported scripts or read arbitrary screenshot paths.

## Review and publication receipt

Approve the exact checked draft and preview using the dashboard or:

```sh
python3 scripts/orrery_worker.py --project PROJECT_ID approve \
  --brief BRIEF_ID --hash DRAFT_HASH --version 1 --source-hash SOURCE_HASH \
  --reviewer 'Reviewer name' --attest-buyer-task --attest-evidence --attest-cta
```

After your existing site worker publishes the approved revision, submit its URL:

```sh
python3 scripts/orrery_worker.py --project PROJECT_ID verify-publication \
  --brief BRIEF_ID --hash DRAFT_HASH --version 1 \
  --source-hash SOURCE_HASH --url https://your-site.example/existing-page \
  --published-date 2026-10-16
```

Orrery independently fetches public HTML using its existing protected fetcher.
It keeps observed delivery separate from worker-reported preview checks. A raw
HTML match verifies the returned text/structure, not JavaScript rendering, Google
indexing, citations, ranking improvement or publisher account identity. Missing
content, changed destination, failures and incomplete evidence stay partial or
unverified. A changed draft invalidates its previous approval and preview.

Approval requires an explicit reviewer and all three `adequacy_review` bits:
`buyer_task_satisfied`, `evidence_matches_claims`, and `cta_matches_goal`.
These are operator attestations. Structural checks alone cannot prove adequacy.
Identical draft/review retries preserve revision, preview, approval and history.
Changed text or evidence references create a new revision.

For functional components, capture the actual public target using the same
`--checks-file` and submit the packet with CLI action `live-render`. Preview
receipts do not establish live functionality. Each passed interaction must carry
positive `assertion_count` and `result_observed: true`; legacy empty assertions
remain unknown. Imported live DOM is still worker-reported; public HTML readback
is independent. A calculator requires both forms of evidence.

Current applicability is computed on reads without rewriting frozen evidence.
Relevant page, project or cited-fact changes block draft work. Legacy briefs need
recapture into a new brief. An unchanged new scan or unrelated fact does not
invalidate current work.

A deployment can legitimately change the target page before readback. Only a
page-only freshness change with an exact approved revision offers a delivery
exception. The live-render or verify-publication request must explicitly include
`accept_deployment_change: true` and `reviewer` (dashboard checkbox or JSON file).
Project/fact changes cannot use this exception. Successful readback binds the
review to the current page fingerprint; a later change invalidates it. This does
not unlock stale draft work or replace its measurement baseline.

## Connecting Grok Bot

The handoff is usable from any writing/site worker that can read JSON and run the
client alongside Orrery. The Mac's `127.0.0.1:8787` is not the hosted Grok Bot
computer's localhost. To connect that environment, run Orrery and the client on
the worker host or use a separately authenticated, scoped gateway. Do not expose
the local admin API through an unauthenticated public tunnel. This change does
not deploy a gateway, message bots, or alter their routines or publishing rights.

Suggested responsibility split: Orrery chooses/checks the task; SEO & AEO Desk
writes; Brand Brain supplies approved facts; Wendy checks claims; existing
approval and site workers retain the publication decision and credentials.

## Measurement

Use the existing read-only, comparable page-level GSC/PostHog imports for observed
traffic and conversion changes. Standard Search Console Web totals include AI
Overviews and AI Mode; they do not isolate their impressions. Keep answer-engine
observations separate, and do not attribute traffic changes causally to this
handoff without a suitable experiment.

Captured-page briefs also create a linked **Review and publish journal** cycle
with the existing baseline imports frozen. Approved worker copy is copied into
that cycle without a model call. Supply the actual operator-reported release
date in the dashboard publication form (or `published_date` in the JSON request)
to unlock its measurement workflow after successful public readback. The date of
verification is not substituted for the release date. Use **Review traffic and
conversions** to open the linked cycle and compare suitable follow-up imports.

A failed journal projection leaves the durable worker result visible as
`measurement.sync_status: pending`. POST `reconcile` with
`expected_source_hash`, `expected_hash` and `expected_version`, or use the retry
button. It recovers interrupted manual placeholders from frozen inputs without
model calls or a new cycle. GET remains read-only. Worker-owned journal copy is
read-only and approval goes through the worker brief. An existing divergent
approved journal produces `conflict`; review it and start a new worker revision
instead of projecting publication onto different text.

Keep/Investigate decisions require target-specific exposure in comparable before
and after windows. Zero exposure and unchanged metrics do not establish a win.
Prior outcomes and active work feed the bounded opportunity list; all historical
cycles remain accessible. These observations do not establish causation.

## Verification

Current verification is recorded in the
[October 16 implementation record](systems-correctness-fixes-2026-10-16.md).

Historical October 12 verification: the full Python discovery suite passed 223 tests with `ResourceWarning` elevated.
The subsequently added occupied-port regression also passed. Existing dashboard
and scan client checks passed (43), as did three worker capture/readback journeys,
one complete handoff UI journey and four existing growth UI journeys. Browser
tests use isolated databases and injected publication responses: no model call or
actual publication occurred. Desktop/mobile layout checks found no horizontal
overflow, and material browser errors were absent.

An initial QuoteOtter home-insurance comparison brief was prepared from seven
saved evidence items in the existing local database. It is unapproved and
unpublished. Native Grok setup, remote gateway deployment and publisher accounts
were not changed.
