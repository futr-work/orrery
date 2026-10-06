from __future__ import annotations

import hashlib
import re
import urllib.parse
from typing import Any


BAD_HUMAN_CLARIFY = re.compile(r"\b(could you please specify|please specify|which page|clarify|provide more|tell me which)\b", re.I)
ISSUE_WORDS = {
    "duplicate_raw_titles": re.compile(r"\b(duplicate|same).{0,30}\b(title|titles)\b|\b(title|titles).{0,30}\b(duplicate|same)\b", re.I),
    "homepage_canonical_targets": re.compile(r"\b(canonical|canonicals).{0,60}\b(home|homepage|root)|\b(home|homepage|root).{0,60}\bcanonical", re.I),
    "raw_content_delivery": re.compile(r"\b(raw|server|html).{0,50}\b(content|body|rendered)|\b(rendered).{0,50}\b(raw|server|html)", re.I),
    "canonical_cycle": re.compile(r"\b(canonical).{0,40}\b(cycle|circular)|\b(cycle|circular).{0,40}\bcanonical", re.I),
}
UNSUPPORTED = re.compile(r"\b(minimum\s+\d+\s+words?|at\s+least\s+\d+\s+words?|\d+\s*[–-]\s*\d+\s+words?|word\s+target|faq|product\s+schema|rich\s+result|ctr|rank(?:ing)?|traffic|publish)\b", re.I)


def norm(value: Any, limit: int = 500) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def source_id(source: dict[str, Any], fallback: str = "") -> str:
    return norm(source.get("id") or source.get("source_id") or fallback, 120)


def host(url: str) -> str:
    return (urllib.parse.urlparse(url).hostname or "").lower().removeprefix("www.")


def path(url: str) -> str:
    return urllib.parse.urlparse(url).path.rstrip("/") or "/"


def issue_id(kind: str, values: list[str]) -> str:
    digest = hashlib.sha256("|".join(sorted(values)).encode()).hexdigest()[:10]
    return f"{kind}:{digest}"


def evidence_item(source: dict[str, Any], field: str, observed: Any) -> dict[str, str]:
    return {"source_id": source_id(source), "field": field, "observed": norm(observed, 260)}


