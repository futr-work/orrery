# Reviewed SEO/AEO guidance in Orrery

Orrery now loads the 21 reviewed original principle cards from
`docs/research/backlinko/principles.jsonl` at runtime. The ZIP remains a portable
research export; running Orrery does not depend on an external ZIP or a model key.
The wider 475-source discovery index is not treated as fully reviewed advice.

## What uses the guidance

- Website recommendations select relevant principles for the observed issue.
  Canonical/title repairs receive technical guidance, not a blog-writing brief.
  Each action retains customer-page evidence, a proposed change, a recheck, and
  clickable research sources under **Why this recommendation**.
- Page review maps captured question headings to observed answer passages and
  separates evidence completeness from adequacy. Unsampled answers remain
  unknown. Existing answers and criteria are preserved rather than automatically
  receiving generic FAQ, schema or article-length advice.
- Improve pages freezes the selected guidance and review with the page evidence.
  Both manual packets and NVIDIA writer prompts use that context. Guidance is
  editorial rationale; it cannot support a factual claim about the customer.
  Saved cycles and exports retain the actual guidance they used.
- Draft verification rejects numbers supported only by substrings, mismatched
  signs/units or rounded large values. It checks exact numeric values in cited
  quotes and keeps source-reference validity separate from factual entailment.
- An unchanged native draft is held. Manual packets retain an unknown reader
  delta until a comparison can establish one; clicking approval records human
  review, not proof of new reader value. Every draft still requires human review.
- Full crawls retain a bounded internal-link graph with anchors, inlinks and
  click depths. An isolated sitemap page gets a proposed relevant source and
  destination only within complete captured coverage. Legacy or truncated graphs
  do not establish orphan pages. Progress stays lightweight; the graph is built
  at terminal publication.
- Repeated equally specific robots groups are combined before path evaluation.

## Use

Open **Improve pages**, select the existing brand and page, then choose
**Prepare draft workspace**. Expand **Why this draft** for the relevant sources.
Evidence limitations and revision-delta warnings sit beside approval. Manual
drafts work without a model key. Native writer mode requires a connected NVIDIA
key; keys remain process-only and must be reconnected after a server restart.
Orrery exports revisions for manual publication and does not modify the website.

`GET /api/knowledge` exposes catalog availability, version, reviewed-source count
and source cards. Bootstrap reports `reviewed_guidance_available`. A missing or
invalid catalog is unavailable; it cannot silently become invented advice.

The knowledge API is read-only. Catalog loading is bounded and cached; response
cards are copied so a caller cannot mutate guidance used by a later request.
No model request, recurring collection, dependency installation or publishing is
triggered by loading or displaying the guidance.

## Scope of the original findings

This is a working integration, not completion of the entire 16-item roadmap.

| Finding | Current implementation |
| --- | --- |
| G01 robots groups | Fixed and regression-tested |
| G02 numerical claims | Fixed full-token/sign/unit/exact-value checks; semantic factual review remains human |
| G03 unchanged drafts | Native no-op hold, separate delta and human-review acknowledgement; semantic information gain remains a review |
| G06 internal graph | Bounded crawl graph and evidence-based placement proposals |
| G07 buyer passages | Captured heading/answer mapping with honest sample limits |
| G04 rendered HTML | Worker handoffs now capture/check desktop/mobile DOM and supplied interactions; site scans remain raw HTML |
| G05 query-level intake | Page-level CSV support remains; separate query intake is not implemented |
| G08 entity relationships | Worker briefs freeze reviewed brand facts with released/planned status; cross-source entity relationship inference remains deferred |
| G09 citation landscape | Existing per-mission observations remain; cross-mission aggregation is not implemented |
| G10 repeated prompt panels | Existing bounded missions/Forge remain; versioned repeated panels are not implemented |
| G11 consolidation planning | Worker briefs propose refresh/section/new-page decisions from inventory; cross-page merge planning remains deferred |
| G12 live revision verification | Worker handoffs independently check public HTML against approved revisions; legacy manual journal entries remain user-reported |
| G13 source freshness | Link/date observations remain; external source revalidation is not implemented |
| G14 controls and uncertainty | Compatible observational pre/post imports remain; holdout controls are not implemented |
| G15 authenticated analytics | CSV imports remain; no accounts were connected |
| G16 permitted SERP adapter | No provider/account or SERP adapter was provisioned |

Raw delivery checks, source references and local tests do not establish search
indexing, consumer-platform visibility, citation uplift or causal growth.

## Verify

```sh
python3 -W error::ResourceWarning -m unittest discover -s tests -q
python3 -m py_compile knowledge.py recommendations.py growth.py sitescan.py orrery.py
node --check public/app.js
node --check public/growth.js
node --test tests/test_scan_ui.mjs tests/test_dashboard_ui.mjs
node tests/e2e_knowledge.mjs
node tests/e2e_growth.mjs
node tests/e2e_recommendations.mjs
node tests/e2e_full_scan.mjs
```

The new knowledge browser suite uses a real server, temporary SQLite and offline
fixtures. It exercises source rationale, draft preparation, edited review,
export/reload, mobile layout and console health without model or publish calls.

The implementation passed 206 Python tests with ResourceWarning elevated, 43
existing client checks, and 19 browser journeys: knowledge 5, growth 4,
recommendations 6, and full crawl 4. Python compilation, JavaScript syntax and
diff checks also passed. These validate the local workflows, not SEO outcomes.

## Changed files and simplifications

- Runtime: `knowledge.py`, `recommendations.py`, `growth.py`, `sitescan.py`, `orrery.py`.
- Interface: `public/app.js`, `public/growth.js`, `public/style.css`.
- Verification: `tests/test_knowledge.py`, `tests/test_knowledge_api.py`,
  `tests/e2e_knowledge.mjs`, `tests/test_growth.py`, `tests/test_sitescan.py`.
- Documentation: `README.md`, this file, and `docs/research/backlinko/RANKED-GAPS.md`.

The existing reviewed dataset, SQLite cycles, scan evidence, provider limits,
CSRF guards, manual publication and UI components were reused. No vector
database, dependency, CMS writer, scheduler or parallel project-state system was
introduced. Graph construction runs once per terminal crawl rather than on
every progress update.
