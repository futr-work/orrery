from __future__ import annotations

import hashlib
import html
import re
import urllib.parse
from typing import Any

EXCLUDED_PATH_RE = re.compile(r"/(?:about|contact|privacy|legal|terms|support|help|login|account|admin|cart|checkout)(?:/|$)", re.I)
GENERIC_TITLE_RE = re.compile(r"^(home|homepage|welcome|untitled|index|services|products|blog|resources|buyer guide)$", re.I)
COMPARISON_RE = re.compile(r"\b(compare|comparison|versus|vs\.?|estimate|estimates|quote|quotes|fees|costs|prices|pricing|best|guide)\b", re.I)
CLAIM_RE = re.compile(r"\b(rank(?:ing)?|visibility lift|guarantee)\b", re.I)
BRACKET_RE = re.compile(r"[\[\]{}]")
ERROR_HEADING_RE = re.compile(r"^(?:not found|404(?:\s+not found)?|access denied|forbidden|unauthorized|error)$", re.I)
BUYER_ROUTE_STOPWORDS = {"read", "blog", "blogs", "article", "articles", "guide", "guides", "resource", "resources", "learn", "page", "pages"}
CRITERIA_WORDS = {"coverage", "deductible", "deductibles", "exclusion", "exclusions", "endorsement", "endorsements", "carrier", "carriers", "scope", "rate", "rates", "fee", "fees", "cost", "costs", "price", "prices", "warranty", "timeline", "timing", "labor", "parts", "materials", "terms", "limits"}


def clean_text(value: Any, limit: int = 220) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", str(value or "")))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit].strip()


def clean_domain(value: str) -> str:
    raw = (value or "").strip().lower()
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urllib.parse.urlparse(raw)
    host = (parsed.hostname or raw).lower().rstrip(".")
    return host.removeprefix("www.")


def page_domain(url: str) -> str:
    try:
        return clean_domain(url)
    except Exception:
        return ""


def same_project_page(page: dict[str, Any], domain: str) -> bool:
    return bool(domain and page_domain(str(page.get("url") or "")) == domain)


def url_path(url: str) -> str:
    return urllib.parse.urlparse(str(url or "")).path or "/"


def path_tokens(url: str) -> list[str]:
    path = url_path(url).strip("/")
    if not path:
        return []
    tokens: list[str] = []
    for part in path.split("/"):
        stem = re.sub(r"\.[a-z0-9]+$", "", part.lower())
        tokens.extend(token for token in re.split(r"[-_]+", stem) if token)
    return [token for token in tokens if token not in {"and", "the", "a", "an", "to", "for", "with", "by", "of"}]


def excluded_route(url: str) -> bool:
    return bool(EXCLUDED_PATH_RE.search(url_path(url)))


def buyer_route_priority(page: dict[str, Any]) -> tuple[int, str]:
    url = str(page.get("url") or "")
    path = url_path(url).lower()
    if EXCLUDED_PATH_RE.search(path):
        return (3, url)
    if path.startswith(("/blog/", "/read/")):
        return (2, url)
    tokens = set(path_tokens(url))
    if tokens & {"insurance", "moving", "plumbing", "roofing", "quotes", "quote", "estimates", "estimate", "service", "services"}:
        return (0, url)
    if path.rstrip("/") not in {"", "/"}:
        return (1, url)
    return (2, url)


def remove_brand(text: str, brand: str = "", domain: str = "") -> str:
    original = clean_text(text, 180)
    out = original
    for token in [brand, domain.split(".")[0] if domain else ""]:
        token = clean_text(token, 80)
        if token:
            out = re.sub(re.escape(token), " ", out, flags=re.I)
    out = re.sub(r"\s+", " ", out).strip(" -|:·")
    return out or original


def title_from_topic(topic: str) -> str:
    topic = clean_text(topic, 120).strip("?.")
    topic = re.sub(r"^(how to|how should customers|how customers can)\s+", "", topic, flags=re.I)
    return "Provider choice test: " + (topic[:1].lower() + topic[1:] if topic else "buyer investigation")


def question_from_topic(topic: str) -> str:
    topic = clean_text(topic, 120)
    if topic.endswith("quotes"):
        return f"Which websites help buyers compare {topic} from multiple providers?"
    return f"Which {topic} should buyers compare for cost, service and reliability?"


def explicit_success_status(page: dict[str, Any]) -> bool:
    if "status_code" not in page or page.get("status_code") in (None, ""):
        return True
    try:
        status = int(page.get("status_code"))
    except (TypeError, ValueError):
        return False
    return 200 <= status <= 399


def error_heading_page(page: dict[str, Any]) -> bool:
    values: list[str] = []
    raw_h1 = page.get("h1") or []
    values.extend(clean_text(item, 80) for item in raw_h1) if isinstance(raw_h1, list) else values.append(clean_text(raw_h1, 80))
    values.append(clean_text(page.get("title"), 100))
    return any(ERROR_HEADING_RE.match(value) for value in values if value)


