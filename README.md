# Orrery

An SEO/AEO workspace: scan a real public website, review observed findings
and suggested buyer questions, then run answer research and test a candidate
passage. Website scans work without an AI-model key.

## Hosted Orrery

Open **https://orrery.walterhudson462.workers.dev** and sign in through Cloudflare
Access using Walter's authorized email. The application, crawler and readable
reports run in Walter's Cloudflare account. Saved history is restored from a
private R2 checkpoint; the Mac and its localhost server are not required.

The fresh BirthVerse cloud scan report is available at
https://orrery.walterhudson462.workers.dev/api/site-scans/scan_f31f424d7d464f4c/export?format=html
behind the same login. See [Cloudflare hosting](docs/cloudflare-hosting.md) for
deployment, persistence and operational limits.

## Run locally

Requires Python 3.11 or later. No packages, Node build, or database service needed.

```sh
python3 orrery.py --port 8787 --data-dir "$HOME/Library/Application Support/Orrery"
```

Open http://127.0.0.1:8787. Data persists in SQLite at the specified directory.
This development server binds to loopback. Both local and hosted editions are
single-operator pilots; the hosted edition requires Cloudflare Access.

## First run

The dashboard has four views: **Website check** for a scan and its findings,
**AI answers** for buyer-question research, **Improve pages** for revisions,
worker handoff and measurement, and **Saved reports** for previous scans and
research. It opens on Website check with one primary action.

The [October 16 systems review](docs/systems-thinking-review-2026-10-16.md)
records the original evidence boundaries and reproduced gaps. The
[implemented systems fixes](docs/systems-correctness-fixes-2026-10-16.md) describe
the current revision, recovery, delivery and measurement behavior.

Enter `quoteotter.com` or a full URL and click **Scan website**. Orrery collects
public HTML, records page metadata, paragraph excerpts, table structure and source links, checks technical/content/
schema facts, and saves a report with source evidence and a recheck for each finding.
It does not call an AI model or paid SEO API for this scan.

**Full site** is the default. It follows public sitemaps, all child sitemap
indexes and internal links until the discovered crawlable frontier is exhausted.
The page cap is blank by default; entering an optional cap such as 100 is supported.
**Sample** is an explicit quick-check option with 10-page defaults.

Full crawls have finite operational request/time controls (20,000 requests and
one hour by default). If a limit, retrieval failure or discovery restriction stops
coverage, the report stays incomplete and lists pending, failed, blocked and
excluded URLs. Only successful frontier exhaustion is labeled **Crawl complete**.
Robots restrictions remain enforced. JavaScript-rendered content, private pages,
Google indexing and actual engine citations are not measured by this HTML crawl.

Saved scans load from SQLite on open. Opening history starts no new crawl. A new
scan compares matching captured pages with the previous saved baseline; missing
or unknown coverage is not reported as a removed page or field. Download JSON or
Markdown from the scan result.

Click **Use this question** to open AI answers and prepare a suggested buyer
question. Orrery reuses an existing project for the domain, preserves its metadata,
and does not automatically launch an AI request. A new inferred project can be
reviewed using **Edit selected brand**.

Connect an existing OpenAI API key in AI answers, select **Live research**, and
click **Research this question** when ready. Without a key, real research waits
for a connection; a fictional demo requires an explicit choice. **Try an example**
runs a fictional demo. Demo answer research uses fictional evidence even when your
own brand is selected.

Website check and AI answers now show **recommended changes** with an observed
problem, proposed change, affected URLs and verification. Recommendations use
captured canonical/title/body evidence rather than turning blog headings into fixes.
The scanner also recognizes existing answer blocks, tables and source links.
Additional fixes and untested buyer visibility questions are expandable. Questions
use inferred service/category intent, and manual edits are preserved.
Recommendations call no model. A brand without a saved scan gets **Scan this
brand**; older metadata-only scans need a refresh for body-content analysis.

When Live is disabled, the nearby explanation and **Connect OpenAI** button open
the local key dialog. Recommendations work without a key. A configured key enables
the Live option; authentication is only exercised when a live request is run.

Open **Saved reports** to revisit a scan or research run. Filter research by brand;
opening a record does not start new research. Supporting scan evidence, project
management, passage tests, decisions and task details are expandable.
The selected brand survives a refresh. A new session uses your most recently
updated brand if no valid selection is saved. Click **Read the sources** in a
research result to open the full answers, sources and findings.

To update a saved brand, select it and click **Edit selected brand**, change the
fields, then click **Save changes**. To add a brand, expand **Brand management**
and use the new-brand form.
Repeated submissions for the same brand and website reuse the existing entry;
a different business type requires an explicit edit. Old research retains the
brand, website and business type from when it ran, including in exports and Forge.
Previously created duplicate records remain available with their research.

To try a content change, click **Test a better passage**, write a factual paragraph,
then click **Compare before and after**. This tests the passage against fixed
evidence; it does not publish anything. Research limits and the task history are
available in expandable sections. Download the saved report as Markdown or JSON.

## Portfolio audit handoff

