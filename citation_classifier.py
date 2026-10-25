"""AI Answer Citation Source Classifier and Gap Analyzer.

Inspired by OpenSEO's citation categorization and AI visibility audit workflows.
Classifies external and research sources cited in answer engines or evidence gaps into
five structured categories (owned, competitor, list/review, forum/community, reference/editorial)
and extracts actionable gap opportunities where third-party citations favor competitors.
"""
from __future__ import annotations

import re
import urllib.parse
from typing import Any

LIST_OR_REVIEW_DOMAINS = {
    "yelp.com", "g2.com", "capterra.com", "trustpilot.com", "clutch.co",
    "tripadvisor.com", "angi.com", "thumbtack.com", "bbb.org", "softwareadvice.com",
    "nerdwallet.com", "investopedia.com", "consumeraffairs.com", "sitejabber.com",
    "goodfirms.co", "upcity.com", "peerspot.com", "top10.com",
}

FORUM_OR_COMMUNITY_DOMAINS = {
    "reddit.com", "quora.com", "stackexchange.com", "stackoverflow.com",
    "medium.com", "news.ycombinator.com", "producthunt.com", "discord.com",
}

REFERENCE_OR_EDITORIAL_DOMAINS = {
    "wikipedia.org", "wikidata.org", "nytimes.com", "wsj.com", "bloomberg.com",
    "forbes.com", "reuters.com", "apnews.com", "bbc.com", "bbc.co.uk",
    "theverge.com", "techcrunch.com", "cnet.com", "wired.com", "zdnet.com",
}

CATEGORY_LABELS = {
    "owned_page": "Owned Website",
    "competitor_page": "Competitor Page",
    "list_or_review": "List or Review Article / Directory",
    "forum_or_community": "Community Discussion / Forum",
    "reference_or_editorial": "Reference or Editorial Publication",
    "general_web": "General Web Resource",
}

PATH_LIST_OR_REVIEW_RE = re.compile(
    r"\b(?:best|top-?\d+|review|reviews|comparison|versus|vs|alternatives|alternatives-to|directory|compare)\b",
    re.I,
)


def normalize_domain(value: str) -> str:
    """Normalize URL or domain to lower-case stripped hostname without www."""
    raw = (value or "").strip().lower()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    try:
        parsed = urllib.parse.urlparse(raw)
        host = (parsed.hostname or "").lower().rstrip(".")
        if host.startswith("www."):
            host = host[4:]
        return host
    except Exception:
        return ""


def classify_citation_source(
    url: str,
    title: str = "",
    own_domain: str = "",
    competitor_domains: list[str] | None = None,
) -> dict[str, Any]:
    """Classify one source URL into OpenSEO citation categories."""
    clean_url = (url or "").strip()
    domain = normalize_domain(clean_url)
    clean_title = (title or "").strip()
    clean_own = normalize_domain(own_domain)
    competitors = {normalize_domain(c) for c in (competitor_domains or []) if normalize_domain(c)}

    # 1. Check owned page
    if clean_own and (domain == clean_own or domain.endswith("." + clean_own)):
        return {
            "url": clean_url,
            "domain": domain,
            "category": "owned_page",
            "label": CATEGORY_LABELS["owned_page"],
            "is_third_party": False,
            "is_actionable_gap": False,
            "confidence": "high",
            "reason": f"Matches target brand domain '{clean_own}'",
        }

    # 2. Check competitor page
    for comp in competitors:
        if comp and (domain == comp or domain.endswith("." + comp)):
            return {
                "url": clean_url,
                "domain": domain,
                "category": "competitor_page",
                "label": CATEGORY_LABELS["competitor_page"],
                "is_third_party": True,
                "is_actionable_gap": True,
                "confidence": "high",
                "reason": f"Matches known competitor domain '{comp}'",
            }

    # 3. Check forum or community
    for forum_domain in FORUM_OR_COMMUNITY_DOMAINS:
        if domain == forum_domain or domain.endswith("." + forum_domain):
            return {
                "url": clean_url,
                "domain": domain,
                "category": "forum_or_community",
                "label": CATEGORY_LABELS["forum_or_community"],
                "is_third_party": True,
                "is_actionable_gap": True,
                "confidence": "high",
                "reason": f"Domain '{domain}' is a recognized community/forum platform",
            }
    if domain.startswith(("forum.", "forums.", "community.", "discussions.")):
        return {
            "url": clean_url,
            "domain": domain,
            "category": "forum_or_community",
            "label": CATEGORY_LABELS["forum_or_community"],
            "is_third_party": True,
            "is_actionable_gap": True,
            "confidence": "medium",
            "reason": f"Subdomain '{domain}' indicates a discussion forum",
        }

    # 4. Check list or review aggregator by domain
    for list_domain in LIST_OR_REVIEW_DOMAINS:
        if domain == list_domain or domain.endswith("." + list_domain):
            return {
                "url": clean_url,
                "domain": domain,
                "category": "list_or_review",
                "label": CATEGORY_LABELS["list_or_review"],
                "is_third_party": True,
                "is_actionable_gap": True,
                "confidence": "high",
                "reason": f"Domain '{domain}' is a known review site or business directory",
            }

    # Check list or review by URL path or title pattern
    try:
        path = urllib.parse.urlparse(clean_url).path
    except Exception:
        path = ""
    combined_signals = f"{path} {clean_title}"
    if PATH_LIST_OR_REVIEW_RE.search(combined_signals):
        return {
            "url": clean_url,
            "domain": domain,
            "category": "list_or_review",
            "label": CATEGORY_LABELS["list_or_review"],
            "is_third_party": True,
            "is_actionable_gap": True,
            "confidence": "medium",
            "reason": "URL path or title contains list/comparison/review signals",
        }

    # 5. Check reference or editorial by domain or TLD
    if domain.endswith((".edu", ".gov", ".mil")):
        return {
            "url": clean_url,
            "domain": domain,
            "category": "reference_or_editorial",
            "label": CATEGORY_LABELS["reference_or_editorial"],
            "is_third_party": True,
            "is_actionable_gap": False,
            "confidence": "high",
            "reason": f"Domain suffix indicates official academic/government reference",
        }
    for ref_domain in REFERENCE_OR_EDITORIAL_DOMAINS:
        if domain == ref_domain or domain.endswith("." + ref_domain):
            return {
                "url": clean_url,
                "domain": domain,
                "category": "reference_or_editorial",
                "label": CATEGORY_LABELS["reference_or_editorial"],
                "is_third_party": True,
                "is_actionable_gap": False,
                "confidence": "high",
                "reason": f"Domain '{domain}' is a recognized editorial publication or reference",
            }

    # 6. Fallback general web
    return {
        "url": clean_url,
        "domain": domain,
        "category": "general_web",
        "label": CATEGORY_LABELS["general_web"],
        "is_third_party": True,
        "is_actionable_gap": False,
        "confidence": "low",
        "reason": "Standard web source",
    }


