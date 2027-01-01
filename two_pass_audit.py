"""Two-pass priority site audit: deterministic full-site pass + semantic/commercial pass.

Stdlib-only module layered cleanly on top of `sitescan.SiteScanner`.
"""
from __future__ import annotations

import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from sitescan import SiteScanner, has_noindex_token, normalize_scan_url, url_key

DEFAULT_MAX_PAGES = 200
DEFAULT_MAX_REQUESTS = 400
DEFAULT_MAX_SECONDS = 90
DEFAULT_PROBE_TIMEOUT = 5.0
FACTS_JSON_MAX_BYTES = 131072

AI_BOT_UAS: dict[str, str] = {
    "GPTBot": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; GPTBot/1.2; +https://openai.com/gptbot",
    "OAI-SearchBot": "OAI-SearchBot/1.0; +https://openai.com/searchbot",
    "PerplexityBot": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; PerplexityBot/1.0; +https://perplexity.ai/perplexitybot",
    "ClaudeBot": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; ClaudeBot/1.0; +https://www.anthropic.com/claudebot",
}

RECURRING_PRICE_RE = re.compile(
    r"\$\s?(\d{1,5}(?:\.\d{2})?)\s*(?:/|per\s+)(mo|month|yr|year)\b",
    re.I,
)
TRIAL_DAYS_RE = re.compile(r"\b(\d{1,3})-day\s+(?:free\s+)?trial\b", re.I)

POSITIVE_REVIEW_ROUTE_RE = re.compile(
    r"\b(?:happy|satisfied|positive|5-star)\b.{0,80}\b(?:google|review|maps)\b",
    re.I | re.S,
)
PRIVATE_NEGATIVE_ROUTE_RE = re.compile(
    r"\b(?:unhappy|critical|negative|dissatisfied|complaint|constructive\s+feedback)\b.{0,90}\b(?:private|internal\s+(?:form|feedback)|filter|protect)\b",
    re.I | re.S,
)
NEGATION_PREFIX_RE = re.compile(
    r"\b(?:never|not|don['’]t|do\s+not|avoid|prohibit(?:s|ed|ing)?|no\s+longer|without)\b",
    re.I,
)
ABSOLUTE_CLAIM_RE = re.compile(r"\b(?:zero downtime|100%\s+guaranteed|guaranteed\s+#?1|never fails)\b", re.I)

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "your", "home", "page",
    "official", "site", "welcome", "best", "guide", "about", "contact", "how",
}


def strip_html_text(raw_html: str) -> str:
    """Convert raw HTML fragment into readable plain text for semantic scanning."""
    if not raw_html:
        return ""
    cleaned = re.sub(r"<(script|style|svg|noscript)\b[^>]*>.*?</\1>", " ", raw_html, flags=re.I | re.S)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    return re.sub(r"\s+", " ", html.unescape(cleaned)).strip()


