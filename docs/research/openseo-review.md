# OpenSEO Architectural & Systems Review

**Subject**: `every-app/open-seo` (Open source alternative to Semrush and Ahrefs)  
**Repository**: https://github.com/every-app/open-seo  
**Date**: 2026-10-24  
**Context**: Evaluation for Orrery SEO/AEO product capabilities, system architecture, audit taxonomies, and agent workflows.

---

## 1. Executive Summary & Comparative Matrix

OpenSEO is a full-stack TypeScript platform (TanStack Start, Hono, Cloudflare Workers/Docker, Drizzle ORM) positioned as an open-source, pay-as-you-go alternative to Semrush and Ahrefs. Its central architectural innovations are:
1. **Agent-First Tooling**: An extensive Model Context Protocol (MCP) server (60+ tools) and 25+ packaged agent skills (`.agents/skills/*`, `.claude/skills/*`) targeting Claude Code, ChatGPT, Codex, and Hermes.
2. **Third-Party Data Proxy**: Integration with DataForSEO APIs for SERP, keyword volume/CPC, backlinks, Google Ads, and LLM responses (ChatGPT, Perplexity, Gemini, Claude).
3. **Dual Dialect Persistence**: Drizzle ORM abstraction supporting both Cloudflare D1 (SQLite) and PostgreSQL (for Docker/self-hosting).
4. **Structured Audit Taxonomy**: A 30-rule technical audit registry (`AUDIT_ISSUE_TYPES`) with severity levels (`critical`, `warning`, `info`), plain-English explanations, and explicit remediation steps.
5. **AI Visibility Engine**: Tracking brand mentions, citations, source classification (Review/List, Community/Forum, Competitor, Owned, Reference), and fan-out queries.

### Orrery vs. OpenSEO Matrix

| Capability / Dimension | Orrery (Current) | OpenSEO (`every-app/open-seo`) | Synthesis & Adoption for Orrery |
| :--- | :--- | :--- | :--- |
| **Language & Runtime** | Python 3.11+ (std library, zero pip deps) + vanilla HTML/CSS/JS frontend; Cloudflare Container / DO / R2 SQLite checkpoints | TypeScript / Node 22+ / Bun; TanStack Start, React 19, Hono, Cloudflare Workers / DO / D1 / Hyperdrive or Docker | Orrery retains lightweight Python/SQLite architecture (no Node build step needed for core runtime); benefits from Cloudflare serverless/container parity. |
| **Data Acquisition** | Built-in autonomous public HTML web crawler (`sitescan.py`) with complete frontier traversal, robots.txt, sitemaps, link graph | DataForSEO APIs (paid external proxy); client-side Browser Run / Cloudflare Rendering for JS crawl | Orrery's crawler is free, private, and deep, but lacked OpenSEO's comprehensive 30-issue audit classification. |
| **Audit Issue Taxonomy** | 10 baseline findings (HTTP errors, missing title/meta/h1, duplicate titles, canonicals, schema errors) | 30 categorized issue types with severity ordering, impact summaries, and fix playbooks | **Adopted**: Expand Orrery's `sitescan.py` to 16+ native audit checks (broken internal links, multiple H1s, alt text, title/meta length bounds, duplicate content, heading skips, JS rendering detection, WAF blocks). |
| **AI / AEO Analysis** | Hyperquery, Forge counterfactual testing, OpenAI Responses API + web search, NVIDIA local analysis, rule-based sandbox | DataForSEO LLM Responses (ChatGPT, Perplexity, Gemini), `explore_prompt` with fan-out search query extraction, scheduled AI visibility runs | **Adopted**: Structured citation classification (5 source types) and gap analysis to identify competitor-dominated third-party sources. |
| **External Integrations** | CSV imports for GSC and PostHog (`growth.py`); Grok/worker brief handoff (`worker_integration.py`) | Direct Google OAuth (GSC API, GA4 API), IndexNow API, DataForSEO, Stripe / Autumn billing | Orrery maintains privacy-preserving CSV and manual worker brief handoff; defers automated third-party OAuth to avoid token storage in repo. |
| **Agent / MCP Layer** | Internal multi-agent swarm orchestration (`swarm.py`), worker handoff briefs (`worker_integration.py`) | Public MCP server with 60+ tools and 25+ packaged agent skills for external AI agents (Claude, Codex, ChatGPT) | High-value pattern: Orrery's internal worker handoff can expose an MCP server and packaged skills in future iterations. |
| **Knowledge Grounding** | Curated, reviewed Backlinko research catalog (`knowledge.py`) with criteria and caveats | Generic SEO best practices embedded in skill prompts and issue descriptors | Orrery's Backlinko grounding provides higher research rigor than ungrounded prompt rules. |

---

## 2. Core Subsystems Analysis

### 2.1 The MCP Server & Agent Ecosystem
OpenSEO treats external AI agents as first-class users:
- **Server Implementation**: Built with `@modelcontextprotocol/server` mounted over Hono SSE / HTTP transports.
- **Tool Categories**:
  - `ai_visibility_*` (15 tools): Setup, prompt generation, cost estimation, schedule management, results, citations, trend tracking.
  - `dataforseo_*` & `research_*` (12 tools): Keyword metrics, ranked keywords, SERP competitors, local business profiles, backlinks.
  - `site_audit_*` (6 tools): `run_site_audit`, `get_audit_status`, `get_audit_issues`, `get_audit_pages`, `list_site_audits`.
  - `google_*` & `search_console_*` (14 tools): GSC impressions/clicks/CTR, GA4 traffic acquisition, organic landing pages, measurement health.
  - `local_seo_*` (8 tools): Google Business Profile reviews, updates, rank grid.
  - `project_*` & `reports_*` (8 tools): Project context management, shareable markdown/HTML report generation.
