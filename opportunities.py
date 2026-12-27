"""BOFU opportunity qualification, competitor sitemap diff, and cannibalization overlap audit.

Deterministic, no-network analysis helpers that feed #27 niche-site proposals and
existing-domain page planning. Unknown SERP/authority metrics remain explicitly
marked `unknown` / `not_measured`.
"""
from __future__ import annotations

import math
import re
import urllib.parse
from collections import defaultdict
from typing import Any

FUNNEL_STAGES = ("bofu", "mofu", "tofu", "unknown")
SERP_OPENNESS = ("open", "mixed", "high_da_locked", "unknown")
LEVERAGE_TYPES = ("b2b", "group", "decision_maker", "embeddable", "consumer", "unknown")
ROUTE_DECISIONS = (
    "expand_existing",
    "new_page_existing_domain",
    "new_niche_site",
    "short_video",
    "deprioritize",
)
CONVERSION_TYPES = ("lead", "call", "signup", "purchase", "content", "unknown")

MAX_SITEMAP_URLS = 2000
MAX_AUDIT_PAGES = 500

_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "into",
    "is", "it", "of", "on", "or", "our", "that", "the", "this", "to", "with", "your",
    "how", "what", "why", "when", "where", "who", "guide", "tips", "best", "top",
})
_STRUCTURAL_SEGMENTS = frozenset({
    "blog", "blogs", "post", "posts", "article", "articles", "page", "pages",
    "category", "categories", "tag", "tags", "news", "en", "us", "uk", "ca", "au",
    "index", "home", "www",
})
_SECRET_RE = re.compile(
    r"(?i)(?:password|api[_-]?key|secret|auth[_-]?token|cookie)\s*[:=]|bearer\s+[a-z0-9._-]{12,}|sk-[a-z0-9_-]{12,}"
)


def _clean_text(value: Any, limit: int = 300) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("Text fields must be strings")
    cleaned = value.strip()
    if len(cleaned) > limit or "\x00" in cleaned:
        raise ValueError("Text exceeds field limit or contains invalid characters")
    if _SECRET_RE.search(cleaned):
        raise ValueError("Do not store credentials in opportunity records")
    return cleaned


def _choice(value: Any, allowed: tuple[str, ...], field: str, default: str = "unknown") -> str:
    if value is None or value == "":
        return default
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    normalized = value.strip().lower()
    if normalized not in allowed:
        raise ValueError(f"{field} must be one of: {', '.join(allowed)}")
    return normalized


