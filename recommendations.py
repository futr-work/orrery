from __future__ import annotations

import hashlib
import html
import re
import urllib.parse
from typing import Any

EXCLUDED_PATH_RE = re.compile(r"/(?:about|contact|privacy|legal|terms|support|help|login|account|admin|cart|checkout)(?:/|$)", re.I)
GENERIC_TITLE_RE = re.compile(r"^(home|homepage|welcome|untitled|index|services|products|blog|resources)$", re.I)
COMPARISON_RE = re.compile(r"\b(compare|comparison|versus|vs\.?|estimate|estimates|quote|quotes|fees|costs|prices|pricing|best|how to|guide)\b", re.I)
CLAIM_RE = re.compile(r"\b(rank(?:ing)?|traffic|conversion|revenue|visibility lift|guarantee|competition|competitors?)\b", re.I)
BRACKET_RE = re.compile(r"[\[\]{}]")
ERROR_HEADING_RE = re.compile(r"^(?:not found|404(?:\s+not found)?|access denied|forbidden|unauthorized|error)$", re.I)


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


def path_tokens(url: str) -> list[str]:
    parsed = urllib.parse.urlparse(str(url or ""))
    path = parsed.path.strip("/")
    if not path:
        return []
    tokens: list[str] = []
    for part in path.split("/"):
        stem = re.sub(r"\.[a-z0-9]+$", "", part.lower())
        tokens.extend(token for token in re.split(r"[-_]+", stem) if token)
    return [token for token in tokens if token not in {"and", "the", "a", "an", "to", "for", "with", "by", "of"}]


def excluded_route(url: str) -> bool:
    parsed = urllib.parse.urlparse(str(url or ""))
    return bool(EXCLUDED_PATH_RE.search(parsed.path or "/"))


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
    if isinstance(raw_h1, list):
        values.extend(clean_text(item, 80) for item in raw_h1)
    else:
        values.append(clean_text(raw_h1, 80))
    values.append(clean_text(page.get("title"), 100))
    return any(ERROR_HEADING_RE.match(value) for value in values if value)


def investigation_candidate_page(page: dict[str, Any]) -> bool:
    return explicit_success_status(page) and not error_heading_page(page)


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
    topic = re.sub(r"^(compare|choose|find)\s+", lambda m: m.group(1).capitalize() + " ", topic, flags=re.I)
    if not topic:
        return "Buyer investigation"
    return topic[:1].upper() + topic[1:]


def question_from_topic(topic: str) -> str:
    original = clean_text(topic, 150).strip("?.")
    lowered = original.lower()
    if lowered in {"service quotes", "compare service quotes"}:
        question = "How should customers compare service quotes before requesting one?"
    elif re.match(r"^how\s+(?:do|does|can|should)\b", original, re.I):
        question = original + "?"
    elif re.match(r"^how to\s+", original, re.I):
        task = re.sub(r"^how to\s+", "", original, flags=re.I).strip()
        question = "How do I " + task[:1].lower() + task[1:] + "?" if task else original + "?"
    elif re.match(r"^(compare|choose|evaluate|estimate|request|read)\b", original, re.I):
        question = "How should customers " + original[:1].lower() + original[1:] + "?"
    else:
        question = "What should customers compare before choosing " + original + "?"
    question = BRACKET_RE.sub("", question)
    return re.sub(r"\s+", " ", question).strip()


def topic_from_page(page: dict[str, Any], brand: str, domain: str) -> tuple[str, str, str] | None:
    h1_values = [clean_text(item, 160) for item in page.get("h1") or [] if clean_text(item)]
    title = clean_text(page.get("title"), 180)
    meta = clean_text(page.get("meta_description"), 220)
    candidates: list[tuple[str, str, int]] = []
    for h1 in h1_values:
        score = 30 + (20 if COMPARISON_RE.search(h1) else 0) + (8 if meta else 0)
        candidates.append((h1, "h1", score))
    if title and not GENERIC_TITLE_RE.match(title):
        score = 15 + (15 if COMPARISON_RE.search(title) else 0)
        candidates.append((title, "title", score))
    tokens = path_tokens(str(page.get("url") or ""))
    if tokens:
        inferred = " ".join(tokens[:8])
        score = 5 + (8 if COMPARISON_RE.search(inferred) else 0)
        candidates.append((inferred, "url_path_inferred", score))
    cleaned: list[tuple[str, str, int]] = []
    for value, basis, score in candidates:
        value = remove_brand(value, brand, domain)
        value = clean_text(value, 150)
        if not value or GENERIC_TITLE_RE.match(value):
            continue
        if basis == "url_path_inferred" and not COMPARISON_RE.search(value):
            continue
        cleaned.append((value, basis, score))
    if not cleaned:
        return None
    cleaned.sort(key=lambda item: (-item[2], item[1]))
    topic, basis, _score = cleaned[0]
    evidence_field = "h1" if basis == "h1" else "title" if basis == "title" else "url"
    return topic, basis, evidence_field