def analyze_citation_gaps(
    sources: list[dict[str, Any]],
    own_domain: str,
    competitor_domains: list[str] | None = None,
) -> dict[str, Any]:
    """Analyze a collection of cited sources for competitive gaps and opportunity types."""
    classified_sources: list[dict[str, Any]] = []
    breakdown = {
        "owned_page": 0,
        "competitor_page": 0,
        "list_or_review": 0,
        "forum_or_community": 0,
        "reference_or_editorial": 0,
        "general_web": 0,
    }
    gap_opportunities: list[dict[str, Any]] = []

    for src in sources:
        url = str(src.get("url") or "")
        title = str(src.get("title") or "")
        if not url:
            continue
        classified = classify_citation_source(url, title, own_domain, competitor_domains)
        classified_sources.append(classified)
        cat = classified["category"]
        breakdown[cat] = breakdown.get(cat, 0) + 1

        if classified["is_actionable_gap"]:
            gap_opportunities.append({
                "url": classified["url"],
                "domain": classified["domain"],
                "category": cat,
                "label": classified["label"],
                "reason": classified["reason"],
                "recommended_action": (
                    f"Get brand listed or cited on this recurring {classified['label'].lower()}."
                    if cat in {"list_or_review", "forum_or_community"}
                    else f"Review competitor content on '{classified['domain']}' to identify missing buyer criteria on owned pages."
                ),
            })

    owned_present = breakdown["owned_page"] > 0
    competitor_present = breakdown["competitor_page"] > 0

    if not owned_present and (breakdown["list_or_review"] > 0 or competitor_present):
        summary = (
            f"Brand is absent from cited answers. Found {len(gap_opportunities)} third-party citation gap(s) "
            f"including {breakdown['list_or_review']} list/review directory(ies) where competitors appear."
        )
    elif owned_present and competitor_present:
        summary = (
            f"Brand is cited on {breakdown['owned_page']} owned source(s), but competitors also appear "
            f"on {breakdown['competitor_page']} source(s)."
        )
    elif owned_present:
        summary = f"Brand is cited on {breakdown['owned_page']} owned page(s) with zero competitor citations."
    else:
        summary = f"Analyzed {len(classified_sources)} cited source(s) across categories."

    return {
        "total_sources": len(classified_sources),
        "breakdown": breakdown,
        "sources": classified_sources,
        "gap_opportunities": gap_opportunities,
        "owned_coverage_status": "present" if owned_present else "absent",
        "competitor_presence_status": "present" if competitor_present else "absent",
        "summary": summary,
    }
