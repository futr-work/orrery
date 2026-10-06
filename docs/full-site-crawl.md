# Full-site crawl contract

The user rejected the 20-page ceiling on 2026-10-05. The default workflow is a
full public-site crawl, discovering URLs from robots-declared sitemaps, nested
sitemap indexes and internal links, until the crawlable frontier is exhausted.
Sampling is an explicit optional choice. Existing saved samples stay labeled.

## Interface

`normalize_scan_limits(payload)` in sitescan.py is the shared API/scanner policy.
It returns `crawl_mode` (`full` by default, or `sample`), `max_pages` (null for
uncapped full discovery, positive integer for an optional cap), `max_requests`
and `max_seconds`. Full defaults are 20,000 requests and 3,600 seconds; sample
defaults are 10 pages, 24 requests and 60 seconds. Explicit page-only callers
without crawl_mode retain limited-scan compatibility. A user-entered 100-page
cap must be accepted by both the form and API. There is no 20-page ceiling.

Limits other than optional page sampling are finite operational controls. If
they stop the crawl, the report is incomplete and says why. Discovery/resource
limits must never silently produce a complete claim.

## Coverage schema

The scanner publishes `crawl_mode` and a `coverage` object with:

- `complete`: true only after discovery and crawlable frontier exhaustion without
  failed retrieval/discovery truncation.
- `discovered`, `checked`, `remaining`, `failed`, `blocked`, `skipped`: integer counts.
- `sitemaps_checked`: integer count.
- `pending_urls`, `failed_urls`, `blocked_urls`, `skipped_urls`: inspectable URL lists.
- `discovery_limited`: boolean, with an explicit warning when true.

Robots-blocked and excluded paths are accounted for rather than represented as
successfully checked. A missing optional sitemap is not itself a crawl failure.
One failed page must not abort all remaining pages. Duplicate URLs and cyclic
sitemaps are deduplicated. All relevant child sitemaps are processed rather than
only the first child. Existing host/port/public-network guards remain enforced.

## Transport and storage

Pinned HTTP remains the transport. It gains optional bounded document sizes and
bounded gzip decoding for compressed sitemaps, preserving small defaults for
existing model-source fetches. Scanner default transport can request larger
sitemap documents. Truncation/error is reported as incomplete discovery.

Large scans retain SQLite persistence, cancellation, comparisons and export.
Progress persistence is throttled when needed so whole-scan snapshots are not
rewritten per HTTP request at scale. Increase the old 2 MB scan-record ceiling
to support realistic full-site reports; fail explicitly if storage limits stop
the operation. No secrets, new dependencies or paid integrations are introduced.

## Verification

Regression tests must include an uncapped generated site with over 100 pages,
multiple child/nested sitemap indexes, cycle handling, a wide link page, failure
continuation, truthful partial coverage and API acceptance of 100 pages. Browser
E2E must exercise the full-crawl default through a real server/scanner/store and
verify more than 20 pages persisted. A real QuoteOtter full crawl is also checked.
Browser fixtures are explicit controlled transport inputs, not frontend route
stubs or consumer-search observations.

The scope is public HTML and discoverable crawlable URLs. Rendering JavaScript,
private/login pages, Google indexing and consumer engine citations are separate
capabilities and cannot be claimed by completing this crawl.

## Implemented and verified

The 20-page form/API/scanner ceiling, first-child sitemap shortcut and silent
80-link cutoff were replaced. Compressed sitemap transport uses bounded decoding;
sitemap-declared query pages retain their identities and obey query-specific
robots rules. Optional limits reject non-finite, fractional or invalid inputs.
An admitted-request stop keeps the current unchecked URL pending; HTTP errors are
saved as evidence and keep coverage incomplete while other URLs continue.

Root verification passed 99 Python tests, 31 client behavior checks, four full-crawl
browser journeys and five existing dashboard journeys. The generated browser site
has over 120 pages; its transport is explicitly a fixture. The real QuoteOtter
full crawl stored `scan_32ed1074d8a9422d`: 40 discovered, 40 checked, zero remaining,
zero failures, six excluded tracking variants, 42 HTTP requests, 9.127 seconds,
complete coverage for the discovered crawlable frontier.

Live validation found one additional destination linked only with UTM parameters.
Ordinary links now strip known tracking-only parameters and discover the canonical
destination while preserving excluded variant provenance. Content-bearing query
traps stay excluded from ordinary links; authoritative sitemap queries stay intact.

The standard document sizes/compression behavior were checked against the
[Sitemaps protocol](https://www.sitemaps.org/protocol.html). Runtime reports,
screenshots and traces are under the canonical `full-site-crawl` evidence directory.
No model calls, paid services, dependency installation or recurring scans were used.