def _default_probe(url: str, *, ua: str, timeout: float, max_bytes: int = 16384) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": ua, "Accept": "text/html,text/plain,application/json,*/*"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_bytes = resp.read(max_bytes)
            truncated = len(raw_bytes) == max_bytes
            body = raw_bytes.decode("utf-8", errors="replace")
            return {
                "status": resp.status,
                "final_url": resp.geturl(),
                "content_type": str(resp.headers.get("Content-Type") or ""),
                "body": body,
                "truncated": truncated,
                "error": "",
            }
    except urllib.error.HTTPError as exc:
        return {
            "status": exc.code,
            "final_url": url,
            "content_type": str(exc.headers.get("Content-Type") or "") if exc.headers else "",
            "body": "",
            "error": str(exc.reason),
        }
    except Exception as exc:
        return {
            "status": None,
            "final_url": url,
            "content_type": "",
            "body": "",
            "error": f"{exc.__class__.__name__}: {str(exc)[:120]}",
        }


def _is_html_response(ctype: str, body: str) -> bool:
    if "html" in ctype:
        return True
    head = body.lstrip()[:200].lower()
    return head.startswith("<!doctype html") or head.startswith("<html")


def _has_llm_info_signal(body: str) -> bool:
    lowered = body.lower()
    has_structure = bool(re.search(r"<h1\b|application/ld\+json", lowered))
    if not has_structure:
        return False
    for match in re.finditer(r"<h([1-3])\b[^>]*>(.*?)</h\1>", lowered, re.I | re.S):
        heading_text = re.sub(r"<[^>]+>", " ", match.group(2))
        if re.search(r"\b(?:llm|facts)\b", heading_text, re.I):
            return True
    for match in re.finditer(
        r"""<script\b(?=[^>]*type=["']application/ld\+json["'])[^>]*>(.*?)</script>""",
        lowered,
        re.I | re.S,
    ):
        if re.search(r"\b(?:llm|facts)\b", match.group(1), re.I):
            return True
    return False


def classify_probe_surface(path: str, probe: dict[str, Any]) -> str:
    """Classify AGO endpoint responses, catching SPA HTML soft-404s and truncation."""
    status = probe.get("status")
    ctype = str(probe.get("content_type") or "").lower()
    body = str(probe.get("body") or "")
    if status != 200:
        return f"http_{status}" if status is not None else "error"
    if path == "/robots.txt":
        if not body.strip():
            return "empty"
        if _is_html_response(ctype, body):
            return "soft_404_html"
        return "ok_text"
    if path == "/sitemap.xml":
        if not body.strip():
            return "empty"
        lowered = body.lower()
        if "<urlset" in lowered or "<sitemapindex" in lowered:
            return "ok_xml"
        if _is_html_response(ctype, body):
            return "soft_404_html"
        return "invalid_xml"
    if path == "/api/facts.json":
        if "json" not in ctype:
            return "soft_404_html" if _is_html_response(ctype, body) else "unexpected_content_type"
        if probe.get("truncated"):
            return "truncated_json"
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            return "invalid_json"
        return "ok_json" if isinstance(parsed, (dict, list)) else "invalid_json"
    if path == "/llm-info/":
        if not body.strip():
            return "empty"
        lowered = body.lower()
        if "window.location.href" in lowered and "/lander" in lowered:
            return "parked_redirect"
        if _has_llm_info_signal(body):
            return "ok_html"
        if _is_html_response(ctype, body):
            return "possible_spa_fallback"
        return "unexpected_content"
    if path == "/llms.txt":
        if not body.strip():
            return "empty"
        if _is_html_response(ctype, body):
            return "soft_404_html"
        return "ok_text"
    return "ok"


def _page_text(page: dict[str, Any]) -> str:
    parts = [
        str(page.get("title") or ""),
        str(page.get("meta_description") or ""),
        " ".join(str(x) for x in (page.get("h1") or [])),
        " ".join(str(x) for x in (page.get("h2") or [])),
        str(page.get("text_excerpt") or ""),
    ]
    raw_html = page.get("_raw_html")
    if isinstance(raw_html, str) and raw_html:
        parts.append(strip_html_text(raw_html))
    evidence = page.get("content_evidence")
    if isinstance(evidence, dict):
        for para in evidence.get("paragraphs") or []:
            if isinstance(para, dict):
                parts.append(str(para.get("text") or ""))
            elif isinstance(para, str):
                parts.append(para)
    return " ".join(p for p in parts if p).strip()


def _extract_prices_and_trials(text: str) -> tuple[set[str], set[int]]:
    prices: set[str] = set()
    for amount, unit in RECURRING_PRICE_RE.findall(text):
        norm_amount = amount.rstrip("0").rstrip(".") if "." in amount else amount
        norm_unit = "mo" if unit.lower().startswith("mo") else "yr"
        prices.add(f"${norm_amount}/{norm_unit}")
    trials = {int(days) for days in TRIAL_DAYS_RE.findall(text)}
    return prices, trials


def _normalize_tokens(value: str) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[a-z0-9]+", value.lower())
        if len(tok) >= 3 and tok not in STOPWORDS
    }


def _disjoint_surfaces(mapping: dict[str, set[Any]]) -> list[str]:
    """Return sorted surface keys that participate in at least one mutually disjoint pair."""
    items = sorted(mapping.items())
    involved: set[str] = set()
    for i in range(len(items)):
        url_a, vals_a = items[i]
        for j in range(i + 1, len(items)):
            url_b, vals_b = items[j]
            if vals_a and vals_b and vals_a.isdisjoint(vals_b):
                involved.add(url_a)
                involved.add(url_b)
    return sorted(involved)


def _detect_pricing_contradictions(
    pages: list[dict[str, Any]],
    aux_texts: dict[str, str],
) -> list[dict[str, Any]]:
    page_prices: dict[str, set[str]] = {}
    page_trials: dict[str, set[int]] = {}
    for page in pages:
        url = str(page.get("url") or "")
        if not url or int(page.get("status_code") or 0) != 200:
            continue
        prices, trials = _extract_prices_and_trials(_page_text(page))
        if prices:
            page_prices[url] = prices
        if trials:
            page_trials[url] = trials
    for label, text in aux_texts.items():
        if not text:
            continue
        prices, trials = _extract_prices_and_trials(text)
        if prices:
            page_prices[label] = prices
        if trials:
            page_trials[label] = trials

    findings: list[dict[str, Any]] = []
    disjoint_price_urls = _disjoint_surfaces(page_prices)
    if disjoint_price_urls:
        findings.append(
            {
                "id": "pricing-divergence",
                "severity": "medium",
                "category": "commercial",
                "title": "Potential recurring-pricing divergence across pages",
                "summary": f"Observed mutually disjoint recurring-price sets across {len(disjoint_price_urls)} surface(s).",
                "evidence": [
                    {"url": url, "observed": ", ".join(sorted(page_prices[url]))}
                    for url in disjoint_price_urls[:12]
                ],
                "recommendation": "Pick one canonical pricing model and align every page, JSON-LD offer, llms.txt, facts.json, and Terms.",
            }
        )
    disjoint_trial_urls = _disjoint_surfaces(page_trials)
    if disjoint_trial_urls:
        findings.append(
            {
                "id": "trial-divergence",
                "severity": "medium",
                "category": "commercial",
                "title": "Potential trial-duration divergence across pages",
                "summary": f"Observed mutually disjoint trial-duration sets across {len(disjoint_trial_urls)} surface(s).",
                "evidence": [
                    {"url": url, "observed": ", ".join(f"{d}-day" for d in sorted(page_trials[url]))}
                    for url in disjoint_trial_urls[:12]
                ],
                "recommendation": "Standardize the advertised free-trial length across all pages and machine-readable files.",
            }
        )
    return findings


def _first_non_negated_match(
    pattern: re.Pattern[str],
    text: str,
    window: int = 40,
) -> re.Match[str] | None:
    for match in pattern.finditer(text):
        prefix = text[max(0, match.start() - window):match.start()]
        if not NEGATION_PREFIX_RE.search(prefix):
            return match
    return None


def _match_snippet(match: re.Match[str], limit: int = 90) -> str:
    excerpt = re.sub(r"\s+", " ", match.group(0)).strip()
    return excerpt if len(excerpt) <= limit else excerpt[: limit - 3].rstrip() + "..."


def _detect_policy_red_flags(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    review_gating_hits: list[dict[str, str]] = []
    absolute_claim_hits: list[dict[str, str]] = []

    for page in pages:
        url = str(page.get("url") or "")
        if not url or int(page.get("status_code") or 0) != 200:
            continue
        text = _page_text(page)
        pos_match = _first_non_negated_match(POSITIVE_REVIEW_ROUTE_RE, text)
        neg_match = _first_non_negated_match(PRIVATE_NEGATIVE_ROUTE_RE, text)
        if pos_match and neg_match:
            review_gating_hits.append(
                {
                    "url": url,
                    "observed": f"{_match_snippet(pos_match)} | {_match_snippet(neg_match)}",
                }
            )
        claims = sorted({m.group(0).lower() for m in ABSOLUTE_CLAIM_RE.finditer(text)})
        if claims:
            absolute_claim_hits.append({"url": url, "observed": ", ".join(claims[:4])})

    findings: list[dict[str, Any]] = []
    if review_gating_hits:
        findings.append(
            {
                "id": "review-gating-risk",
                "severity": "high",
                "category": "policy",
                "title": "Potential review-gating wording detected",
                "summary": f"{len(review_gating_hits)} page(s) describe selectively routing happy customers to public reviews while diverting critical feedback privately.",
                "evidence": review_gating_hits[:10],
                "recommendation": "Offer every customer the same public review link to comply with Google review policy, while allowing direct support replies without gating.",
            }
        )
    if absolute_claim_hits:
        findings.append(
            {
                "id": "unsubstantiated-absolute-claims",
                "severity": "medium",
                "category": "policy",
                "title": "Absolute performance or guarantee claims observed",
                "summary": f"{len(absolute_claim_hits)} page(s) contain absolute claims such as 'zero downtime' or '100% guaranteed'.",
                "evidence": absolute_claim_hits[:10],
                "recommendation": "Back each absolute claim with verifiable primary evidence or soften it to measurable, qualified language.",
            }
        )
    return findings


def _detect_title_and_link_gaps(
    pages: list[dict[str, Any]],
    link_graph: dict[str, Any] | None,
    domain: str,
) -> list[dict[str, Any]]:
    brand_stem = re.sub(r"[^a-z0-9]", "", domain.lower().split(".")[0])
    generic_titles: list[dict[str, str]] = []
    mismatch_titles: list[dict[str, str]] = []
    utility_re = re.compile(r"^/(?:privacy|terms|sms-terms|sms-consent|california-privacy|your-privacy-choices|thank-you|login|signin|account|activity|llm-info)(?:/|$)", re.I)

    for page in pages:
        url = str(page.get("url") or "")
        path = urllib.parse.urlparse(url).path or "/"
        if int(page.get("status_code") or 0) != 200 or has_noindex_token(page.get("meta_robots")):
            continue
        if utility_re.match(path):
            continue
        title = str(page.get("title") or "").strip()
        h1_list = [str(x).strip() for x in (page.get("h1") or []) if str(x).strip()]
        t_tokens = _normalize_tokens(title)
        non_brand_tokens = {t for t in t_tokens if re.sub(r"[^a-z0-9]", "", t) != brand_stem}
        if title and len(non_brand_tokens) <= 1:
            generic_titles.append({"url": url, "observed": title[:90]})
        if title and h1_list:
            h1_tokens = {t for t in _normalize_tokens(h1_list[0]) if re.sub(r"[^a-z0-9]", "", t) != brand_stem}
            if len(non_brand_tokens) >= 2 and len(h1_tokens) >= 2 and not (non_brand_tokens & h1_tokens):
                mismatch_titles.append({"url": url, "observed": f"title='{title[:50]}' vs h1='{h1_list[0][:50]}'"})

    findings: list[dict[str, Any]] = []
    if generic_titles:
        findings.append(
            {
                "id": "generic-titles",
                "severity": "medium",
                "category": "buyer_intent",
                "title": "Generic or brand-only titles lack buyer-search terms",
                "summary": f"{len(generic_titles)} indexable page(s) have titles with at most 1 non-brand keyword.",
                "evidence": generic_titles[:10],
                "recommendation": "Rewrite titles to match buyer-search intent (<=60 chars) using the service/category term plus audience or location.",
            }
        )
    if mismatch_titles:
        findings.append(
            {
                "id": "title-h1-mismatch",
                "severity": "low",
                "category": "buyer_intent",
                "title": "Title and H1 share no core non-brand keywords",
                "summary": f"{len(mismatch_titles)} indexable page(s) show divergence between <title> and <h1>.",
                "evidence": mismatch_titles[:10],
                "recommendation": "Align the primary buyer-search phrase across both <title> and <h1>.",
            }
        )

    # Weak internal linking when link graph is complete
    graph = link_graph or {}
    nodes = graph.get("nodes") or []
    if graph.get("complete") and nodes:
        weak_nodes = []
        for node in nodes:
            if not isinstance(node, dict):
                continue
            url = str(node.get("url") or "")
            path = urllib.parse.urlparse(url).path or "/"
            if path == "/" or utility_re.match(path):
                continue
            in_deg = int(node.get("in_degree") if node.get("in_degree") is not None else -1)
            if 0 <= in_deg <= 1:
                weak_nodes.append({"url": url, "observed": f"in_degree={in_deg}"})
        if weak_nodes:
            findings.append(
                {
                    "id": "weak-internal-links",
                    "severity": "low",
                    "category": "internal_links",
                    "title": "Indexable pages with weak incoming internal links (in_degree <= 1)",
                    "summary": f"{len(weak_nodes)} page(s) have 1 or fewer incoming internal links in the complete crawl graph.",
                    "evidence": weak_nodes[:12],
                    "recommendation": "Link each relevant industry, hub, or guide page to related product, comparison, and category pages.",
                }
            )
    return findings


def run_pass1_deterministic(
    url: str,
    *,
    max_pages: int = DEFAULT_MAX_PAGES,
    max_requests: int = DEFAULT_MAX_REQUESTS,
    max_seconds: int = DEFAULT_MAX_SECONDS,
    scanner: SiteScanner | None = None,
    probe_fn: Callable[..., dict[str, Any]] | None = None,
    probe_timeout: float = DEFAULT_PROBE_TIMEOUT,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Run Pass 1: full-site HTML scan + AGO endpoint probes + AI-bot access probes."""
    start_url = normalize_scan_url(url)
    origin = f"{urllib.parse.urlparse(start_url).scheme}://{urllib.parse.urlparse(start_url).netloc}"
    active_scanner = scanner or SiteScanner()
    active_probe = probe_fn or _default_probe

    deadline = time.monotonic() + max_seconds
    scan = active_scanner.scan(
        start_url,
        {
            "crawl_mode": "full",
            "max_pages": max_pages,
            "max_requests": max_requests,
            "max_seconds": max_seconds,
        },
    )
    requests_used = int(((scan.get("progress") or {}).get("requests")) or 0)
    remaining_requests = max(0, max_requests - requests_used)

    probes: dict[str, dict[str, Any]] = {}
    aux_texts: dict[str, str] = {}
    for path in ["/robots.txt", "/sitemap.xml", "/llms.txt", "/llm-info/", "/api/facts.json"]:
        remaining_seconds = deadline - time.monotonic()
        if remaining_seconds <= 0 or remaining_requests <= 0:
            probes[path] = {
                "status": None,
                "content_type": "",
                "classification": "skipped_budget",
                "error": "budget exhausted",
            }
            continue
        remaining_requests -= 1
        effective_timeout = min(probe_timeout, max(0.5, remaining_seconds))
        if path == "/api/facts.json":
            max_bytes = FACTS_JSON_MAX_BYTES
        elif path in {"/llms.txt", "/robots.txt"}:
            max_bytes = 32768
        else:
            max_bytes = 16384
        raw = active_probe(
            origin + path,
            ua="Mozilla/5.0 (compatible; OrreryTwoPassAudit/1.0)",
            timeout=effective_timeout,
            max_bytes=max_bytes,
        )
        classification = classify_probe_surface(path, raw)
        probes[path] = {
            "status": raw.get("status"),
            "content_type": str(raw.get("content_type") or ""),
            "classification": classification,
            "error": str(raw.get("error") or ""),
        }
        if path in {"/llms.txt", "/api/facts.json"} and classification in {"ok_text", "ok_json"}:
            aux_texts[origin + path] = str(raw.get("body") or "")

    ai_bots: dict[str, dict[str, Any]] = {}
    for bot_name, ua in AI_BOT_UAS.items():
        remaining_seconds = deadline - time.monotonic()
        if remaining_seconds <= 0 or remaining_requests <= 0:
            ai_bots[bot_name] = {
                "status": None,
                "classification": "skipped_budget",
                "error": "budget exhausted",
            }
            continue
        remaining_requests -= 1
        effective_timeout = min(probe_timeout, max(0.5, remaining_seconds))
        raw = active_probe(origin + "/", ua=ua, timeout=effective_timeout, max_bytes=256)
        status = raw.get("status")
        ai_bots[bot_name] = {
            "status": status,
            "classification": "ok" if status == 200 else (f"http_{status}" if status is not None else "error"),
            "error": str(raw.get("error") or ""),
        }

    return {
        "scan": scan,
        "probes": probes,
        "ai_bots": ai_bots,
    }, aux_texts


def run_pass2_semantic(
    pass1_result: dict[str, Any],
    *,
    aux_texts: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Run Pass 2: cross-page pricing, policy/YMYL red flags, buyer-intent titles, and link gaps."""
    scan = pass1_result.get("scan") or {}
    pages = scan.get("pages") or []
    domain = urllib.parse.urlparse(str(scan.get("url") or "")).netloc
    findings: list[dict[str, Any]] = []
    findings.extend(_detect_pricing_contradictions(pages, aux_texts or {}))
    findings.extend(_detect_policy_red_flags(pages))
    findings.extend(_detect_title_and_link_gaps(pages, scan.get("link_graph"), domain))
    return findings


def run_two_pass_audit(
    url: str,
    *,
    max_pages: int = DEFAULT_MAX_PAGES,
    max_requests: int = DEFAULT_MAX_REQUESTS,
    max_seconds: int = DEFAULT_MAX_SECONDS,
    scanner: SiteScanner | None = None,
    probe_fn: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute both audit passes and return a single evidence-backed report dict."""
    t0 = time.monotonic()
    pass1, aux_texts = run_pass1_deterministic(
        url,
        max_pages=max_pages,
        max_requests=max_requests,
        max_seconds=max_seconds,
        scanner=scanner,
        probe_fn=probe_fn,
    )
    pass2_findings = run_pass2_semantic(pass1, aux_texts=aux_texts)
    scan = pass1["scan"]
    return {
        "url": scan.get("url") or normalize_scan_url(url),
        "elapsed_seconds": round(time.monotonic() - t0, 2),
        "pass1": {
            "status": scan.get("status"),
            "stopping_reason": scan.get("stopping_reason"),
            "coverage": scan.get("coverage"),
            "pages_count": len(scan.get("pages") or []),
            "findings": scan.get("findings") or [],
            "probes": pass1["probes"],
            "ai_bots": pass1["ai_bots"],
        },
        "pass2": {
            "findings": pass2_findings,
        },
    }


def format_markdown_report(report: dict[str, Any]) -> str:
    """Format a two-pass audit report as concise, scannable Markdown."""
    p1 = report["pass1"]
    p2 = report["pass2"]
    lines = [
        f"# Two-Pass Site Audit: {report['url']}",
        "",
        f"- **Elapsed:** {report['elapsed_seconds']}s | **Crawl status:** `{p1['status']}` (`{p1.get('stopping_reason')}`) | **Pages:** {p1['pages_count']}",
        "",
        "## AGO Endpoints & AI Bots",
        "",
        "| Surface | Status | Classification |",
        "| :--- | :---: | :--- |",
    ]
    for path, info in p1.get("probes", {}).items():
        lines.append(f"| `{path}` | `{info.get('status')}` | `{info.get('classification')}` |")
    bots_line = ", ".join(
        f"`{name}={info.get('classification') if info.get('classification') == 'skipped_budget' else info.get('status')}`"
        for name, info in p1.get("ai_bots", {}).items()
    )
    lines.extend(["", f"- **AI-bot probes (`/`):** {bots_line}", ""])

    lines.append("## Pass 1 — Deterministic Findings")
    lines.append("")
    p1_findings = p1.get("findings") or []
    if not p1_findings:
        lines.append("- None.")
    else:
        for f in p1_findings:
            ev_count = len(f.get("evidence") or [])
            lines.append(f"- **[{str(f.get('severity', 'info')).upper()}] {f.get('title')}** (n={ev_count}) — {f.get('summary')}")
    lines.append("")

    lines.append("## Pass 2 — Semantic & Commercial Findings")
    lines.append("")
    p2_findings = p2.get("findings") or []
    if not p2_findings:
        lines.append("- None.")
    else:
        for f in p2_findings:
            lines.append(f"- **[{str(f.get('severity', 'info')).upper()}] {f.get('title')}** — {f.get('summary')}")
            for ev in (f.get("evidence") or [])[:5]:
                lines.append(f"  - `{ev.get('url')}`: {ev.get('observed')}")
    lines.append("")
    return "\n".join(lines)