def evidence(page: dict[str, Any], field: str, observed: Any | None = None) -> dict[str, str]:
    value = observed
    if value is None:
        raw = page.get(field)
        if isinstance(raw, list):
            value = " | ".join(clean_text(item, 100) for item in raw if clean_text(item))
        else:
            value = raw
    return {
        "page_id": str(page.get("id") or ""),
        "url": str(page.get("url") or ""),
        "field": field,
        "observed": clean_text(value, 240),
    }


def stable_id(prefix: str, *parts: str) -> str:
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:10]
    return f"{prefix}_{digest}"


def finding_pages(scan: dict[str, Any], title: str) -> list[dict[str, Any]]:
    pages_by_url = {str(page.get("url") or ""): page for page in scan.get("pages") or []}
    out: list[dict[str, Any]] = []
    for finding in scan.get("findings") or []:
        if clean_text(finding.get("title"), 120).lower() != title.lower():
            continue
        for item in finding.get("evidence") or []:
            page = pages_by_url.get(str(item.get("url") or ""))
            if page and page not in out:
                out.append(page)
    return out


def inferred_title_for_page(page: dict[str, Any], domain: str) -> dict[str, str]:
    tokens = path_tokens(str(page.get("url") or ""))
    if not tokens:
        tokens = ["page"]
    draft = " ".join(token.capitalize() for token in tokens[:7])
    site = domain.split(".")[0].capitalize() if domain else "Site"
    return {"url": str(page.get("url") or ""), "title": f"{draft} | {site}", "basis": "inferred_from_path", "impact": "not_measured"}


def finding_title_key(value: Any) -> str:
    return clean_text(value, 160).lower()


def finding_is_actionable(finding: dict[str, Any]) -> bool:
    title = finding_title_key(finding.get("title"))
    category = clean_text(finding.get("category"), 80).lower()
    severity = clean_text(finding.get("severity"), 80).lower()
    if title in {"canonical urls observed"}:
        return False
    if title in {"pages without h1 headings", "duplicate page titles observed"}:
        return False
    if category in {"content", "schema"}:
        return True
    if severity in {"medium", "high", "critical"}:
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
            ev = {
                "page_id": str(item.get("page_id") or ""),
                "url": url,
                "field": clean_text(item.get("field"), 80),
                "observed": clean_text(item.get("observed"), 240),
            }
            evidence_items.append(ev)
            if url not in affected_urls:
                affected_urls.append(url)
        if not evidence_items:
            continue
        title = clean_text(finding.get("title"), 140) or "Review captured scan finding"
        actions.append(
            {
                "id": stable_id("action", str(finding.get("id") or title), "|".join(affected_urls)),
                "title": title,
                "reason": clean_text(finding.get("summary"), 240) or "Saved scan finding from public HTML evidence; this is not a measured visibility result.",
                "proposed_action": clean_text(finding.get("proposed_action"), 260) or "Review the affected captured pages and decide whether the observation needs a content update.",
                "verification_plan": clean_text(finding.get("verification_plan"), 260) or "Re-scan after changes and confirm the same public HTML fields changed as intended.",
                "affected_urls": affected_urls,
                "evidence": evidence_items[:8],
            }
        )
    return actions


def duplicate_title_actions(pages: list[dict[str, Any]], domain: str) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for page in pages:
        title = clean_text(page.get("title"), 180)
        if not title:
            continue
        key = title.lower()
        groups.setdefault(key, []).append(page)
    actions: list[dict[str, Any]] = []
    for title_key, group in groups.items():
        if len(group) < 2:
            continue
        generic = GENERIC_TITLE_RE.match(clean_text(group[0].get("title"), 180)) is not None
        affected = [str(page.get("url") or "") for page in group]
        actions.append(
            {
                "id": stable_id("action", "duplicate-title", "|".join(affected)),
                "title": "Make duplicate HTML titles specific",
                "reason": "Multiple captured public HTML pages share the same title; this is a source observation, not a measured visibility result.",
                "proposed_action": "Write distinct titles that describe each page's captured topic or route purpose.",
                "verification_plan": "Re-scan and confirm raw HTML titles differ; do not treat this as proof of ranking or answer-engine impact.",
                "affected_urls": affected,
                "evidence": [evidence(page, "title") for page in group[:8]],
                "suggested_titles": [inferred_title_for_page(page, domain) for page in group[:8]] if generic else [],
            }
        )
    return actions