- **Packaged Skills**: Shipped under `.agents/skills/*` with unified metadata, goal definitions, MCP tool sequences, and strict output constraints (e.g. `ai-visibility-audit`, `seo-audit`, `keyword-research`, `competitive-landscape`).

### 2.2 AI Visibility & LLM Response Parsing
OpenSEO's `AiVisibilityService` and `dataforseoEvidence.ts`:
- **Answer Parsing**: Normalizes responses from ChatGPT, Google AI Overviews, Perplexity, Copilot, and Claude.
- **Citation Categorization**: Categorizes cited URLs into 5 distinct buckets:
  1. `list_or_review`: Aggregator lists, directories, "best of" articles.
  2. `forum_or_community`: Reddit, Quora, discussion forums.
  3. `competitor_page`: Direct competitor product/pricing pages.
  4. `owned_page`: The brand's verified domain.
  5. `reference_or_editorial`: Wikipedia, news publications, reference documentation.
- **Fan-Out Query Capture**: Uses `explore_prompt` to extract the underlying search queries the LLM executed prior to synthesizing an answer. This identifies the real search queries brands must rank for to earn AI citations.

### 2.3 Site Audit Engine & Issue Taxonomy
OpenSEO registers 30 distinct issue types in `AUDIT_ISSUE_TYPES` across three severity tiers:
- **Critical (Order 0)**: `server-error` (5xx), `broken-internal-link`, `blocked-page` (403/WAF), `missing-title`.
- **Warning (Order 1)**: `broken-page` (4xx), `javascript-rendering-suspected`, `rate-limited-page` (429), `crawl-rate-limited`, `duplicate-title`, `duplicate-meta-description`, `duplicate-content`, `missing-meta-description`, `missing-h1`, `multiple-h1`, `redirect-chain`, `redirect-loop`, `canonical-conflict`, `thin-content`, `images-missing-alt`, `orphan-page`, `no-outgoing-links`.
- **Info (Order 2)**: `title-too-long`, `title-too-short`, `meta-description-too-long`, `meta-description-too-short`, `heading-order-skip`, `slow-response`, `noindex-page`, `canonicalized-page`, `deep-page`.
- **Crawler Access Handling**: Supports signed tokens / HTTP signature inputs (`CrawlerCredentialService`) to bypass Cloudflare and Shopify bot challenges without compromising site security.

---

## 3. High-Leverage Implementations for Orrery

Based on this review, two core features have been implemented directly into Orrery:

### 3.1 Expanded Technical Audit Engine in `sitescan.py`
Orrery's autonomous public HTML crawler (`sitescan.py`) has been upgraded from 10 basic checks to a comprehensive 16-check technical audit engine:
1. **Broken Internal Link Detection**: Correlates crawled link edges with page status codes to flag internal links pointing to 4xx or 5xx targets (`critical`/`high`).
2. **Multiple H1 Tags**: Detects pages with more than one `<h1>` element, preventing topical dilution (`low`/`content`).
3. **Images Missing Alt Text**: Tracks `<img>` elements without an `alt` attribute, reporting page-level image counts and missing counts (`low`/`content`).
4. **Title & Meta Description Length Boundaries**:
   - `title-too-long` (>60 chars) and `title-too-short` (<10 chars).
   - `meta-description-too-long` (>160 chars) and `meta-description-too-short` (<70 chars).
5. **Duplicate Meta Descriptions**: Groups pages by normalized description text to catch boilerplate metadata across routes.
6. **Duplicate Content**: Compares `content_hash` across crawled pages with >= 20 words to identify identical content served across distinct URLs.
7. **Heading Order Skips**: Analyzes heading tag hierarchy (`h1` through `h6`) to detect skips (e.g., H1 directly followed by H3 or H4 without H2).
8. **Suspected JavaScript Rendering**: Flags pages with client-side application containers (`#root`, `#app`, `#main-app`) having < 30 words of visible static text.
9. **WAF / Bot Block Detection**: Identifies 403 status codes and Cloudflare challenge markers ("cf-browser-verification", "turnstile", "checking your browser").
10. **Dead-End Pages**: Identifies crawled pages with >= 20 words of body text but zero outgoing internal links.

All new findings adhere to Orrery's standard finding schema (`status: "verified_observation"`, `impact_status: "unmeasured"`, grounded `evidence` records), automatically integrating into `recommendations.py`, report generation, and exports.

### 3.2 AI Citation Source Classifier & Gap Analyzer (`citation_classifier.py`)
Orrery now incorporates OpenSEO's citation taxonomy to classify external and research citations into:
- `owned_page`, `competitor_page`, `list_or_review`, `forum_or_community`, `reference_or_editorial`, or `general_web`.
- Identifies **Citation Gaps**: highlights third-party listicles, directories, and community discussions where competitors appear but the target brand is absent, providing direct input for Orrery's Forge and worker briefs.

---

## 4. Architectural Roadmap

For future releases of Orrery:
1. **MCP Server Integration**: Expose an Orrery MCP server allowing external coding agents (Claude Code, Codex, OpenClaw) to run site scans, review findings, execute Forge tests, and read Backlinko principles.
2. **DataForSEO Adapter (Optional BYOK)**: Implement an optional, bring-your-own-key DataForSEO provider adapter for operators requiring third-party SERP and keyword search volume data without recurring platform subscriptions.
3. **Crawler Access Headers**: Add support for operator-configured custom user-agent headers and crawler signatures to pass WAF verification on protected client domains.