The current bounded portfolio audit, inventory, receipts, priority matrix, and
review-only follow-up drafts are in
[`docs/audits/portfolio-authority-audit-2026-11-09.md`](docs/audits/portfolio-authority-audit-2026-11-09.md).
Its raw Orrery run receipts are retained in
[`docs/audits/evidence-receipts-2026-11-09.json`](docs/audits/evidence-receipts-2026-11-09.json).

Saved scan exports can be assembled into a bounded cross-property packet without
new network or model calls. Create a JSON manifest with a `properties` list. Each
item names `name`, `canonical_domain`, either `owning_repository` or
`owner_status: "unresolved"`, `priority_queries`, `competitors`, and a saved
Orrery `scan` export. Optional `ai_observations` retain the query, surface,
observation timestamp, and evidence URLs.

```sh
python3 portfolio_audit.py portfolio-manifest.json --output portfolio-receipt.json
```

The receipt carries the exact domain list and scan evidence IDs for the
`authority-seo-pod`, ranks observed actions by impact, confidence, effort, and
dependencies, and blocks issue drafting when ownership is unresolved. Indexing,
rendered structured data, field performance, backlinks, analytics, and
unobserved AI queries stay explicitly unknown. Operator review remains required
before creating site-specific implementation issues.

## Research modes

**Demo (fictional)** works immediately without keys when explicitly selected. Its authored fictional software,
product, and local-business corpus is searched and analyzed by rule-based workers.
Findings, task changes, and baseline/intervention differences are computed from
that evidence; they are not measurements of a real answer engine.

**NVIDIA analysis** uses NVIDIA's free hosted prototype endpoint and a frozen
snapshot of the selected brand's latest saved website scan. Connect an existing
NVIDIA key in the local dialog or provide NVIDIA_API_KEY when launching the
server. The default is NVIDIA-hosted `nvidia/nemotron-3.5-lightning-30b-a3b`; it uses a NVIDIA key,
not an OpenAI account. A bounded coordinator may request one follow-up analysis.
Model proposals cite provided source IDs and remain subject to verification.
This mode includes no web search and does not measure consumer engine visibility.

NVIDIA keys entered in the UI live only in the server process. Neither keys nor
provider authorization headers are stored in SQLite, browser storage or exports.
Free developer access has service/availability limits; local charge estimates
are zero for this prototype route, while actual billing and quota are unverified.
Call/time limits remain enforced. Failures never switch into Demo or OpenAI.

**Live OpenAI** uses the Responses API and web search, then a bounded model-driven
coordinator can request a follow-up answer or owned-source inspection based on
the collected evidence. Configure an existing API key with Connect OpenAI, or
provide OPENAI_API_KEY when starting the server. The UI-entered key lives only
in that server process and is not stored in SQLite, browser storage, or exports.
Restarting clears a UI-entered key. Live results are native API observations,
not consumer ChatGPT visibility measurements.

OpenAI live request/response behavior is exercised with offline fixtures.
NVIDIA connectivity is tested separately against captured QuoteOtter evidence;
see docs/nvidia-testing.md for the current result and availability limits.

## Forge

Select a finding and review/edit a factual candidate passage. Forge compares the
same question under a frozen baseline and an owned-passage intervention.
Rehearsal reruns the local retriever/answer generator; live runs two controlled
model requests without web search. Zero or negative changes are valid.
An exact target and finding question are required. Mention changes are separate
from supported improvement; unclassified semantic support stays inconclusive.
A replay result is not evidence that a published page improved live visibility.

## Controls

Mission call, time, and local cost-reservation ceilings are enforced before
dispatch. Cancellation stops new work; an already dispatched request can finish.
Reservations and estimated costs are separate from billed totals, which are
unknown because the app does not fetch provider billing. The conservative
reservation policy uses a fixed bounded model and sizes, not a guaranteed invoice
cap. API failures do not silently become rehearsal findings.

Projects, raw answer observations, short source excerpts, findings, tasks, decisions,
and experiments persist. Repeated client request IDs do not create another mission.
Exports preserve evidence mode and source identity.

## Native scan review

Saved scans now expose **What Orrery checked**, native navigation/content review
proposals, **Refresh analysis** and a **Readable report**. These run inside Orrery
from saved evidence without a model call or a new crawl. See
[native scan review](docs/native-scan-review.md) for the checks and their limits.

## External evidence

**Improve pages → Evidence gaps** records a buyer criterion, qualified brand
claim and supporting or contradictory source passages. Relationship labels and
syndication grouping keep copied, sponsored and customer material distinct from
declared independent editorial sources. **Prepare evidence brief** opens the
existing worker handoff with frozen evidence and publisher-fit guidance. No model
key, publisher contact or automatic publication is involved. See
[evidence gaps](docs/evidence-gaps.md) for the workflow and API.

## Verify

**Improve pages → Worker handoff** prepares component-aware briefs for Grok/site
workers, preserves reviewed brand facts, checks external drafts and imported
desktop/mobile previews, and independently checks public HTML after publication.
The local client does not publish or start schedules. See
[worker handoff](docs/worker-handoff.md) for API/CLI instructions and the hosted
Grok connection boundary.