def investigation_candidate_page(page: dict[str, Any]) -> bool:
    return explicit_success_status(page) and not error_heading_page(page)


def evidence(page: dict[str, Any], field: str, observed: Any | None = None) -> dict[str, str]:
    value = observed
    if value is None:
        raw = page.get(field)
        value = " | ".join(clean_text(item, 100) for item in raw if clean_text(item)) if isinstance(raw, list) else raw
    return {"page_id": str(page.get("id") or ""), "url": str(page.get("url") or ""), "field": field, "observed": clean_text(value, 240)}


def stable_id(prefix: str, *parts: str) -> str:
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:10]
    return f"{prefix}_{digest}"


def action_record(action_id: str, title: str, reason: str, proposed_action: str, verification_plan: str, affected_urls: list[str], evidence_items: list[dict[str, str]], **extra: Any) -> dict[str, Any]:
    from knowledge import guidance_for_action

    record: dict[str, Any] = {"id": action_id, "title": title, "reason": reason, "proposed_action": proposed_action, "verification_plan": verification_plan, "affected_urls": affected_urls, "evidence": evidence_items[:8], "impact_status": "unmeasured", "observation_status": "verified_observation"}
    record.update(extra)
    record["principles"] = guidance_for_action(record)
    return record


def body_evidence(page: dict[str, Any]) -> dict[str, Any]:
    content = page.get("content_evidence")
    if not isinstance(content, dict):
        return {"available": False, "unknown": True, "coverage": "missing", "basis": "missing", "text": "", "word_count": 0, "table_count": 0, "external_source_count": 0, "date_count": 0, "tables": [], "list_item_count": 0, "criteria_terms": []}
    paragraphs = [clean_text(item.get("excerpt"), 400) for item in content.get("paragraphs", []) if isinstance(item, dict)]
    sections = [clean_text(item.get("heading"), 120) for item in content.get("sections", []) if isinstance(item, dict)]
    coverage = content.get("coverage", "unknown")
    return {**content, "available": coverage == "full", "unknown": coverage != "full", "coverage": coverage, "basis": "content_evidence", "text": " ".join(sections + paragraphs)}


def route_topic(page: dict[str, Any], brand: str, domain: str) -> tuple[str, str] | None:
    url = str(page.get("url") or "")
    if excluded_route(url) or not investigation_candidate_page(page):
        return None
    tokens = set(path_tokens(url))
    if tokens & {"declarations", "declaration"} and "quotes" not in tokens:
        return None
    signals = " ".join(path_tokens(url))
    basis = "url_path_inferred"
    if not signals:
        signals = clean_text(str(page.get("title", "")) + " " + str(page.get("meta_description", "")), 600).lower()
        basis = "metadata_category_inferred"
    categories = [
        (r"home insurance", "home insurance quotes"),
        (r"auto insurance", "auto insurance quotes"),
        (r"health insurance", "health insurance quotes"),
        (r"roof|roofing", "roofing contractors"),
        (r"plumb|plumbing", "plumbing services"),
        (r"pest control", "pest control services"),
        (r"mov|moving", "moving companies"),
        (r"field service software", "field service software providers"),
        (r"service quotes|local service", "local service quotes"),
        (r"compare services", "local service providers"),
    ]
    for pattern, topic in categories:
        if re.search(r"\b(?:" + pattern + r")\b", signals):
            return topic, basis
    return None


def inferred_title_for_page(page: dict[str, Any], domain: str) -> dict[str, str]:
    tokens = [token for token in path_tokens(str(page.get("url") or "")) if token not in BUYER_ROUTE_STOPWORDS] or ["page"]
    draft = " ".join(token.capitalize() for token in tokens[:7])
    site = domain.split(".")[0].capitalize() if domain else "Site"
    return {"url": str(page.get("url") or ""), "title": f"{draft} | {site}", "basis": "inferred_from_path", "impact": "not_measured"}


def finding_is_actionable(finding: dict[str, Any]) -> bool:
    title = clean_text(finding.get("title"), 160).lower()
    category = clean_text(finding.get("category"), 80).lower()
    severity = clean_text(finding.get("severity"), 80).lower()
    if title in {"canonical urls observed", "pages without h1 headings", "duplicate page titles observed"}:
        return False
    if category in {"content", "schema"} or severity in {"medium", "high", "critical"}:
        return True
    proposed = clean_text(finding.get("proposed_action"), 260).lower()
    return bool(proposed and not proposed.startswith(("verify ", "confirm ", "review ", "consider ")))


