# Website scan MVP contract

This records the initial bounded-sample implementation. The user's full-site
crawl request supersedes its original 10/20-page limits; see
[full-site-crawl.md](full-site-crawl.md) and README.md for the current defaults,
coverage contract and verified full-crawl behavior.

User authorized the URL-first website scan on 2026-10-05. Implement directly;
preserve existing projects, research and Forge. Python stdlib and current plain JS.
No added dependencies, installers, paid provider calls, publishing or recurring work.

## Ownership
Root: orrery.py persistence/API/async dispatch, docs and final validation.
Backend executor: sitescan.py and providers.py raw document fetch support only.
Frontend executor: public/index.html, public/app.js, public/style.css only.
Test engineer: tests/test_sitescan.py, tests/test_scan_api.py, tests/test_scan_ui.mjs only.
Contributors are not alone; do not revert others. No agent commits. Root commits
explicit coherent batches. Use canonical operator bin/aw run orrery for repo commands.

## API
Existing Host/Origin/CSRF guards apply. No arbitrary provider endpoint from UI.

POST /api/site-scans {url,client_request_id,max_pages?:10,max_requests?:24,max_seconds?:60}
  -> queued Scan. Same normalized URL + request ID reuses the ID without new work.
GET /api/site-scans?url=<url> -> latest-first saved scans (max20); optional URL filter.
GET /api/site-scans/:id -> Scan including current progress and results.
POST /api/site-scans/:id/cancel {} -> Scan; stop new requests, keep captured evidence.
GET /api/site-scans/:id/export?format=json|markdown -> report download.

Scan fields:
{id,url,status,created_at,updated_at,completed_at:null,collection_mode:"public-html",
 project_hint:{brand,domain,scenario:null|software|product|local,basis,inferred:true},
 limits:{max_pages,max_requests,max_seconds},
 progress:{pages_scanned,requests,elapsed_seconds},
 pages:[],findings:[],buyer_questions:[],resources:[],roles:[],warnings:[],
 stopping_reason:null,error:null,changes:null|{baseline_id,pages_compared,items:[]}}
status: queued|running|completed|partial|cancelled|failed.
Page: {id,url,status_code,collected_at,title,meta_description,canonical,meta_robots,
 h1:[],h2:[],schema_types:[],jsonld_errors:[],word_count,content_hash,text_excerpt,
 internal_links:[],content_type,raw_html_only:true}. Short excerpts; no complete HTML persisted.
Finding: {id,category:technical|content|schema,title,severity:high|medium|low|info,
 status:"verified_observation",summary,evidence:[{page_id,url,field,observed}],
 proposed_action,verification_plan,impact_status:"unmeasured"}.
Question: {question,rationale,evidence_urls:[]}.
Role: {role,status,summary}; deterministic checks, never claim live LLM agents ran.
Change: {url,field,before,after}; unknown or uncrawled fields do not count as removals.

## Scanner interface (backend executor)
sitescan.normalize_scan_url(value) -> canonical HTTP(S) URL, strips fragment/query;
reject credentials, localhost/local hostnames and literal private/reserved IPs.
sitescan.SiteScanner(fetcher=None).scan(url,limits,update=None,cancelled=None) -> result
  update(partial_result) publishes progress; cancelled() reads durable stop state.
Default fetcher providers.fetch_public_document(url,timeout_seconds=6,max_redirects=3,
on_request=None) -> {url,requested_url,status_code,headers,content_type,html,text,title}.
on_request(url) is invoked before each actual HTTP request including redirects,
allowing strict same-site scope, count/deadline/cancel admission. Reuse pinned public
IP transport and validated TLS. Every redirected destination must be checked.
Existing fetch_public_page behavior and signature remain compatible.
sitescan.compare_scans(previous,current) -> changes object using matching captured URLs.

Hard upper bounds:20 pages,60 requests,180 active seconds. Default10/24/60.
Robots first. Respect OrreryMVP/* disallow rules including redirected page paths.
Missing robots404 permits crawling; robots fetch failures/429/5xx yield an explicit
incomplete result rather than bypass. Same hostname plus www counterpart only;
no subdomains, logout/cart/checkout routes, form submissions, assets or query crawl.
Discover at most2 sitemap resources and a bounded URL queue. Limit XML and HTML
size. Do not render/execute site JavaScript. Label raw-HTML scope and incomplete coverage.
Use public GETs only; no active vulnerability probing or access-control bypass.

## Behavior
Scan website is the primary starting action and works without model keys.
Show source URL/time, coverage, observed page facts and actionable findings.
Don't treat missing schema/canonical as universal ranking failures, robots rules
as measured indexing, or page readiness as observed answer-engine visibility.
Verify finding predicates against preserved page facts. No invented SEO score.
Infer brand/type conservatively, expose the basis, keep user's existing metadata.
Suggested buyer questions fill the research form; they never auto-dispatch a model.
Prefer an existing project for matching domain; otherwise create from the hint,
label an unknown type as an unconfirmed default and allow editing. Live mode still
requires the user's key. Saved scan/history views incur no model calls or new crawl.
Persist progress, reports and comparisons in existing SQLite data location. Restart
marks interrupted scans partial; never automatically resumes network work.

## Verification
Meaningful offline fixtures: metadata/schema extraction, verified findings, robots
disallow and unavailable robots, sitemap/internal-link scope, redirect admission,
request/page/time limits, cancellation, scan comparison and question grounding.
API guards, duplicate admission, persistence/restart, export and failure states.
Pure DOM/JS tests for the new flow as appropriate; no new browser libraries.
Browser automation for localhost was explicitly policy-blocked in the previous
turn. Do not bypass via another browser, raw CDP or alternate automation. Root will
report the visual verification limit and use API plus client contract tests.

## Upstream inspiration
AgriciDaniel/claude-seo commit4b99de2f7de7e7d5247042e5fb5b4ea9368ef734:
parse_html.py, sitemap_discovery.py, seo-audit workflow, validation framework,
drift snapshots and cockpit source/missing-data conventions. Adapt ideas for our
stdlib runtime; no wholesale install. Retain MIT notices if copying actual code;
FLOW prompts have separate CC BY4 attribution and are outside this implementation.