def _optional_score_1_10(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("relevance_score must be an integer from 1 to 10")
    if not 1 <= value <= 10:
        raise ValueError("relevance_score must be an integer from 1 to 10")
    return value


def _optional_nonnegative_number(value: Any, field: str, max_value: float | None = None) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a finite nonnegative number")
    num = float(value)
    if not math.isfinite(num) or num < 0 or (max_value is not None and num > max_value):
        raise ValueError(f"{field} must be a finite nonnegative number" + (f" <= {max_value}" if max_value is not None else ""))
    return num


def recommend_route_decision(
    *,
    funnel_stage: str,
    relevance_score: int | None,
    serp_openness: str,
    leverage_type: str,
    existing_page_url: str = "",
    existing_domain_fit: bool = True,
) -> tuple[str, str]:
    """Deterministically recommend a route decision per Compact Keywords and #27."""
    if relevance_score is not None and relevance_score <= 3:
        return "deprioritize", "Low business relevance (<= 3/10)."
    if existing_page_url:
        return "expand_existing", "An existing page already targets this intent; expand it to avoid cannibalization."
    if serp_openness == "high_da_locked":
        if funnel_stage in {"bofu", "mofu"}:
            return "short_video", "SERP is high-DA locked; test short-form video or parasite surface before building a standalone page."
        return "deprioritize", "TOFU query on a high-DA locked SERP; deprioritize."
    if not existing_domain_fit:
        if funnel_stage == "bofu" and serp_openness in {"open", "mixed"} and (relevance_score is None or relevance_score >= 7):
            return "new_niche_site", "High-relevance BOFU demand outside current domain scope with viable SERP openness; candidate for #27 niche-site proposal."
        return "deprioritize", "Outside current domain scope without sufficient BOFU and SERP openness evidence for a new niche site."
    if funnel_stage == "bofu":
        return "new_page_existing_domain", "BOFU intent aligned with existing domain; default to a focused page on the existing site."
    if funnel_stage == "mofu" and serp_openness in {"open", "mixed"}:
        return "new_page_existing_domain", "MOFU intent with viable SERP openness on an existing domain."
    if funnel_stage == "tofu" and leverage_type == "embeddable":
        return "new_page_existing_domain", "TOFU embeddable/linkable asset on existing domain."
    if serp_openness == "open" and relevance_score is not None and relevance_score >= 7:
        return "new_page_existing_domain", "Open SERP with high business relevance on an existing domain."
    return "deprioritize", "Insufficient BOFU/relevance/SERP evidence to prioritize ahead of closer-to-revenue pages."


def qualify_opportunity(payload: dict[str, Any], *, url_normalizer=None) -> dict[str, Any]:
    """Validate and qualify a keyword/topic opportunity with BOFU fields (feeds #27)."""
    if not isinstance(payload, dict):
        raise ValueError("Opportunity payload must be an object")
    keyword = _clean_text(payload.get("keyword") or payload.get("topic"), 200)
    if not keyword:
        raise ValueError("keyword or topic is required")

    funnel_stage = _choice(payload.get("funnel_stage"), FUNNEL_STAGES, "funnel_stage")
    relevance_score = _optional_score_1_10(payload.get("relevance_score"))
    serp_openness = _choice(payload.get("serp_openness"), SERP_OPENNESS, "serp_openness")
    leverage_type = _choice(payload.get("leverage_type"), LEVERAGE_TYPES, "leverage_type")
    conversion_type = _choice(payload.get("conversion_type"), CONVERSION_TYPES, "conversion_type")

    existing_domain_fit = payload.get("existing_domain_fit", True)
    if not isinstance(existing_domain_fit, bool):
        raise ValueError("existing_domain_fit must be a boolean")

    raw_existing_url = _clean_text(payload.get("existing_page_url"), 2048)
    existing_page_url = url_normalizer(raw_existing_url) if raw_existing_url and url_normalizer else raw_existing_url

    search_volume = _optional_nonnegative_number(payload.get("search_volume"), "search_volume")
    difficulty = _optional_nonnegative_number(payload.get("difficulty"), "difficulty", max_value=100.0)
    source = _clean_text(payload.get("source"), 200)
    observed_at = _clean_text(payload.get("observed_at"), 10)
    notes = _clean_text(payload.get("notes"), 1000)

    recommended_route, route_reason = recommend_route_decision(
        funnel_stage=funnel_stage,
        relevance_score=relevance_score,
        serp_openness=serp_openness,
        leverage_type=leverage_type,
        existing_page_url=existing_page_url,
        existing_domain_fit=existing_domain_fit,
    )

    explicit_route = payload.get("route_decision")
    if explicit_route is not None and explicit_route != "":
        route_decision = _choice(explicit_route, ROUTE_DECISIONS, "route_decision", default=recommended_route)
        route_override = route_decision != recommended_route
    else:
        route_decision = recommended_route
        route_override = False

    unknown_metrics = []
    if funnel_stage == "unknown":
        unknown_metrics.append("funnel_stage")
    if relevance_score is None:
        unknown_metrics.append("relevance_score")
    if serp_openness == "unknown":
        unknown_metrics.append("serp_openness")
    if leverage_type == "unknown":
        unknown_metrics.append("leverage_type")
    if search_volume is None:
        unknown_metrics.append("search_volume")
    if difficulty is None:
        unknown_metrics.append("difficulty")

    return {
        "keyword": keyword,
        "normalized_keyword": " ".join(keyword.lower().split()),
        "funnel_stage": funnel_stage,
        "relevance_score": relevance_score,
        "relevance_status": "measured" if relevance_score is not None else "not_measured",
        "serp_openness": serp_openness,
        "serp_openness_status": "measured" if serp_openness != "unknown" else "not_measured",
        "leverage_type": leverage_type,
        "conversion_type": conversion_type,
        "existing_domain_fit": existing_domain_fit,
        "existing_page_url": existing_page_url,
        "search_volume": search_volume,
        "search_volume_status": "measured" if search_volume is not None else "not_measured",
        "difficulty": difficulty,
        "difficulty_status": "measured" if difficulty is not None else "not_measured",
        "route_decision": route_decision,
        "recommended_route": recommended_route,
        "route_override": route_override,
        "route_reason": route_reason,
        "unknown_metrics": unknown_metrics,
        "source": source or "operator_assessment",
        "observed_at": observed_at or None,
        "notes": notes,
        "provenance": "operator_qualified_no_external_fetch",
    }


def _stem_token(token: str) -> str:
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith(("ches", "shes", "xes", "zes", "ses")):
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        return token[:-1]
    return token


def _url_segments_and_tokens(url: str) -> tuple[str, list[str], set[str]]:
    parsed = urllib.parse.urlsplit(url.strip())
    path = urllib.parse.unquote(parsed.path or "/").strip("/")
    raw_segments = [seg for seg in path.split("/") if seg]
    clean_segments = []
    tokens: set[str] = set()
    for seg in raw_segments:
        base = re.sub(r"\.(?:html?|php|aspx?|jsp)$", "", seg, flags=re.IGNORECASE).lower()
        if not base or base.isdigit() or base in _STRUCTURAL_SEGMENTS:
            continue
        clean_segments.append(base)
        for part in re.findall(r"[a-z0-9]+", base):
            if len(part) < 2 or part.isdigit() or part in _STOPWORDS:
                continue
            tokens.add(_stem_token(part))
    hub = clean_segments[0] if len(clean_segments) >= 2 else (clean_segments[0] if clean_segments else "root")
    return path or "/", clean_segments, tokens


def _text_tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for part in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if len(part) < 2 or part.isdigit() or part in _STOPWORDS:
            continue
        tokens.add(_stem_token(part))
    return tokens


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def diff_competitor_sitemaps(own_urls: list[str], competitor_urls: list[str]) -> dict[str, Any]:
    """Compare supplied own URLs against competitor URLs to surface uncovered topic clusters."""
    if not isinstance(own_urls, list) or not isinstance(competitor_urls, list):
        raise ValueError("own_urls and competitor_urls must be lists of URL strings")
    if len(own_urls) > MAX_SITEMAP_URLS or len(competitor_urls) > MAX_SITEMAP_URLS:
        raise ValueError(f"URL lists are limited to {MAX_SITEMAP_URLS} entries each")

    own_index = []
    for raw in own_urls:
        url = _clean_text(raw, 2048)
        if not url:
            continue
        path, segs, tokens = _url_segments_and_tokens(url)
        if tokens:
            own_index.append({"url": url, "path": path, "slug": "/".join(segs), "tokens": tokens})

    gaps = []
    partial_overlaps = []
    covered = []
    clusters: dict[str, list[dict[str, Any]]] = defaultdict(list)
    seen_comp = set()

    for raw in competitor_urls:
        url = _clean_text(raw, 2048)
        if not url or url in seen_comp:
            continue
        seen_comp.add(url)
        path, segs, tokens = _url_segments_and_tokens(url)
        if not tokens:
            continue
        slug = "/".join(segs)
        hub = segs[0] if segs else "root"

        best_score = 0.0
        best_own = None
        for own in own_index:
            if own["slug"] == slug:
                best_score = 1.0
                best_own = own["url"]
                break
            score = _jaccard(tokens, own["tokens"])
            if score > best_score:
                best_score = score
                best_own = own["url"]

        entry = {
            "url": url,
            "path": "/" + path.lstrip("/"),
            "hub": hub,
            "tokens": sorted(tokens),
            "overlap_score": round(best_score, 3),
            "closest_own_url": best_own,
        }
        if best_score >= 0.6:
            covered.append(entry)
        elif best_score >= 0.3:
            partial_overlaps.append(entry)
        else:
            gaps.append(entry)
            clusters[hub].append(entry)

    cluster_summary = [
        {"hub": hub, "gap_count": len(items), "sample_urls": [x["url"] for x in items[:5]]}
        for hub, items in sorted(clusters.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    ]
    return {
        "own_url_count": len(own_index),
        "competitor_url_count": len(gaps) + len(partial_overlaps) + len(covered),
        "gap_count": len(gaps),
        "partial_overlap_count": len(partial_overlaps),
        "covered_count": len(covered),
        "clusters": cluster_summary,
        "gaps": gaps,
        "partial_overlaps": partial_overlaps,
        "provenance": "supplied_url_lists_no_network_fetch",
    }


def audit_cannibalization(pages: list[dict[str, Any]]) -> dict[str, Any]:
    """Detect keyword/topic cannibalization pairs and zero-value prune candidates (G11)."""
    if not isinstance(pages, list):
        raise ValueError("pages must be a list of page objects")
    if len(pages) > MAX_AUDIT_PAGES:
        raise ValueError(f"Cannibalization audit is limited to {MAX_AUDIT_PAGES} pages")

    normalized_pages = []
    seen_urls = set()
    for raw in pages:
        if not isinstance(raw, dict):
            raise ValueError("Each page entry must be an object")
        url = _clean_text(raw.get("url"), 2048)
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        title = _clean_text(raw.get("title"), 300)
        h1 = _clean_text(raw.get("h1"), 300)
        raw_queries = raw.get("queries") or []
        if not isinstance(raw_queries, list):
            raise ValueError("page.queries must be a list of strings")
        queries = {" ".join(_clean_text(q, 200).lower().split()) for q in raw_queries if _clean_text(q, 200)}
        impressions = _optional_nonnegative_number(raw.get("impressions"), "impressions")
        clicks = _optional_nonnegative_number(raw.get("clicks"), "clicks")
        links_in = _optional_nonnegative_number(raw.get("links_in"), "links_in")
        word_count = _optional_nonnegative_number(raw.get("word_count"), "word_count")

        _path, _segs, slug_tokens = _url_segments_and_tokens(url)
        tokens = slug_tokens | _text_tokens(title) | _text_tokens(h1)
        normalized_pages.append({
            "url": url,
            "title": title,
            "h1": h1,
            "queries": queries,
            "tokens": tokens,
            "impressions": impressions,
            "clicks": clicks,
            "links_in": links_in,
            "word_count": word_count,
        })

    def _strength(page: dict[str, Any]) -> tuple[float, float, float, float]:
        return (
            page["clicks"] if page["clicks"] is not None else -1.0,
            page["impressions"] if page["impressions"] is not None else -1.0,
            page["links_in"] if page["links_in"] is not None else -1.0,
            page["word_count"] if page["word_count"] is not None else -1.0,
        )

    overlaps = []
    for idx, left in enumerate(normalized_pages):
        for right in normalized_pages[idx + 1:]:
            shared_queries = sorted(left["queries"] & right["queries"])
            shared_tokens = sorted(left["tokens"] & right["tokens"])
            similarity = _jaccard(left["tokens"], right["tokens"])
            if not shared_queries and not (similarity >= 0.55 and len(shared_tokens) >= 2):
                continue

            reason = "shared_query" if shared_queries else "high_topic_overlap"
            stronger, weaker = (left, right) if _strength(left) >= _strength(right) else (right, left)
            weaker_zero_clicks = weaker["clicks"] is not None and weaker["clicks"] == 0
            weaker_thin = weaker["word_count"] is not None and weaker["word_count"] < 300
            stronger_has_signal = (stronger["clicks"] or 0) > 0 or (stronger["impressions"] or 0) > 0 or (stronger["links_in"] or 0) > 0

            if (weaker_zero_clicks or weaker_thin) and stronger_has_signal:
                recommended_action = "consolidate_301"
                action_note = f"Merge unique points into {stronger['url']} and 301-redirect {weaker['url']} after operator review."
            else:
                recommended_action = "differentiate_intent"
                action_note = "Both pages target overlapping intent; sharpen title/H1/angle or consolidate manually."

            overlaps.append({
                "urls": [left["url"], right["url"]],
                "primary_candidate": stronger["url"],
                "secondary_candidate": weaker["url"],
                "reason": reason,
                "shared_queries": shared_queries,
                "shared_tokens": shared_tokens,
                "similarity": round(similarity, 3),
                "recommended_action": recommended_action,
                "action_note": action_note,
                "automatic_mutation": False,
            })

    prune_candidates = []
    for page in normalized_pages:
        if (
            page["impressions"] is not None and page["impressions"] == 0
            and page["clicks"] is not None and page["clicks"] == 0
            and page["links_in"] is not None and page["links_in"] == 0
        ):
            prune_candidates.append({
                "url": page["url"],
                "recommended_action": "prune_no_value",
                "reason": "Measured 0 impressions, 0 clicks, and 0 inbound links; review for consolidation, noindex, or removal.",
                "automatic_mutation": False,
            })

    overlaps.sort(key=lambda item: (0 if item["reason"] == "shared_query" else 1, -item["similarity"], item["urls"]))
    return {
        "page_count": len(normalized_pages),
        "overlap_count": len(overlaps),
        "prune_candidate_count": len(prune_candidates),
        "overlaps": overlaps,
        "prune_candidates": prune_candidates,
        "provenance": "supplied_page_inventory_no_automatic_mutation",
    }