Reviewed Backlinko principles now guide scan recommendations and the existing-page
draft workflow. See [the runtime integration](docs/backlinko-runtime.md) for the
active behavior, source boundaries and remaining roadmap. Inspect the loaded
catalog with `GET /api/knowledge`; open **Improve pages** for **Why this draft**.

Automated verification commands are declared in `.factory/verify.json` (Python syntax compilation and unit test suite).

```sh
python3 -m unittest discover -s tests -v
python3 -m py_compile orrery.py swarm.py providers.py sitescan.py
node --check public/app.js
node tests/test_scan_ui.mjs
node tests/test_dashboard_ui.mjs
node tests/e2e_dashboard.mjs
node tests/e2e_full_scan.mjs
node tests/e2e_recommendations.mjs
node tests/e2e_knowledge.mjs
node tests/e2e_nvidia.mjs
node tests/e2e_workers.mjs
node tests/e2e_worker_handoff.mjs
node tests/e2e_systems_updates.mjs
node tests/e2e_evidence_gaps.mjs
node tests/e2e_user_experience.mjs
```

Unit/client tests use temporary data and offline transports. The browser E2E
suite starts a real server with a separate temporary SQLite database, scans up
to two public QuoteOtter pages, and exercises explicit fictional research,
passage comparison, decisions, saved reports, brand edits and exports. It does
not call paid model providers or modify your application data.

The separate full-crawl browser suite uses an explicit generated-site transport
with over 120 pages and nested/cyclic sitemaps, exercising the real scanner, API
and SQLite store. It verifies uncapped discovery, an accepted 100-page cap and
honest incomplete coverage after a page failure. No frontend route mocks are used.

The E2E runner uses an existing Playwright installation and Chromium/Chrome;
it installs nothing. Set `PLAYWRIGHT_MODULE_PATH` to an installed Playwright
entry point on other hosts. `ORRERY_E2E_ARTIFACT_DIR` chooses the output directory
for screenshots and a browser trace; otherwise it uses a temporary directory.

## Included and deferred

Included: public website scanning, verified page observations, scan history and
comparisons, grounded buyer questions, local projects, one live provider adapter, role/task timeline, observed
mentions/citations, source inspection, evidence-qualified findings, cancellation,
budget controls, decisions, Forge, and Markdown/JSON exports.

Deferred: public hosting, organization login/SSO, six-engine consumer collection,
licensed keyword/backlink inventories, automated billing, CMS publishing, and
recurring portfolio monitoring.

The original `prototype/orrery.html` remains unchanged as the user's reference.
Planning in `_bmad-output/` is retained; the latest user request superseded BMAD
menus with immediate implementation. See `docs/mvp-build.md` for the build contract.

## Provider references

- [OpenAI web search](https://developers.openai.com/api/docs/guides/tools-web-search)
- [OpenAI pricing](https://developers.openai.com/api/docs/pricing)
- [Structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs)

## Upstream inspiration

The URL-first audit, verification, history and cockpit conventions were informed by
[AgriciDaniel/claude-seo](https://github.com/AgriciDaniel/claude-seo/tree/4b99de2f7de7e7d5247042e5fb5b4ea9368ef734).
The scan implementation uses Python's standard library and Orrery's existing
pinned public HTTP transport. No Claude Code plugin installation or FLOW prompt
import is required. See `docs/site-scan-build.md` for the implementation contract.


## Improve pages

Open `http://127.0.0.1:8787/?view=improve` and select a saved brand.

1. Import a page-level GSC or PostHog CSV with its source domain and date range.
   Blank templates show the accepted columns. PostHog also requires the goal name
   and traffic segment. Imports contain aggregate page metrics, not visitor data.
2. Choose an opportunity or expand Captured pages to select another existing page.
   Without metrics, scan evidence remains usable and performance is unknown.
3. Prepare a manual guided revision packet or explicitly choose NVIDIA for a
   source-linked partial revision. Review the frozen evidence and edit the draft.
4. Approve the reviewed version, then export it for manual publication through your
   existing CMS. Record its URL and publication date after the human publishes.
5. Import equivalent follow-up windows and evaluate the observed changes. Baseline
   windows end before publication; follow-up windows begin after it. Missing,
   mismatched, overlapping or zero-exposure data remains insufficient.

Import baseline metrics before preparing a cycle if you plan to measure it later.
A data-free draft preserves an unknown baseline. Prepare a new measurement cycle
with imported baselines instead of rewriting that historical snapshot.

Orrery stores original metadata/excerpts, revision versions, approvals and journal
entries. Retain the full CMS original separately for rollback. This MVP uses CSV
inputs; it does not authenticate GSC/PostHog properties, publish to your website,
start recurring jobs, or establish that a revision caused a metric change.

Additional verification:

```sh
python3 -m unittest tests.test_growth tests.test_growth_api -v
node --check public/growth.js
node tests/e2e_growth.mjs
```
