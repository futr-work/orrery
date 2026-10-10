# Ranked Orrery gaps from Backlinko research

**Implementation update:** The reviewed catalog is now used by the application.
See [runtime coverage](../../backlinko-runtime.md) for the implemented guards,
link graph and passage/draft guidance, plus the remaining roadmap. This report
preserves the original pre-implementation audit and its code snapshot.

Audited code: `61b7391a088918887f2eb5231fad5261ed6d5a1f`. Research date: 2026-10-10. Snapshot: 475 unique retrieved sources; 21 complete extracted-main-text reviews; 16 grounded findings. First batch is ten ranked items, not authorization to implement a third party's fifty fixes.

## What is already present

Bounded full-site raw crawling, coverage accounting, metadata/canonical/schema facts, captured content evidence, deterministic recommendation validation, bounded provider missions, human-reviewed revision exports, page-level analytics CSVs, observational before/after checks and budget/cancel controls are implemented. The main opportunity is stronger evidence and better decisions, not a larger flat checklist.

## First batch

| Rank | ID | Finding | Classification | Effort |
| ---: | --- | --- | --- | --- |
| 1 | [G01](#g01) | Merge repeated matching robots groups | confirmed bug | small |
| 2 | [G02](#g02) | Reject changed numerical claims despite valid citations | confirmed bug | small to medium |
| 3 | [G03](#g03) | Separate unchanged drafts from useful revisions | validated quality gap | small to medium |
| 4 | [G04](#g04) | Compare rendered content with raw HTML | partial capability | medium |
| 5 | [G05](#g05) | Import query evidence for buyer intent | partial capability | medium |
| 6 | [G06](#g06) | Retain and analyze the internal-link graph | partial capability | medium |
| 7 | [G07](#g07) | Identify the missing buyer decision passage | partial capability | medium |
| 8 | [G08](#g08) | Resolve brand and product facts across sources | partial capability | medium |
| 9 | [G09](#g09) | Aggregate observed mentions and citation owners | partial capability | medium |
| 10 | [G10](#g10) | Replay a finite representative buyer prompt panel | partial capability | medium |

## Findings and acceptance criteria

<a id="g01"></a>

### G01 · Merge repeated matching robots groups

**P0 · confirmed bug · first batch · small**

Trigger: A robots.txt contains two equally specific matching user-agent groups.

Current behavior: Only the first matching group is selected; a later disallow can be ignored.

Change: Combine all groups at the winning specificity before applying existing path precedence.

Code evidence: [sitescan.py:800](/Users/admin/orrery/sitescan.py:800).

Verification: Synthetic parser reproduction; restricted Backlinko path was never fetched.

Acceptance:

- Two wildcard groups enforce both disallows.
- Repeated specific groups merge and still override wildcard groups.
- Longest-rule and equal-length allow precedence remain correct.

Reviewed principles: [TECH-02](https://backlinko.com/technical-seo-guide).

Dependencies: RFC 9309 sections 2.2.1 and 2.2.2

<a id="g02"></a>

### G02 · Reject changed numerical claims despite valid citations

**P0 · confirmed bug · first batch · small to medium**

Trigger: A draft changes a source number to a substring, such as 1000 to 10.

Current behavior: Numeric substring presence can pass the source-support check and mark the draft provenance_checked.

Change: Match complete normalized numeric tokens with compatible units/context and distinguish provenance from claim support.

Code evidence: [growth.py:709](/Users/admin/orrery/growth.py:709).

Verification: Local fake NVIDIA draft reproduced acceptance of Cost 1000 as evidence for The package costs 10; no live model/network used.

Acceptance:

- Source 1000 cannot support a claim of 10.
- Thousands separator normalization accepts 1,000 as 1000 under explicit policy.
- Percent, currency and dates cannot change units silently.
- Known source quotes alone do not mark a changed claim supported.

Reviewed principles: [CONTENT-02](https://backlinko.com/seo-copywriting), [AEO-07](https://backlinko.com/scale-content).

<a id="g03"></a>

### G03 · Separate unchanged drafts from useful revisions

**P0 · validated quality gap · first batch · small to medium**

Trigger: The proposed lead or metadata duplicates captured content.

Current behavior: A manual lead can copy the first excerpt, and version/approval checks do not test whether reader-facing content changed.

Change: Compare proposed reader-facing sections and metadata with captured evidence; flag no-op drafts and require an explicit value statement.

Code evidence: [growth.py:731](/Users/admin/orrery/growth.py:731), [growth.py:777](/Users/admin/orrery/growth.py:777).

Verification: Manual packet behavior and approval path inspected; prior accepted draft reproduced an existing lead.

Acceptance:

- Identical lead is held or clearly marked no_new_reader_value_detected.
- Packet labels do not count as changed reader-facing content.
- A sourced substantive addition can proceed to human review.
- Incomplete excerpts produce unknown novelty, not a guaranteed information-gain score.

Reviewed principles: [CONTENT-03](https://backlinko.com/write-a-blog-post), [CONTENT-05](https://backlinko.com/skyscraper-technique), [AEO-07](https://backlinko.com/scale-content).

<a id="g04"></a>

### G04 · Compare rendered content with raw HTML

**P1 · partial capability · first batch · medium**

Trigger: Raw HTML shows a thin shell, repeated title or homepage canonical while users see a full page.

Current behavior: Raw public HTML is collected; rendered evidence is explicitly not_measured.

Change: Add optional bounded selected-page rendering and persist title/canonical/headings/body/schema differences with capture time.

Code evidence: [sitescan.py:42](/Users/admin/orrery/sitescan.py:42), [orrery.py:1263](/Users/admin/orrery/orrery.py:1263).

Acceptance:

- Fixture SPA distinguishes raw shell from rendered article.
- Rendered-only content is observed without claiming Google indexing.
- Timeouts, request limits and rendering failures preserve unknown status.
- External/private network admission stays bounded.

Reviewed principles: [TECH-02](https://backlinko.com/technical-seo-guide), [AEO-02](https://backlinko.com/answer-engine-optimization-aeo).

Dependencies: A supported renderer/runtime is required; dependency choice is a later implementation decision.

<a id="g05"></a>

### G05 · Import query evidence for buyer intent

**P1 · partial capability · first batch · medium**

Trigger: Users upload query-level GSC data or recommendations rely mainly on route names.

Current behavior: Growth accepts page metrics and rejects query/date/device grouped exports; buyer tests are route/content hypotheses.

Change: Add a separate privacy-bounded query-to-page intake with explicit intent basis and overrides; preserve existing page-metric contracts.

Code evidence: [growth.py:230](/Users/admin/orrery/growth.py:230), [recommendations.py:326](/Users/admin/orrery/recommendations.py:326).

Acceptance:

- A supported query/page export maps queries to known URLs.
- Ambiguous or mixed-grain CSVs fail clearly.
- Buyer tests use observed needs rather than copied blog titles.
- Missing query evidence remains an inference and cannot prove SERP fit.

Reviewed principles: [TECH-06](https://backlinko.com/hub/seo/search-intent), [CONTENT-01](https://backlinko.com/seo-strategy), [CONTENT-02](https://backlinko.com/seo-copywriting).

<a id="g06"></a>

### G06 · Retain and analyze the internal-link graph

**P1 · partial capability · first batch · medium**

Trigger: A full crawl finds many links but recommendations cannot show which source page should link to a destination.

Current behavior: Links support crawl discovery; public page records expose only counts and truncated samples.

Change: Capture bounded source/destination/anchor edges, compute inlinks and click depth, and propose relevant placements with context.

Code evidence: [sitescan.py:624](/Users/admin/orrery/sitescan.py:624), [sitescan.py:1348](/Users/admin/orrery/sitescan.py:1348).

Acceptance:

- Fixture sitemap-only page is an orphan candidate within measured coverage.
- Truncated discovery prevents an absolute orphan claim.
- Anchor text and source URL justify each placement.
- Graph retention caps do not truncate crawl discovery.

Reviewed principles: [TECH-04](https://backlinko.com/hub/seo/internal-links), [CONTENT-06](https://backlinko.com/rank-high-on-google).

<a id="g07"></a>

### G07 · Identify the missing buyer decision passage

**P1 · partial capability · first batch · medium**

Trigger: A page already contains an answer or table, but a recommendation still needs to explain the specific buyer gap.

Current behavior: Content evidence and deterministic strengths exist; they do not systematically map customer questions to supporting answer passages.

Change: Map question, current passage, source support and missing decision criterion; draft only the specific supported addition.

Code evidence: [growth.py:531](/Users/admin/orrery/growth.py:531), [recommendations.py:305](/Users/admin/orrery/recommendations.py:305).

Acceptance:

- An existing answer prevents a generic add FAQ recommendation.
- A missing decision criterion names its question, location and source.
- Truncated evidence is marked insufficient.
- Formatting alone is not labeled improved AI visibility.

Reviewed principles: [AEO-02](https://backlinko.com/answer-engine-optimization-aeo), [TECH-03](https://backlinko.com/on-page-seo), [CONTENT-02](https://backlinko.com/seo-copywriting).

Dependencies: Query/intent intake improves confidence.

<a id="g08"></a>

### G08 · Resolve brand and product facts across sources

**P1 · partial capability · first batch · medium**

Trigger: Owned and third-party pages use conflicting aliases, features, dates or prices.

Current behavior: Project and route/category evidence exists without a dated cross-source entity relationship ledger.

Change: Record canonical entities, aliases and supported relationships; surface contradictions without silently choosing a winner.

Code evidence: [recommendations.py:326](/Users/admin/orrery/recommendations.py:326), [nvidia.py:104](/Users/admin/orrery/nvidia.py:104).

Acceptance:

- Brand aliases map to one entity while distinct products remain separate.
- Conflicting feature or price statements retain both sources and dates.
- Unknown relationships are not invented.
- No undocumented consumer-product inspection is required.

Reviewed principles: [AEO-06](https://backlinko.com/entity-seo), [AEO-03](https://backlinko.com/ai-seo).

<a id="g09"></a>

### G09 · Aggregate observed mentions and citation owners

**P1 · partial capability · first batch · medium**

Trigger: Several missions cite rivals, retailers or independent sources while the brand is merely mentioned.

Current behavior: Individual missions retain citations and consulted sources; captured NVIDIA analysis is a fixed-evidence surface.

Change: Aggregate observed brand mentions, owned citations, third-party citations and consulted-only sources across comparable missions.

Code evidence: [providers.py:757](/Users/admin/orrery/providers.py:757), [swarm.py:376](/Users/admin/orrery/swarm.py:376), [swarm.py:288](/Users/admin/orrery/swarm.py:288).

Acceptance:

- A consulted URL is not counted as a citation.
- Mention without owned citation remains distinct.
- Two fixtures produce reproducible host/source-category counts with denominators.
- NVIDIA captured-source output is separated from OpenAI search API observations.

Reviewed principles: [AEO-01](https://backlinko.com/ai-search-strategy), [AEO-03](https://backlinko.com/ai-seo), [TECH-05](https://backlinko.com/seo-competitor-analysis).

<a id="g10"></a>

### G10 · Replay a finite representative buyer prompt panel

**P1 · partial capability · first batch · medium**

Trigger: A single answer or unrelated set of prompts is treated as the brand visibility result.

Current behavior: Bounded missions and fixed-evidence Forge comparisons exist; a versioned repeated sampling protocol is missing.

Change: Version intent/follow-up prompts and run a finite set of repetitions under preserved provider/model/search/locale settings.

Code evidence: [nvidia.py:155](/Users/admin/orrery/nvidia.py:155), [swarm.py:654](/Users/admin/orrery/swarm.py:654), [orrery.py:705](/Users/admin/orrery/orrery.py:705).

Acceptance:

- Comparable periods require matching panel and settings.
- Failures, repetitions and denominators remain visible.
- Stop/time/call/cost caps are enforced before dispatch.
- API samples do not claim consumer-product or population-wide rankings.

Reviewed principles: [AEO-05](https://backlinko.com/generative-engine-optimization-geo), [AEO-01](https://backlinko.com/ai-search-strategy).

Dependencies: Use supported adapters and existing budget admission; no recurring monitoring activation.

<a id="g11"></a>

### G11 · Choose refresh, consolidation or creation with evidence

**P2 · partial capability · later · medium**

Trigger: Two captured pages overlap in intent, or an existing relevant page could answer the proposed new topic.

Current behavior: Improve ranks existing-page opportunities, but does not produce an explicit cross-page intent overlap decision.

Change: Add a planning decision with evidence, uncertainty and affected URLs; destructive website actions stay human-reviewed.

Code evidence: [growth.py:315](/Users/admin/orrery/growth.py:315), [recommendations.py:326](/Users/admin/orrery/recommendations.py:326).

Acceptance:

- Existing relevant URL can lead to a refresh recommendation.
- Consolidation candidates include overlap and destination rationale.
- Low traffic alone never triggers deletion.
- Absent backlink/business evidence is labeled unknown.

Reviewed principles: [TECH-07](https://backlinko.com/hub/seo/content-audits), [CONTENT-01](https://backlinko.com/seo-strategy), [TECH-06](https://backlinko.com/hub/seo/search-intent).

Dependencies: Query evidence and internal graph improve the decision.

<a id="g12"></a>

### G12 · Verify that the approved revision is actually live

**P2 · partial capability · later · small to medium**

Trigger: The user records publication but the live page still contains an earlier revision.

Current behavior: Publication is explicitly user-reported; no CMS write or live verification is claimed.

Change: Re-fetch the target and compare relevant proposed fields/passages, separating raw verification from rendered verification.

Code evidence: [growth.py:407](/Users/admin/orrery/growth.py:407).

Acceptance:

- Changed raw content can be marked observed_live_raw with URL/time.
- An unchanged page produces mismatch or inconclusive.
- Dynamic or truncated content cannot falsely confirm publication.
- No customer-site writes occur during verification.

Reviewed principles: [TECH-03](https://backlinko.com/on-page-seo), [AEO-07](https://backlinko.com/scale-content).

<a id="g13"></a>

### G13 · Check cited source availability and freshness

**P2 · partial capability · later · medium**

Trigger: A cited fact relies on an old, changed or unavailable external page.

Current behavior: External URLs and date signals are captured; they are not revalidated or treated as dated claim-support records.

Change: Optionally verify cited public URLs, preserve redirect/status/date observations and hold unsupported current claims.

Code evidence: [recommendations.py:305](/Users/admin/orrery/recommendations.py:305), [growth.py:531](/Users/admin/orrery/growth.py:531).

Acceptance:

- Broken and off-scope sources are visible without evasive retries.
- No date yields unknown freshness.
- A recent timestamp alone cannot prove claim support.
- Fetch limits, robots and public-network guards remain enforced.

Reviewed principles: [CONTENT-04](https://backlinko.com/content-study), [AEO-06](https://backlinko.com/entity-seo), [TECH-07](https://backlinko.com/hub/seo/content-audits).

<a id="g14"></a>

### G14 · Add controls and uncertainty to outcome evaluation

**P2 · partial capability · later · medium**

Trigger: A published page improves while seasonality, site-wide changes or low exposure could explain the difference.

Current behavior: Equal non-overlapping windows and compatible imports are required; deltas are already labeled observational.

Change: Optionally freeze comparable control URLs, retain segment/settings changes and report exposure plus uncertainty before keep/revise advice.

Code evidence: [growth.py:816](/Users/admin/orrery/growth.py:816).

Acceptance:

- Site-wide shifts appear beside target-page shifts.
- Zero/low exposure yields insufficient evidence.
- Incompatible segments or windows remain rejected.
- A control comparison still does not assert causal proof without an appropriate design.

Reviewed principles: [CONTENT-04](https://backlinko.com/content-study), [AEO-08](https://backlinko.com/content-strategy).

Dependencies: Sufficient compatible target/control measurements are required.

<a id="g15"></a>

### G15 · Replace manual analytics intake with optional connectors

**P2 · deferred integration · later · medium to large**

Trigger: Users need current GSC/PostHog data without repeated CSV uploads.

Current behavior: Validated immutable CSV imports work; authenticated connectors are absent.

Change: Add optional read-only connector intake with verified property/domain, scopes and periods, normalized to existing import records.

Code evidence: [growth.py:170](/Users/admin/orrery/growth.py:170), [growth.py:200](/Users/admin/orrery/growth.py:200).

Acceptance:

- Mocked responses preserve the same validation rules as CSV.
- Wrong property/domain is rejected.
- Missing scopes show needs_connection.
- PostHog model telemetry is separate from target-site conversion analytics.

Reviewed principles: [AEO-08](https://backlinko.com/content-strategy), [TECH-01](https://backlinko.com/seo-checklist).

Dependencies: Provider credentials and explicit property selection; no account access granted by this research.

<a id="g16"></a>

### G16 · Add an optional permitted SERP evidence adapter

**P2 · deferred integration · later · medium to large**

Trigger: A question requires actual query/locale/device competitor evidence.

Current behavior: OpenAI web-search observations do not provide a conventional SERP competitor/rank dataset.

Change: Support a provenance-labeled SERP import or permitted provider adapter; keep search ranking and AI-answer samples distinct.

Code evidence: [providers.py:593](/Users/admin/orrery/providers.py:593).

Acceptance:

- Fixture result rows retain query/locale/device/time/source.
- SERP observations do not merge into AI citation denominators.
- Missing live data remains unknown.
- No paid account or consumer-search scraping is activated by this research.

Reviewed principles: [TECH-05](https://backlinko.com/seo-competitor-analysis), [TECH-06](https://backlinko.com/hub/seo/search-intent), [CONTENT-01](https://backlinko.com/seo-strategy).

Dependencies: Permitted data source, budget and provider contract.

## Primary-policy checks and excluded shortcuts

- Merge matching robots groups according to [RFC 9309](https://www.rfc-editor.org/rfc/rfc9309.html). The restricted Backlinko path was never requested.
- Google describes [crawling, rendering and indexing separately](https://developers.google.com/search/docs/crawling-indexing/javascript/javascript-seo-basics). Raw capture is not proof of indexing.
- [Google AI-feature guidance](https://developers.google.com/search/docs/appearance/ai-features) requires no special AI text file or schema. Do not create a mandatory llms.txt score or a guaranteed AI inclusion check.
- [OpenAI web-search output](https://developers.openai.com/api/docs/guides/tools-web-search) distinguishes inline citations from consulted sources. API observations do not establish consumer-product parity.
- [Google spam policies](https://developers.google.com/search/docs/essentials/spam-policies#scaled-content) make reader value central. Article length, bulk generation and paraphrased publisher content are not useful success criteria.

Customer CMS/hosting parity, automatic content pruning, purchased-link schemes, unsolicited outreach and automatic publishing are not findings in this report. Historical case results are not expected results for Orrery users. Fresh API integrations require credentials and property validation at implementation time.

This research did not change production behavior. The two bug reproductions used local synthetic inputs; the remaining capability findings came from a read-only code audit. Proposed acceptance tests are future implementation requirements, not claims that those features already pass.
