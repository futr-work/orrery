# Recommendations from captured page evidence

Orrery recommends a specific change, with an observed problem, affected URLs,
source evidence and a verification plan. Article headings are source metadata;
they are not improvement recommendations.

## Evidence contract

New scans persist compact `content_evidence` alongside page metadata: main/article
paragraph excerpts, section headings, table structure, outbound source links,
counts and collection limits. The scanner excludes scripts, navigation, footer,
asides and hidden elements. This describes public server-delivered HTML; browser
rendering, source authority and consumer engine visibility remain unmeasured.

Technical recommendations include unexpectedly shared canonical targets,
duplicate titles and absent server-delivered page content. Canonical advice asks
whether each route should be distinct before choosing its preferred URL.
Content proposals require captured body evidence. Complete pages can return
observed strengths without invented gaps. Missing body evidence on an older
scan produces a refresh action, not a claim that the page lacks content.

`GET /api/projects/:id/recommendations` uses the latest scan for the normalized
project domain. `GET /api/site-scans/:id` and exports add derived recommendations
on a copy. These reads call no crawler or model and do not rewrite stored scans.
JSON preserves the original captured fields alongside the derived advice.
Markdown separates recorded findings, current changes and untested buyer tests.

## Product flow

Website check and AI answers show an action-first recommendation panel. Additional fixes
and source evidence use disclosures. Buyer visibility questions are separate,
untested research proposals derived from service/category evidence. Unsupported
page topics produce no invented question. Manual question edits are preserved.
Selecting a question does not start paid research. Missing-key setup and explicit
fictional demos retain their separate flows.

## Verification

Regressions compare different bodies with identical titles, retain existing
answer/table/source strengths, distinguish incomplete evidence from absence,
exercise real HTML head/navigation void tags and main-content selection, and
verify domain isolation and read-only history. Browser journeys exercise the
actual server/store and visible action/evidence/verification presentation.

## Verified result

The saved full QuoteOtter crawl `scan_80be8368c7fc4c68` checked all 40
discovered public URLs, with none pending, failed or robots-blocked. Six tracking
variants were excluded. It captures body structure for all 40 pages, recognizes
six detailed guides and recommends review of 33 non-root canonical targets,
34 duplicated raw titles and sparse server-delivered content. The named home
insurance guide already contains a short answer, a table and source links; no
missing-table/answer/source fix is invented for it.

Verification: 121 Python tests, 41 client checks and 15 real browser journeys
(recommendations, full crawling, research/Forge/history/export) passed. Browser
fixtures use a real server and store, with no paid provider calls. Desktop and
390px phone layouts were checked; live consumer visibility and rendered site
content remain outside this raw HTML scan.