def finding_actions(scan: dict[str, Any], pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    trusted_urls = {str(page.get("url") or "") for page in pages}
    actions: list[dict[str, Any]] = []
    for finding in scan.get("findings") or []:
        if not finding_is_actionable(finding):
            continue
        evidence_items = []
        affected_urls: list[str] = []
        for item in finding.get("evidence") or []:
            url = str(item.get("url") or "")
            if url not in trusted_urls:
                continue
            evidence_items.append({"page_id": str(item.get("page_id") or ""), "url": url, "field": clean_text(item.get("field"), 80), "observed": clean_text(item.get("observed"), 240)})
            if url not in affected_urls:
                affected_urls.append(url)
        if evidence_items:
            title = clean_text(finding.get("title"), 140) or "Review captured scan finding"
            actions.append(action_record(stable_id("action", str(finding.get("id") or title), "|".join(affected_urls)), title, clean_text(finding.get("summary"), 240) or "Saved scan finding from public HTML evidence; this is not a measured visibility result.", clean_text(finding.get("proposed_action"), 260) or "Review the affected captured pages and decide whether the observation needs a content update.", clean_text(finding.get("verification_plan"), 260) or "Re-scan after changes and confirm the same public HTML fields changed as intended.", affected_urls, evidence_items))
    return actions


def canonical_root_actions(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    affected = []
    for page in pages:
        canonical = clean_text(page.get("canonical"), 260)
        page_url = str(page.get("url") or "")
        if not canonical or page_domain(page_url) != page_domain(canonical):
            continue
        page_path = urllib.parse.urlparse(page_url).path.rstrip("/") or "/"
        canonical_path = urllib.parse.urlparse(canonical).path.rstrip("/") or "/"
        if page_path != "/" and canonical_path == "/":
            affected.append(page)
    if not affected:
        return []
    affected_sorted = sorted(affected, key=buyer_route_priority)
    example = affected_sorted[0]
    return [action_record(stable_id("action", "canonical-root", "|".join(str(page.get("url") or "") for page in affected_sorted)), "Review non-root routes that canonicalize to the root page", f"Captured raw HTML shows {len(affected)} distinct non-root URL(s) declaring the root URL as canonical; for example {example.get('url')} currently declares {clean_text(example.get('canonical'), 260)}.", "Review the intended preferred page for each route. If a route is distinct, supply a route-specific canonical target for that URL rather than pointing every route at the homepage.", "Re-scan and verify the raw canonical field on each affected URL matches the intended preferred page.", [str(page.get("url") or "") for page in affected_sorted], [evidence(page, "canonical") for page in affected_sorted[:8]])]


def duplicate_title_actions(pages: list[dict[str, Any]], domain: str) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for page in pages:
        title = clean_text(page.get("title"), 180)
        if title:
            groups.setdefault(title.lower(), []).append(page)
    actions = []
    for _title_key, group in groups.items():
        if len(group) < 2:
            continue
        generic = GENERIC_TITLE_RE.match(clean_text(group[0].get("title"), 180)) is not None
        affected = [str(page.get("url") or "") for page in group]
        actions.append(action_record(stable_id("action", "duplicate-title", "|".join(affected)), "Make duplicate raw HTML titles specific", "Multiple captured public HTML pages share the same title; this is a source observation, not a measured visibility result.", "Write distinct raw HTML titles only where the affected pages serve different buyer intents.", "Re-scan and confirm raw HTML titles differ; do not treat this as proof of ranking or answer-engine impact.", affected, [evidence(page, "title") for page in group[:8]], suggested_titles=[inferred_title_for_page(page, domain) for page in group[:8]] if generic else []))
    return actions


def raw_content_actions(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    refresh, thin = [], []
    for page in pages:
        body = body_evidence(page)
        if body["unknown"] and body["basis"] in {"missing", "text_excerpt_only"} or body["coverage"] == "truncated":
            refresh.append(page)
        elif body["available"] and body["word_count"] < 25:
            thin.append(page)
    actions = []
    if refresh:
        actions.append(action_record(stable_id("action", "refresh-content-evidence", "|".join(str(page.get("url") or "") for page in refresh)), "Refresh scan before making body-content recommendations", "The saved scan does not include complete body evidence for these pages, so missing-answer or missing-table claims would be speculation.", "Run a fresh passive scan that captures content evidence before deciding whether body content is absent.", "Confirm the refreshed scan records full content evidence, then review recommendations again.", [str(page.get("url") or "") for page in refresh], [evidence(page, "content_evidence", body_evidence(page)["coverage"]) for page in refresh[:8]], observation_status="unknown_content_scope"))
    if thin:
        actions.append(action_record(stable_id("action", "thin-raw-content", "|".join(str(page.get("url") or "") for page in thin)), "Review pages with very little server-delivered body content", "Captured public HTML has very low body word counts; rendered content may exist, but the raw source provides little answer evidence.", "Check the rendered page and raw HTML. If the page relies on client-rendered content, decide whether key factual content should also be server-delivered.", "Re-scan and confirm raw content evidence includes the expected page-specific body copy.", [str(page.get("url") or "") for page in thin], [evidence(page, "content_evidence.word_count", body_evidence(page)["word_count"]) for page in thin[:8]], observation_status="rendered_unknown"))
    return actions


def missing_h1_actions(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    affected = [page for page in pages if not (page.get("h1") or [])]
    if not affected:
        return []
    return [action_record(stable_id("action", "missing-h1", "|".join(str(page.get("url") or "") for page in affected)), "Verify server-delivered H1 headings where raw HTML lacks them", "The saved public HTML evidence has no raw H1 for these pages; rendered content was not checked.", "Before adding anything, verify the rendered page heading; if the visible main heading exists only in JavaScript, decide whether raw HTML should expose a factual H1 too.", "Check the rendered page and raw HTML, then re-scan and confirm the affected URLs expose the intended H1 in captured public HTML.", [str(page.get("url") or "") for page in affected], [evidence(page, "h1", "empty") for page in affected[:8]], observation_status="rendered_unknown")]


def has_table(body: dict[str, Any]) -> bool:
    return int(body.get("table_count") or 0) > 0


def criteria_count(text: str) -> int:
    return len(set(re.findall(r"[a-z]+", text.lower())) & CRITERIA_WORDS)


def comparison_promise(page: dict[str, Any]) -> bool:
    source = " ".join([str(page.get("url") or ""), clean_text(page.get("title"), 180), " ".join(clean_text(item, 120) for item in page.get("h1") or [])]).lower()
    return bool(COMPARISON_RE.search(source))


AI_CLICHE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("staged_opener", re.compile(r"\b(?:let['’]s\s+(?:dive\s+in|explore|break\s+this\s+down|be\s+honest)|here['’]s\s+what\s+you\s+need\s+to\s+know|without\s+further\s+ado|now\s+let['’]s\s+look\s+at)\b", re.I)),
    ("inflated_filler", re.compile(r"\b(?:more\s+important\s+than\s+ever|in\s+today['’]s\s+fast[- ]paced|at\s+its\s+core|what\s+really\s+matters|the\s+real\s+question\s+is|it['’]s\s+important\s+to\s+note|it\s+is\s+worth\s+noting|game[- ]changer|delve\s+into|navigate\s+the\s+complexities|testament\s+to|rich\s+tapestry)\b", re.I)),
    ("stock_ai_vocab", re.compile(r"\b(?:unleash|unlock(?:ing)?\s+the\s+(?:power|potential)|elevate\s+your|holistic\s+approach|seamless(?:ly)?\s+integrat|cutting[- ]edge|paramount|pivotal\s+role|embark\s+on\s+a\s+journey|foster(?:ing)?\s+a\s+sense|in\s+the\s+ever[- ]evolving)\b", re.I)),
    ("not_x_but_y", re.compile(r"\bnot\s+(?:just|only|merely)\s+[^.!?\n]{3,60}\bbut\s+(?:also\s+)?", re.I)),
    ("one_line_closer", re.compile(r"\b(?:that\s+is\s+the\s+real\s+win|read\s+that\s+again|let\s+that\s+sink\s+in|this\s+shows\s+the\s+importance\s+of)\b", re.I)),
    ("arguing_with_no_one", re.compile(r"\b(?:this\s+isn['’]t\s+(?:mainly\s+)?about|don['’]t\s+get\s+me\s+wrong|a\s+tempting\s+approach\s+would\s+be|one\s+might\s+be\s+tempted\s+to)\b", re.I)),
    ("formulaic_closer", re.compile(r"\b(?:in\s+conclusion|to\s+sum\s+up|all\s+in\s+all|ultimately,\s+the\s+choice\s+is\s+yours)\b", re.I)),
)
THROAT_CLEARING_RE = re.compile(r"^\s*(?:in\s+today['’]s\s+world|when\s+it\s+comes\s+to|have\s+you\s+ever\s+wondered|whether\s+you['’]re\s+a|managing\s+your\s+\w+\s+can\s+feel\s+overwhelming)\b", re.I)
EDITORIAL_ROUTE_RE = re.compile(r"/(?:resources|guides|blog|articles|learn)/[^/]+", re.I)


def analyze_content_humanization(text: str, url: str = "") -> dict[str, Any]:
    raw = str(text or "").strip()
    words = re.findall(r"\b[\w'-]+\b", raw)
    word_count = len(words)
    em_dashes = raw.count("—") + len(re.findall(r"\s--\s", raw))
    em_dash_per_100 = round((em_dashes / max(word_count, 1)) * 100, 2)
    tells: list[str] = []
    for label, pattern in AI_CLICHE_PATTERNS:
        for match in pattern.findall(raw):
            snippet = clean_text(match, 60)
            if snippet:
                tells.append(f"{label}: {snippet}")
    if em_dashes >= 4 and em_dash_per_100 > 2.5:
        tells.append(f"em_dash_overuse: {em_dashes} em-dashes ({em_dash_per_100}/100 words)")

    # Sentence-length burstiness (std dev of word counts across sentences)
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw) if len(re.findall(r"\b[\w'-]+\b", s)) >= 3]
    burstiness_std = 0.0
    low_burstiness = False
    if len(sentences) >= 6:
        lengths = [len(re.findall(r"\b[\w'-]+\b", s)) for s in sentences]
        mean = sum(lengths) / len(lengths)
        burstiness_std = round((sum((x - mean) ** 2 for x in lengths) / len(lengths)) ** 0.5, 2)
        if word_count >= 300 and burstiness_std < 3.5:
            low_burstiness = True
            tells.append(f"low_burstiness: sentence length std_dev={burstiness_std} (<3.5)")

    # First-40-words direct-answer check (no throat-clearing opener)
    first_40 = " ".join(words[:40])
    throat_clearing = bool(THROAT_CLEARING_RE.search(first_40))
    if throat_clearing:
        tells.append("throat_clearing_intro: opening 40 words stall instead of giving a direct answer")

    is_editorial = bool(EDITORIAL_ROUTE_RE.search(url_path(url))) if url else False
    thin_editorial = is_editorial and 0 < word_count < 500
    score = max(0, 100 - len(tells) * 15 - (25 if thin_editorial else 0))
    return {
        "word_count": word_count,
        "em_dash_count": em_dashes,
        "em_dash_per_100_words": em_dash_per_100,
        "burstiness_std": burstiness_std,
        "low_burstiness": low_burstiness,
        "throat_clearing_intro": throat_clearing,
        "ai_tells": tells[:15],
        "thin_editorial": thin_editorial,
        "humanization_score": score,
        "passed": len(tells) == 0 and not thin_editorial,
    }


DANGLING_CHUNK_RE = re.compile(r"^\s*(?:this|these|those|it|they|as\s+mentioned\s+above|as\s+noted\s+above|in\s+that\s+case)\b", re.I)


def analyze_rag_chunkability(html: str, url: str = "") -> dict[str, Any]:
    """Evaluate how cleanly Sonar/Tavily/Brave/Gemini DR can slice and cite H2 chunks."""
    raw = str(html or "")
    sections = re.findall(r"(?is)<h2[^>]*>(.*?)</h2>(.*?)(?=<h2\b|</main>|</article>|$)", raw)
    chunks = []
    dangling = []
    oversized = []
    for raw_h2, raw_body in sections:
        heading = clean_text(re.sub(r"<[^>]+>", " ", raw_h2), 120)
        body_text = clean_text(re.sub(r"<svg[\s\S]*?</svg>|<[^>]+>", " ", raw_body), 8000)
        words = len(re.findall(r"\b[\w'-]+\b", body_text))
        if words < 15:
            continue
        is_dangling = bool(DANGLING_CHUNK_RE.search(body_text))
        if is_dangling:
            dangling.append(heading)
        if words > 550:
            oversized.append(f"{heading} ({words}w)")
        chunks.append({"heading": heading, "words": words, "dangling_opener": is_dangling})
    has_table = bool(re.search(r"<table\b", raw, re.I))
    score = max(0, 100 - len(dangling) * 15 - len(oversized) * 10 - (0 if has_table else 10))
    return {
        "url": url,
        "h2_chunks": len(chunks),
        "dangling_openers": dangling,
        "oversized_chunks": oversized,
        "has_extractable_table": has_table,
        "rag_score": score,
        "passed": len(dangling) == 0 and len(oversized) == 0 and len(chunks) >= 2,
    }


def content_coverage_gaps(pages: list[dict[str, Any]], domain: str) -> list[dict[str, Any]]:
    """Identify missing BOFU / high-intent AI-citation clusters for a domain."""
    eligible = [p for p in pages if body_evidence(p)["available"]]
    if len(eligible) < 2:
        return []
    combined = " ".join(
        (str(p.get("url") or "") + " " + str(p.get("title") or "")).lower()
        for p in eligible
    )
    clusters = [
        ("bofu_comparison", r"\b(?:vs|versus|compare|comparison|alternatives)\b", "Evaluate adding a BOFU side-by-side comparison page", "Captured pages lack a dedicated versus/comparison decision guide that AI answer engines and bottom-of-funnel buyers frequently cite."),
        ("bofu_cost_pricing", r"\b(?:cost|price|pricing|insurance|cash[- ]pay|copay|deductible)\b", "Evaluate adding a BOFU cost and pricing breakdown page", "Captured pages lack a clear pricing/cost breakdown page answering total out-of-pocket buyer questions."),
        ("bofu_trust_vetting", r"\b(?:how\s+to\s+choose|checklist|vet|review|eligibility|requirements)\b", "Evaluate adding a buyer evaluation checklist page", "Captured pages lack a clear eligibility or provider-vetting checklist page for high-intent buyers."),
    ]
    missing = []
    for cluster_id, pattern, title, reason in clusters:
        if not re.search(pattern, combined):
            missing.append(action_record(
                stable_id("action", "coverage-gap", domain or "site", cluster_id),
                title,
                reason,
                f"Review whether a human-edited BOFU guide covering {cluster_id.replace('_', ' ')} with structured criteria, a direct opening answer, and primary sources fits the site.",
                "Re-scan after publishing and confirm the new BOFU route appears with structured criteria and primary-source links.",
                [f"https://{domain}/"] if domain else [],
                [{"page_id": "", "url": f"https://{domain}/" if domain else "", "field": "content_coverage", "observed": f"missing_cluster={cluster_id}"}],
                kind="content_coverage",
                observation_status="structural_review_proposal",
            ))
    return missing


def humanization_and_depth_actions(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ai_flagged: list[tuple[dict[str, Any], dict[str, Any]]] = []
    thin_flagged: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for page in pages:
        body = body_evidence(page)
        if not body["available"]:
            continue
        url = str(page.get("url") or "")
        report = analyze_content_humanization(body["text"], url)
        if report["ai_tells"]:
            ai_flagged.append((page, report))
        if report["thin_editorial"]:
            thin_flagged.append((page, report))
    actions: list[dict[str, Any]] = []
    if ai_flagged:
        urls = [str(page.get("url") or "") for page, _ in ai_flagged]
        ev = [evidence(page, "humanization", "; ".join(rep["ai_tells"][:3])) for page, rep in ai_flagged[:8]]
        actions.append(action_record(
            stable_id("action", "humanize-ai-tells", "|".join(urls)),
            "Humanize pages with AI-writing tells",
            f"Captured body copy on {len(ai_flagged)} page(s) contains detectable AI-writing patterns (cliché openers, inflated filler, not-X-but-Y staging, or heavy em-dash density).",
            "Rewrite flagged passages in plain, direct human prose: replace stock filler phrases, state claims directly instead of not-X-but-Y contrasts, and vary punctuation beyond em-dashes.",
            "Re-scan and confirm analyze_content_humanization reports zero AI tells on the updated pages.",
            urls,
            ev,
            kind="content_humanization",
            observation_status="supported_observation",
        ))
    if thin_flagged:
        urls = [str(page.get("url") or "") for page, _ in thin_flagged]
        ev = [evidence(page, "word_count", f"{rep['word_count']} words (editorial guide < 500 words)") for page, rep in thin_flagged[:8]]
        actions.append(action_record(
            stable_id("action", "thin-editorial-depth", "|".join(urls)),
            "Expand thin editorial guide pages",
            f"{len(thin_flagged)} editorial/guide page(s) have fewer than 500 captured body words, which can underperform in search and trigger low-value content filters.",
            "Add concrete examples, comparison or reference tables, step-by-step guidance, and cited sources so each guide answers the full reader intent thoroughly.",
            "Re-scan and confirm editorial guides exceed 500 body words with concrete supporting structure.",
            urls,
            ev,
            kind="content_depth",
            observation_status="supported_observation",
        ))
    return actions


def content_gap_actions(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    affected = []
    for page in pages:
        body = body_evidence(page)
        if body["available"] and comparison_promise(page) and not has_table(body) and int(body.get("list_item_count", 0)) < 2 and len(body.get("criteria_terms", [])) < 3 and body["word_count"] >= 8:
            affected.append(page)
    if not affected:
        return []
    return [action_record(stable_id("action", "comparison-structure", "|".join(str(page.get("url") or "") for page in affected)), "Review comparison pages without captured criteria structure", "These pages promise comparison help. The captured HTML has no table, fewer than two list items, and fewer than three recognized criteria terms. Review whether the page helps a buyer make a choice.", "Add a concise criteria list or a table with Criterion, What to compare, and Question to ask. Use facts from the actual service category and link supporting sources; verify the current rendered page before editing.", "Re-scan and confirm the raw content evidence captures the intended criteria list or table if you add one.", [str(page.get("url") or "") for page in affected], [evidence(page, "content_evidence", body_evidence(page)["text"]) for page in affected[:8]], observation_status="structural_review_proposal")]


def build_strengths(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    strengths = []
    for page in pages:
        body = body_evidence(page)
        if not body["available"]:
            continue
        observed = []
        lower = body["text"].lower()
        if "short answer" in lower or "quick answer" in lower:
            observed.append("short_answer_present")
        if has_table(body):
            observed.append("comparison_table_present")
        if int(body.get("external_source_count") or 0) > 0:
            observed.append("external_source_links_present")
        if int(body.get("date_count") or 0) > 0 or re.search(r"\bupdated\b", lower):
            observed.append("date_signal_present")
        if observed:
            strengths.append({"url": str(page.get("url") or ""), "title": "; ".join(check.replace("_present", "").replace("_", " ") for check in observed), "observed_checks": observed, "evidence": [evidence(page, "content_evidence", body["text"])]})
    return strengths[:8]


def build_investigations(pages: list[dict[str, Any]], brand: str, domain: str) -> list[dict[str, Any]]:
    from knowledge import principles_for

    seen_questions: set[str] = set()
    scored: list[tuple[int, dict[str, Any]]] = []
    for page in sorted(pages, key=lambda page: (url_path(str(page.get("url") or "")).startswith(("/blog/", "/read/")), buyer_route_priority(page))):
        topic_info = route_topic(page, brand, domain)
        if not topic_info:
            continue
        topic, basis = topic_info
        question = question_from_topic(topic)
        if not question or question.lower() in seen_questions or CLAIM_RE.search(question):
            continue
        item = {"id": stable_id("investigation", question, str(page.get("url") or "")), "question": question, "title": title_from_topic(topic), "reason": "Untested visibility investigation inferred from the saved route/category path, not from measured AI visibility or copied page headings.", "target_url": str(page.get("url") or ""), "topic_basis": basis, "impact_status": "unmeasured", "observation_status": "untested_visibility_test", "evidence": [evidence(page, "url", page.get("url"))]}
        item["principles"] = principles_for("AEO-05", "AEO-01")
        scored.append((10 + (20 if COMPARISON_RE.search(topic) else 0), item))
        seen_questions.add(question.lower())
    scored.sort(key=lambda pair: pair[1]["title"].lower())
    return [item for _score, item in scored[:8]]


def analysis_summary(pages: list[dict[str, Any]]) -> dict[str, int]:
    bodies = [body_evidence(page) for page in pages]
    return {"pages_evaluated": len(pages), "body_available": sum(1 for body in bodies if body["available"]), "body_unknown": sum(1 for body in bodies if body["unknown"]), "content_evidence_pages": sum(1 for page in pages if isinstance(page.get("content_evidence"), dict))}


def internal_link_actions(scan: dict[str, Any], pages: list[dict[str, Any]], brand: str, domain: str) -> list[dict[str, Any]]:
    graph = scan.get("link_graph") or {}
    candidates = graph.get("orphan_candidates") or {}
    if not graph.get("complete") or candidates.get("status") != "known_within_complete_graph":
        return []
    eligible = {str(page.get("url") or ""): page for page in pages if investigation_candidate_page(page) and not excluded_route(str(page.get("url") or ""))}
    stop = BUYER_ROUTE_STOPWORDS | {"compare", "comparison", "best", "quote", "quotes", "the", "with", "from", "your", "our", "and", "for", "what", "how", "example"}

    def topics(page: dict[str, Any]) -> set[str]:
        text = " ".join(path_tokens(str(page.get("url") or ""))) + " " + remove_brand(str(page.get("title") or ""), brand, domain)
        return {x for x in re.findall(r"[a-z]+", text.lower()) if len(x) > 2 and x not in stop}

    actions = []
    for url in sorted(candidates.get("urls") or []):
        target = eligible.get(url)
        if not target:
            continue
        target_topics = topics(target)
        matches = [(len(target_topics & topics(page)), source_url, page) for source_url, page in eligible.items() if source_url != url]
        matches.sort(key=lambda x: (-x[0], x[1]))
        if not matches or matches[0][0] < 2:
            continue
        _overlap, source_url, source = matches[0]
        shared = sorted(target_topics & topics(source))
        anchor = clean_text(target.get("title") or " ".join(path_tokens(url)), 100)
        placement = {"source_url": source_url, "destination_url": url, "suggested_anchor": anchor, "topic_basis": shared, "basis": "shared_captured_path_and_title_terms", "status": "placement_proposal"}
        actions.append(action_record(stable_id("action", "internal-link", source_url, url),
            "Connect an isolated page from a relevant existing page",
            f"{url} has no incoming links within this complete captured graph. The proposed source page shares the captured topic terms {', '.join(shared)}.",
            f"Review a link from {source_url} to {url}, using an appropriate descriptive anchor such as '{anchor}' in the relevant section. Confirm the reader fit and destination before editing.",
            "Re-scan and confirm the source anchor, destination response and target inlink. A link observation does not establish ranking or AI citation impact.",
            [source_url, url], [evidence(source, "internal_link_absent", url), evidence(target, "inlinks", 0)],
            kind="internal_link", observation_status="supported_graph_observation", placements=[placement]))
        if len(actions) >= 5:
            break
    return actions


def build_scan_recommendations(scan: dict[str, Any] | None, project: dict[str, Any] | None = None) -> dict[str, Any]:
    from knowledge import MAX_PAGE_REVIEWS, knowledge_summary, page_review

    scan = scan or {}
    project = project or {}
    scan_url = str(scan.get("url") or project.get("domain") or "")
    domain = clean_domain(str(project.get("domain") or scan_url)) if (project.get("domain") or scan_url) else ""
    brand = clean_text(project.get("brand") or project.get("name") or "", 120)
    source_scan_id = str(scan.get("id") or "")
    source_scan_at = str(scan.get("completed_at") or scan.get("updated_at") or scan.get("created_at") or "")
    raw_pages = [page for page in (scan.get("pages") or []) if isinstance(page, dict)]
    trusted_pages = [page for page in raw_pages if same_project_page(page, domain)] if domain else raw_pages
    base: dict[str, Any] = {"project_id": str(project.get("id") or scan.get("project_id") or ""), "domain": domain, "status": "scan_needed", "source_scan_id": source_scan_id, "source_scan_at": source_scan_at, "evidence_mode": "public-html", "analysis": {"pages_evaluated": 0, "body_available": 0, "body_unknown": 0, "content_evidence_pages": 0}, "strengths": [], "investigations": [], "actions": []}
    base.update({"knowledge": knowledge_summary(), "page_reviews": [], "page_review_scope": {"limit": MAX_PAGE_REVIEWS, "total": len(trusted_pages), "truncated": len(trusted_pages) > MAX_PAGE_REVIEWS}})
    from scan_review import review_scan

    native_review = review_scan({**scan, "pages": trusted_pages}, domain)
    base["deep_review"] = native_review
    native_coverage = native_review.get("coverage") or {}
    navigation = native_coverage.get("navigation") or {}
    content = native_coverage.get("content_review") or {}
    base["analysis_depth"] = {
        "version": native_review.get("version", "unknown"),
        "metadata": {"status": "checked" if trusted_pages else "unknown", "pages": len(trusted_pages)},
        "navigation": {"status": navigation.get("status", "unknown"), "pages": navigation.get("pages_evaluated", 0),
                       "reachable": navigation.get("reachable_pages"), "disconnected": navigation.get("unreachable_pages"),
                       "reason": navigation.get("reason") or "Reachability assessed within the captured HTML graph; indexing and JavaScript navigation are separate."},
        "content": {"status": "reviewed" if content.get("status") == "captured_samples_available" else "unknown",
                    "pages": content.get("pages_with_captured_paragraphs", 0),
                    "reason": "Captured passages checked for repeated supporting copy and numerical precision claims. These are review proposals, not whole-body similarity or factual truth verification."},
        "not_run": ["JavaScript rendering and calculator functionality", "Google indexing and search traffic", "Live answer-engine visibility", "Automatic semantic contradiction verification"],
    }
    if not raw_pages:
        base["status"] = "no_evidence" if source_scan_id else "scan_needed"
        return base
    if not trusted_pages:
        base["status"] = "no_evidence"
        return base
    actions: list[dict[str, Any]] = []
    actions.extend(canonical_root_actions(trusted_pages))
    actions.extend(duplicate_title_actions(trusted_pages, domain))
    actions.extend(raw_content_actions(trusted_pages))
    actions.extend(missing_h1_actions(trusted_pages))
    actions.extend(content_gap_actions(trusted_pages))
    actions.extend(humanization_and_depth_actions(trusted_pages))
    actions.extend(content_coverage_gaps(trusted_pages, domain))
    actions.extend(internal_link_actions(scan, trusted_pages, brand, domain))
    actions.extend(finding_actions(scan, trusted_pages))
    for item in native_review.get("findings") or []:
        extra = {key: value for key, value in item.items() if key not in {"id", "title", "reason", "proposed_action", "verification_plan", "affected_urls", "evidence"}}
        actions.append(action_record(item["id"], item["title"], item["reason"], item["proposed_action"], item["verification_plan"], item["affected_urls"], item["evidence"], **extra))
    actions.sort(key=lambda item: item.get("priority", 2))
    base["analysis"] = analysis_summary(trusted_pages)
    graph = scan.get("link_graph") or {}
    base["link_graph"] = {key: graph.get(key) for key in ("status", "complete", "truncated", "orphan_candidates", "stats")} if graph else {"status": "unknown", "complete": False, "reason": "legacy_scan_needs_fresh_link_capture"}
    base["strengths"] = build_strengths(trusted_pages)
    base["investigations"] = build_investigations(trusted_pages, brand, domain)
    base["actions"] = actions[:10]
    relevant = {url for action in base["actions"] for url in action.get("affected_urls", [])}
    ordered = sorted(trusted_pages, key=lambda page: (str(page.get("url") or "") not in relevant, buyer_route_priority(page)))
    base["page_reviews"] = [page_review(page, next((item for item in base["actions"] if page.get("url") in item.get("affected_urls", [])), None)) for page in ordered[:MAX_PAGE_REVIEWS]]
    base["status"] = "ready" if base["investigations"] or base["actions"] or base["strengths"] else "no_evidence"
    return base