def page_facts(sources: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    pages = {}
    for idx, source in enumerate(sources):
        facts = source.get("facts") if isinstance(source.get("facts"), dict) else source
        if facts.get("url"):
            sid = source_id(source, f"p{idx}")
            pages[sid] = {**facts, "_source_id": sid}
    return pages


def summary_facts(sources: list[dict[str, Any]]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for idx, source in enumerate(sources):
        facts = source.get("facts") if isinstance(source.get("facts"), dict) else {}
        for key in ("captured_pages", "duplicate_title_groups", "root_canonical_pages", "root_canonical_count", "raw_sparse_count", "raw_sparse_pages", "sampled_raw_sparse_pages", "schema_checked_pages"):
            if key in facts:
                merged[key] = facts[key]
                merged.setdefault("_summary_source_id", source_id(source, f"s{idx}"))
    return merged


def source_lookup(sources: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {source_id(source, f"s{idx}"): source for idx, source in enumerate(sources)}


def make_issue(kind: str, title: str, summary: str, proposed: str, verify: str, urls: list[str], evidence: list[dict[str, str]], affected_url_count: int | None = None) -> dict[str, Any]:
    count = affected_url_count if affected_url_count is not None else len(urls)
    return {
        "issue_id": issue_id(kind, urls + [title, str(count)]),
        "issue_type": kind,
        "title": title,
        "summary": summary,
        "proposed_action": proposed,
        "verification_plan": verify,
        "affected_urls": urls,
        "affected_url_count": count,
        "affected_urls_sampled": count > len(urls),
        "evidence": evidence,
        "verification_status": "supported_observation",
        "status": "supported_observation",
        "impact_status": "unmeasured",
    }


def build_issue_catalog(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pages = page_facts(sources)
    summary = summary_facts(sources)
    lookup = source_lookup(sources)
    issues: list[dict[str, Any]] = []
    summary_id = summary.get("_summary_source_id", "")
    for group in summary.get("duplicate_title_groups") or []:
        urls = list(group.get("urls") or [])
        count = int(group.get("count") or len(urls))
        if count < 2 or len(urls) < 1:
            continue
        ev = [{"source_id": summary_id, "field": "duplicate_title_groups", "observed": f"title={norm(group.get('title'), 180)}; count={count}; sampled_urls={len(urls)}"}]
        issues.append(make_issue("duplicate_raw_titles", "Review duplicate raw HTML titles", f"{count} captured pages share the raw title '{norm(group.get('title'), 120)}'.", "Review whether the affected URLs serve distinct buyer intents, then write page-specific raw titles where appropriate.", "Re-scan and confirm each affected URL exposes its intended raw title.", urls, ev, affected_url_count=count))
    root_pages = summary.get("root_canonical_pages") or []
    if root_pages:
        urls = [item.get("url", "") for item in root_pages if item.get("url")]
        count = int(summary.get("root_canonical_count") or len(urls))
        ev = [{"source_id": summary_id, "field": "root_canonical_pages", "observed": f"count={count}; sampled_urls={len(urls)}"}]
        issues.append(make_issue("homepage_canonical_targets", "Review non-root pages canonicalized to the homepage", f"{count} non-root captured URL(s) declare the homepage as canonical.", "Review the intended preferred page for each URL; if a route is distinct, use a route-specific canonical rather than the homepage.", "Re-scan and confirm raw canonical values match the intended preferred pages.", urls, ev, affected_url_count=count))
    sparse_pages = []
    sparse_evidence = []
    for sid, facts in pages.items():
        if "raw_body_words" not in facts or facts.get("body_coverage") != "full":
            continue
        rendered = facts.get("rendered") if isinstance(facts.get("rendered"), dict) else {}
        raw_words = int(facts.get("raw_body_words") or 0)
        if raw_words < 25:
            sparse_pages.append(facts.get("url", ""))
            observed = f"raw_body_words={raw_words}; rendered_status={rendered.get('status', 'unknown')}; rendered_word_count={rendered.get('word_count', 'unknown')}"
            sparse_evidence.append({"source_id": sid, "field": "raw_body_words/rendered", "observed": observed})
    summary_sparse = summary.get("raw_sparse_pages") or summary.get("sampled_raw_sparse_pages") or []
    summary_sparse_urls = [item.get("url", "") for item in summary_sparse if isinstance(item, dict) and item.get("url")]
    sparse_count = int(summary.get("raw_sparse_count") or len(sparse_pages))
    if sparse_count and not sparse_pages and summary_sparse_urls:
        sparse_pages = summary_sparse_urls
    if sparse_count:
        if summary.get("raw_sparse_count"):
            sparse_evidence.insert(0, {"source_id": summary_id, "field": "raw_sparse_count", "observed": f"count={sparse_count}; sampled_urls={len(sparse_pages)}"})
        issues.append(make_issue("raw_content_delivery", "Review server-delivered body content", f"{sparse_count} captured page(s) have fewer than 25 raw body words with full raw-body coverage; rendered availability is unknown unless separately observed.", "Compare rendered output, raw HTML metadata, and server-delivered body text. Repair route metadata or delivery only where the route is meant to be distinct.", "Re-scan and, when available, compare rendered and raw metadata/body counts for the affected URLs.", sparse_pages, sparse_evidence[:8], affected_url_count=sparse_count))
    issues.extend(canonical_cycle_issues(pages))
    return issues


def canonical_cycle_issues(pages: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    by_url = {facts.get("url"): sid for sid, facts in pages.items() if facts.get("url")}
    out = []
    seen = set()
    for sid, facts in pages.items():
        url = facts.get("url", "")
        canonical = facts.get("canonical", "")
        if not url or not canonical or url == canonical:
            continue
        other_sid = by_url.get(canonical)
        if not other_sid:
            continue
        other = pages[other_sid]
        if other.get("canonical") == url:
            key = tuple(sorted([url, canonical]))
            if key in seen:
                continue
            seen.add(key)
            out.append(make_issue("canonical_cycle", "Review canonical cycle", f"Captured canonicals form a cycle between {url} and {canonical}.", "Choose one intended preferred URL and update canonicals so the pair no longer points at each other.", "Re-scan and confirm the canonical graph no longer contains the A-to-B-to-A cycle.", [url, canonical], [{"source_id": sid, "field": "canonical", "observed": canonical}, {"source_id": other_sid, "field": "canonical", "observed": other.get("canonical", "")}]))
    return out


def proposal_text(proposal: dict[str, Any]) -> str:
    return " ".join(norm(proposal.get(k), 500) for k in ("issue_id", "title", "reason", "proposed_action", "verification_plan"))


def validate_proposals(proposals: list[dict[str, Any]], sources: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    catalog = build_issue_catalog(sources)
    by_id = {item["issue_id"]: item for item in catalog}
    known_source_ids = set(source_lookup(sources))
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    used = set()
    for proposal in proposals:
        text = proposal_text(proposal)
        explicit_id = norm(proposal.get("issue_id"), 160)
        ids = proposal_source_ids(proposal)
        if UNSUPPORTED.search(text):
            rejected.append({"proposal": proposal, "reason": "unsupported_or_policy_rejected"})
            continue
        if not ids:
            rejected.append({"proposal": proposal, "reason": "missing_supporting_source_ids"})
            continue
        if ids - known_source_ids:
            rejected.append({"proposal": proposal, "reason": "unknown_source_ids"})
            continue
        match = by_id.get(explicit_id)
        if explicit_id and not match:
            rejected.append({"proposal": proposal, "reason": "unknown_issue_id"})
            continue
        if match and not source_overlap(match, proposal):
            rejected.append({"proposal": proposal, "reason": "source_ids_do_not_support_issue"})
            continue
        kinds = [kind for kind, pattern in ISSUE_WORDS.items() if pattern.search(text)]
        if match and "canonical_cycle" in kinds and match["issue_type"] != "canonical_cycle":
            rejected.append({"proposal": proposal, "reason": "false_premise_unsupported_by_catalog"})
            continue
        if not match:
            if "canonical_cycle" in kinds:
                kinds = ["canonical_cycle"]
            candidates = [item for item in catalog if item["issue_type"] in kinds]
            candidates = filter_by_sources(candidates, proposal)
            match = candidates[0] if candidates else None
            if not match and "canonical_cycle" in kinds:
                rejected.append({"proposal": proposal, "reason": "false_premise_unsupported_by_catalog"})
                continue
        if not match:
            rejected.append({"proposal": proposal, "reason": "no_supported_catalog_issue"})
            continue
        if match["issue_id"] in used:
            rejected.append({"proposal": proposal, "reason": "duplicate_catalog_issue"})
            continue
        used.add(match["issue_id"])
        accepted.append(dict(match))
    return {"accepted": accepted, "rejected": rejected}


def evidence_source_ids(issue: dict[str, Any]) -> set[str]:
    return {ev.get("source_id", "") for ev in issue.get("evidence", []) if ev.get("source_id")}


def proposal_source_ids(proposal: dict[str, Any]) -> set[str]:
    return {norm(item, 120) for item in proposal.get("source_ids") or [] if norm(item, 120)}


def source_overlap(issue: dict[str, Any], proposal: dict[str, Any]) -> bool:
    ids = proposal_source_ids(proposal)
    return bool(ids & evidence_source_ids(issue))


def filter_by_sources(candidates: list[dict[str, Any]], proposal: dict[str, Any]) -> list[dict[str, Any]]:
    ids = proposal_source_ids(proposal)
    if not ids:
        return []
    return [item for item in candidates if ids & evidence_source_ids(item)]


def validate_followup(question: str, intent: str, prior_queries: list[str]) -> dict[str, Any]:
    q = norm(question, 500)
    low = q.lower()
    prior = {norm(item, 500).lower() for item in prior_queries}
    if not q:
        return {"allowed": False, "reason": "empty_question"}
    if low in prior or low == norm(intent, 500).lower():
        return {"allowed": False, "reason": "repeated_query"}
    if BAD_HUMAN_CLARIFY.search(q):
        return {"allowed": False, "reason": "human_clarification_request"}
    if re.search(r"\b(canonical|duplicate|raw|rendered|schema|json-ld|contradiction|mismatch|compare)\b", q, re.I):
        return {"allowed": True, "reason": "catalog_or_contradiction_check"}
    return {"allowed": False, "reason": "not_tied_to_supported_check"}
