# Sounding implementation reference for Orrery

Status: Prior implementation and discovery input. Reuse recommendations below are proposals, not accepted Orrery requirements or a completed code migration.
Verified against GitHub on October 2, 2026.
Source session: `/Users/admin/.omp/agent/sessions/-orca-workspaces-firstmate-firstmate-001/2026-09-29T00-48-19-390Z_01a0eaa2-49be-7000-960c-9dde36e996fa.jsonl`.
Relevant original user messages: JSONL lines 5 and 27. The latter explicitly assigned the on-demand AEO diagnostic to Sounding.
Reviewed Sounding main commit: `aa7394928b911a4af2a87764d7ac9fbdbc9d77cc`.

## Original product direction

The user described an on-demand diagnostic: a visitor supplies a buying prompt, the product queries target model APIs, Jev evaluates the returned text using Choice/Score/Noul decisions, and the result is cached so accumulated queries form a growing index.

The original proposal described about 200ms judgment and fractions-of-a-cent cost. Those were proposed characteristics in the session, not performance or cost measurements verified in this review.

## Verified existing implementation

[AEO diagnostic PR #3](https://github.com/hdiesel323/sounding/pull/3) is merged. GitHub records merge time `2026-09-30T02:22:04Z`, equivalent to September 29, 2026 at 7:22 PM Pacific.

- `web/aeo.html` and `POST /api/aeo` implement the prompt entry and diagnostic result flow.
- The two current clients call OpenAI Chat Completions and Gemini generateContent. The reviewed models in source are `gpt-4o-mini` and `gemini-2.0-flash`; their current availability has not been checked by calling them.
- Typesafe System One, model `jev-latest`, evaluates extracted candidate brands using `choice`, `score`, and `noul` questions.
- Results contain brand names, prominence 1–5, a direct-recommendation flag, and confidence. The legacy `cited` label denotes a selected brand, not a verified source URL citation.
- Cloudflare D1, binding `LIMITS`, stores `aeo_index` rows keyed by a normalized-prompt hash. Complete results and durable not-configured skips may be cached; transient unavailable skips prevent persistence.
- The service has prompt validation, server-side credential use, hourly admission controls, and failure/partial-result handling.
- Regression test source exists at `src/aeo.test.mjs`; tests were not rerun during this read-only reference review.

Pinned source: [diagnostic library](https://github.com/hdiesel323/sounding/blob/aa7394928b911a4af2a87764d7ac9fbdbc9d77cc/functions/_lib/aeo.js), [HTTP handler](https://github.com/hdiesel323/sounding/blob/aa7394928b911a4af2a87764d7ac9fbdbc9d77cc/functions/api/aeo.js).

## Other existing modules

- [Page judge PR #1](https://github.com/hdiesel323/sounding/pull/1) is merged. It supplies page extraction and field judgments for titles, descriptions, headings, FAQ/schema presence, source identity, crawler access, and page-shape observations, with confidence bands.
- [Public scans and Agent Export PR #2](https://github.com/hdiesel323/sounding/pull/2) is merged. Agent Export produces Markdown and a machine record of observed page fields, verdicts, failures, and hourly-limit outcomes for a receiving agent.

Pinned source: [Sounding README](https://github.com/hdiesel323/sounding/blob/aa7394928b911a4af2a87764d7ac9fbdbc9d77cc/README.md), [page judge](https://github.com/hdiesel323/sounding/blob/aa7394928b911a4af2a87764d7ac9fbdbc9d77cc/functions/_lib/judge.js), [Agent Export](https://github.com/hdiesel323/sounding/blob/aa7394928b911a4af2a87764d7ac9fbdbc9d77cc/web/agent-export.js).

## Validation boundaries

PR #3 reports inconclusive live validation: 7 of 12 scenarios were exercised. The validation environment lacked OpenAI and Gemini credentials, so real-answer rank tables, cache hits, partial-engine behavior, and extraction behavior against live model responses were not demonstrated there. This is historical validation context, not a statement about current credential availability.

A current read-only request to `https://sounding-77q.pages.dev/aeo` returned HTTP 200, but its title, H1, and `/api/judge` script references match the page-judge surface, not the merged AEO page. The response lacks the AEO page's `/api/aeo` reference. A successful HTTP response therefore does not demonstrate deployment of the new AEO surface. No diagnostic POST or model invocation was made.

Runtime evidence is stored outside the checkout at `/Users/admin/Library/Application Support/agent-workspace/evidence/2026-10/orrery/sounding-prd-reference/source-verification.json`.

This review verifies the merged code and documented design. It does not establish production diagnostic success, real citation gains, current credential access, or the proposed latency/cost claims. No paid model calls were made.

## Reuse candidates and additional work

Reuse candidates include prompt normalization, bounded parallel provider calls, typed judgment questions, result parsing, cache/admission boundaries, page extraction and field judgments, and export packaging.

Orrery's broader research platform, Hyperquery follow-ups, and Forge experiments are additional scope. The present provider requests have no web-search/grounding tools configured. The diagnostic result discards the raw answer text and does not preserve citation URL arrays, retrieved passages, locale, model/prompt-version metadata, or a controlled experiment record.

The cache identity is prompt-only and the reader applies no TTL. Freshness, collection context, versioning, and refresh controls require an explicit Orrery decision before treating the existing cache as current market evidence.

If the existing decision layer is retained, provider access includes Typesafe/Jev alongside OpenAI and Gemini. Cloudflare Pages and D1 are the existing deployment/storage context, not automatically the chosen Orrery architecture.

The original Sounding task excluded Search Console, keyword inventories, time-series tracking, publishing, and a separate product. Those were historical delivery boundaries. The user's later request for a broader Orrery platform and a dedicated repository governs current discovery.

Orrery remains a new repository with an existing precursor available for reuse. No Sounding code has been imported, and no rename, replacement, deployment, or service change has been made.