def missing_h1_actions(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    affected = [page for page in pages if not (page.get("h1") or [])]
    if not affected:
        return []
    return [
        {
            "id": stable_id("action", "missing-h1", "|".join(str(page.get("url") or "") for page in affected)),
            "title": "Verify server-delivered H1 headings where raw HTML lacks them",
            "reason": "The saved public HTML evidence has no raw H1 for these pages; rendered content was not checked.",
            "proposed_action": "Before adding anything, verify the rendered page heading; if the visible main heading exists only in JavaScript, decide whether raw HTML should expose a factual H1 too.",
            "verification_plan": "Check the rendered page and raw HTML, then re-scan and confirm the affected URLs expose the intended H1 in captured public HTML.",
            "affected_urls": [str(page.get("url") or "") for page in affected],
            "evidence": [evidence(page, "h1", "empty") for page in affected[:8]],
        }
    ]


def build_investigations(pages: list[dict[str, Any]], brand: str, domain: str) -> list[dict[str, Any]]:
    investigations: list[dict[str, Any]] = []
    seen_questions: set[str] = set()
    scored: list[tuple[int, dict[str, Any]]] = []
    for page in pages:
        if excluded_route(str(page.get("url") or "")):
            continue
        if not investigation_candidate_page(page):
            continue
        topic_info = topic_from_page(page, brand, domain)
        if not topic_info:
            continue
        topic, basis, field = topic_info
        question = question_from_topic(topic)
        if not question or question.lower() in seen_questions or CLAIM_RE.search(question):
            continue
        ev = [evidence(page, field)]
        meta = clean_text(page.get("meta_description"), 220)
        if meta:
            ev.append(evidence(page, "meta_description", meta))
        reason_basis = "captured H1" if basis == "h1" else "captured title" if basis == "title" else "URL path inference"
        item = {
            "id": stable_id("investigation", question, str(page.get("url") or "")),
            "question": question,
            "title": title_from_topic(topic),
            "reason": f"Recommended from {reason_basis} in saved public HTML; this is a suggested investigation, not measured AI visibility.",
            "target_url": str(page.get("url") or ""),
            "topic_basis": basis,
            "evidence": ev,
        }
        score = 0
        if basis == "h1":
            score += 50
        if COMPARISON_RE.search(topic):
            score += 40
        if meta:
            score += 10
        scored.append((score, item))
        seen_questions.add(question.lower())
    scored.sort(key=lambda pair: (-pair[0], pair[1]["title"].lower()))
    investigations = [item for _score, item in scored[:8]]
    return investigations


def build_scan_recommendations(scan: dict[str, Any] | None, project: dict[str, Any] | None = None) -> dict[str, Any]:
    scan = scan or {}
    project = project or {}
    scan_url = str(scan.get("url") or project.get("domain") or "")
    domain = clean_domain(str(project.get("domain") or scan_url)) if (project.get("domain") or scan_url) else ""
    brand = clean_text(project.get("brand") or project.get("name") or "", 120)
    source_scan_id = str(scan.get("id") or "")
    source_scan_at = str(scan.get("completed_at") or scan.get("updated_at") or scan.get("created_at") or "")
    raw_pages = [page for page in (scan.get("pages") or []) if isinstance(page, dict)]
    trusted_pages = [page for page in raw_pages if same_project_page(page, domain)] if domain else raw_pages
    base = {
        "project_id": str(project.get("id") or scan.get("project_id") or ""),
        "domain": domain,
        "status": "scan_needed",
        "source_scan_id": source_scan_id,
        "source_scan_at": source_scan_at,
        "evidence_mode": "public-html",
        "investigations": [],
        "actions": [],
    }
    if not raw_pages:
        base["status"] = "no_evidence" if source_scan_id else "scan_needed"
        return base
    if not trusted_pages:
        base["status"] = "no_evidence"
        return base
    investigations = build_investigations(trusted_pages, brand, domain)
    actions = []
    actions.extend(finding_actions(scan, trusted_pages))
    actions.extend(missing_h1_actions(trusted_pages))
    actions.extend(duplicate_title_actions(trusted_pages, domain))
    base["investigations"] = investigations
    base["actions"] = actions[:8]
    base["status"] = "ready" if investigations or actions else "no_evidence"
    return base
