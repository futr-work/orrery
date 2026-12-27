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
MAX_RETURNED_OVERLAPS = 200

_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "into",
    "is", "it", "of", "on", "or", "our", "that", "the", "this", "to", "with", "your",
    "how", "what", "why", "when", "where", "who", "guide", "tips", "best", "top",
})
_STRUCTURAL_SEGMENTS = frozenset({
    "blog", "blogs", "post", "posts", "article", "articles", "page", "pages",
    "category", "categories", "tag", "tags", "news", "index", "home", "www",
})
_LOCALE_PREFIXES = frozenset({"en", "us", "uk", "ca", "au"})
_SECRET_RE = re.compile(
    r"(?i)(?:password|api[_-]?key|secret|auth[_-]?token|cookie)\s*[:=]|(?<![a-z0-9_-])bearer\s+[a-z0-9._-]{12,}|(?<![a-z0-9_-])sk-[a-z0-9_-]{12,}"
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
    try:
        num = float(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"{field} must be a finite nonnegative number") from exc
    if not math.isfinite(num) or num < 0 or (max_value is not None and num > max_value):
        raise ValueError(f"{field} must be a finite nonnegative number" + (f" <= {max_value}" if max_value is not None else ""))
    return num


def _canonical_page_url(raw_url: str, url_normalizer=None) -> str:
    cleaned = _clean_text(raw_url, 2048)
    if not cleaned:
        raise ValueError("A public HTTP(S) URL is required")
    normalized = url_normalizer(cleaned) if url_normalizer else cleaned
    parsed = urllib.parse.urlsplit(normalized)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("URL must be public HTTP(S)")
    path = parsed.path.rstrip("/") or "/"
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, parsed.query, ""))


def recommend_route_decision(
    *,
    funnel_stage: str,
    relevance_score: int | None,
    serp_openness: str,
    leverage_type: str,
    existing_page_url: str = "",
    existing_domain_fit: bool | None = None,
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
    if existing_domain_fit is False:
        if funnel_stage == "bofu" and serp_openness in {"open", "mixed"} and relevance_score is not None and relevance_score >= 7:
            return "new_niche_site", "High-relevance BOFU demand outside current domain scope with viable SERP openness; candidate for #27 niche-site proposal."
        return "deprioritize", "Outside current domain scope without confirmed relevance (>=7), BOFU intent, and viable SERP openness for a new niche site."
    if funnel_stage == "bofu":
        if existing_domain_fit is True:
            return "new_page_existing_domain", "BOFU intent aligned with existing domain; default to a focused page on the existing site."
        return "new_page_existing_domain", "BOFU intent; confirm domain fit before building (defaulting to existing domain per #27)."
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

    raw_domain_fit = payload.get("existing_domain_fit", None)
    if raw_domain_fit is not None and not isinstance(raw_domain_fit, bool):
        raise ValueError("existing_domain_fit must be a boolean or omitted")
    existing_domain_fit: bool | None = raw_domain_fit

    raw_existing_url = _clean_text(payload.get("existing_page_url"), 2048)
    existing_page_url = _canonical_page_url(raw_existing_url, url_normalizer=url_normalizer) if raw_existing_url else ""

    search_volume = _optional_nonnegative_number(payload.get("search_volume"), "search_volume")
    difficulty = _optional_nonnegative_number(payload.get("difficulty"), "difficulty", max_value=100.0)
    source = _clean_text(payload.get("source"), 200)
    observed_at = _clean_text(payload.get("observed_at"), 10)
    notes = _clean_text(payload.get("notes"), 1000)

    has_provenance = bool(source and observed_at)
    present_status = "measured" if has_provenance else "recorded"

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
    if existing_domain_fit is None:
        unknown_metrics.append("existing_domain_fit")
    if search_volume is None:
        unknown_metrics.append("search_volume")
    if difficulty is None:
        unknown_metrics.append("difficulty")

    return {
        "keyword": keyword,
        "normalized_keyword": " ".join(keyword.lower().split()),
        "funnel_stage": funnel_stage,
        "relevance_score": relevance_score,
        "relevance_status": present_status if relevance_score is not None else "not_measured",
        "serp_openness": serp_openness,
        "serp_openness_status": present_status if serp_openness != "unknown" else "not_measured",
        "leverage_type": leverage_type,
        "conversion_type": conversion_type,
        "existing_domain_fit": existing_domain_fit,
        "existing_domain_fit_status": "recorded" if existing_domain_fit is not None else "not_measured",
        "existing_page_url": existing_page_url,
        "search_volume": search_volume,
        "search_volume_status": present_status if search_volume is not None else "not_measured",
        "difficulty": difficulty,
        "difficulty_status": present_status if difficulty is not None else "not_measured",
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
    if len(token) > 4 and token.endswith(("ches", "shes", "xes")):
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        return token[:-1]
    return token


def _tokenize_segment(segment: str) -> set[str]:
    parts = re.findall(r"[a-z0-9]+", segment.lower())
    tokens: set[str] = set()
    for idx, part in enumerate(parts):
        if not part:
            continue
        # Preserve trailing single-letter discriminator like "plan-a" even though "a" is a stopword
        if part in _STOPWORDS and not (part == "a" and idx == len(parts) - 1 and len(parts) > 1):
            continue
        tokens.add(_stem_token(part))
    return tokens


def _date_prefix_indices(segments: list[str]) -> set[int]:
    """Identify intermediate numeric date segments (/YYYY/, /YYYY/MM/, /YYYY/MM/DD/) without dropping ZIP/ID parents."""
    drop: set[int] = set()
    last_idx = len(segments) - 1
    i = 0
    while i < last_idx:
        seg = segments[i]
        if len(seg) == 4 and seg.isdigit() and 1900 <= int(seg) <= 2099:
            drop.add(i)
            if i + 1 < last_idx and segments[i + 1].isdigit() and 1 <= int(segments[i + 1]) <= 12:
                drop.add(i + 1)
                if i + 2 < last_idx and segments[i + 2].isdigit() and 1 <= int(segments[i + 2]) <= 31:
                    drop.add(i + 2)
                    i += 3
                    continue
                i += 2
                continue
        i += 1
    return drop


def _url_segments_and_tokens(url: str) -> tuple[str, list[str], set[str], set[str]]:
    parsed = urllib.parse.urlsplit(url.strip())
    path = urllib.parse.unquote(parsed.path or "/").strip("/")
    raw_segments = [
        re.sub(r"\.(?:html?|php|aspx?|jsp)$", "", seg, flags=re.IGNORECASE).lower()
        for seg in path.split("/") if seg
    ]
    date_indices = _date_prefix_indices(raw_segments)
    clean_segments = []
    all_tokens: set[str] = set()
    for idx, base in enumerate(raw_segments):
        if not base or base in _STRUCTURAL_SEGMENTS or idx in date_indices:
            continue
        if idx == 0 and len(raw_segments) > 1 and base in _LOCALE_PREFIXES:
            continue
        clean_segments.append(base)
        all_tokens |= _tokenize_segment(base)
    leaf_tokens = _tokenize_segment(clean_segments[-1]) if clean_segments else set()
    return path or "/", clean_segments, all_tokens, leaf_tokens


def _text_tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for part in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if not part or part in _STOPWORDS:
            continue
        tokens.add(_stem_token(part))
    return tokens


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def diff_competitor_sitemaps(
    own_urls: list[str],
    competitor_urls: list[str],
    *,
    url_normalizer=None,
) -> dict[str, Any]:
    """Compare supplied own URLs against competitor URLs to surface uncovered topic clusters."""
    if not isinstance(own_urls, list) or not isinstance(competitor_urls, list):
        raise ValueError("own_urls and competitor_urls must be lists of URL strings")
    if len(own_urls) > MAX_SITEMAP_URLS or len(competitor_urls) > MAX_SITEMAP_URLS:
        raise ValueError(f"URL lists are limited to {MAX_SITEMAP_URLS} entries each")

    own_index = []
    skipped_own = 0
    for raw in own_urls:
        url = _canonical_page_url(raw, url_normalizer=url_normalizer)
        path, segs, all_tokens, leaf_tokens = _url_segments_and_tokens(url)
        if not leaf_tokens:
            skipped_own += 1
            continue
        own_index.append({
            "url": url,
            "path": path,
            "slug": "/".join(segs),
            "parents": segs[:-1],
            "hub": segs[0] if len(segs) >= 2 else "root",
            "tokens": all_tokens,
            "leaf_tokens": leaf_tokens,
        })

    gaps = []
    partial_overlaps = []
    covered = []
    clusters: dict[str, list[dict[str, Any]]] = defaultdict(list)
    seen_comp = set()
    skipped_comp = 0

    for raw in competitor_urls:
        url = _canonical_page_url(raw, url_normalizer=url_normalizer)
        if url in seen_comp:
            continue
        seen_comp.add(url)
        path, segs, all_tokens, leaf_tokens = _url_segments_and_tokens(url)
        if not leaf_tokens:
            skipped_comp += 1
            continue
        slug = "/".join(segs)
        parents = segs[:-1]
        hub = segs[0] if len(segs) >= 2 else "root"

        best_score = 0.0
        best_own = None
        for own in own_index:
            if own["slug"] == slug:
                best_score = 1.0
                best_own = own["url"]
                break
            score = _jaccard(leaf_tokens, own["leaf_tokens"])
            # When non-structural parent segments differ, never mark as covered:
            # - both have differing parents (e.g. /locations/austin/plumbing vs /locations/dallas/plumbing,
            #   or /integrations/callrail vs /alternatives/callrail) -> cap at 0.45 (gap)
            # - one side is root-level and the other is nested (e.g. /plumbing vs /locations/austin/plumbing
            #   or /callrail vs /alternatives/callrail) -> cap at 0.65 (partial_overlap, never covered)
            if parents != own["parents"]:
                if parents and own["parents"]:
                    score = min(score, 0.45)
                else:
                    score = min(score, 0.65)
            if score > best_score:
                best_score = score
                best_own = own["url"]

        entry = {
            "url": url,
            "path": "/" + path.lstrip("/"),
            "hub": hub,
            "leaf_tokens": sorted(leaf_tokens),
            "tokens": sorted(all_tokens),
            "overlap_score": round(best_score, 3),
            "closest_own_url": best_own,
        }
        if best_score >= 0.8:
            covered.append(entry)
        elif best_score >= 0.55:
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
        "skipped_own_count": skipped_own,
        "skipped_competitor_count": skipped_comp,
        "gap_count": len(gaps),
        "partial_overlap_count": len(partial_overlaps),
        "covered_count": len(covered),
        "clusters": cluster_summary,
        "gaps": gaps,
        "partial_overlaps": partial_overlaps,
        "covered": covered,
        "provenance": "supplied_url_lists_no_network_fetch",
    }


def _merge_sum(a: float | None, b: float | None) -> float | None:
    if a is None:
        return b
    if b is None:
        return a
    return a + b


def _merge_max(a: float | None, b: float | None) -> float | None:
    if a is None:
        return b
    if b is None:
        return a
    return max(a, b)


def audit_cannibalization(pages: list[dict[str, Any]], *, url_normalizer=None) -> dict[str, Any]:
    """Detect keyword/topic cannibalization pairs and zero-value prune candidates (G11)."""
    if not isinstance(pages, list):
        raise ValueError("pages must be a list of page objects")
    if len(pages) > MAX_AUDIT_PAGES:
        raise ValueError(f"Cannibalization audit is limited to {MAX_AUDIT_PAGES} pages")

    merged: dict[str, dict[str, Any]] = {}
    for raw in pages:
        if not isinstance(raw, dict):
            raise ValueError("Each page entry must be an object")
        url = _canonical_page_url(raw.get("url") or "", url_normalizer=url_normalizer)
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

        _path, _segs, slug_tokens, _leaf = _url_segments_and_tokens(url)
        tokens = slug_tokens | _text_tokens(title) | _text_tokens(h1)

        if url in merged:
            existing = merged[url]
            existing["queries"] |= queries
            existing["tokens"] |= tokens
            if not existing["title"] and title:
                existing["title"] = title
            if not existing["h1"] and h1:
                existing["h1"] = h1
            existing["impressions"] = _merge_sum(existing["impressions"], impressions)
            existing["clicks"] = _merge_sum(existing["clicks"], clicks)
            existing["links_in"] = _merge_max(existing["links_in"], links_in)
            existing["word_count"] = _merge_max(existing["word_count"], word_count)
        else:
            merged[url] = {
                "url": url,
                "title": title,
                "h1": h1,
                "queries": queries,
                "tokens": tokens,
                "impressions": impressions,
                "clicks": clicks,
                "links_in": links_in,
                "word_count": word_count,
            }

    normalized_pages = [merged[u] for u in sorted(merged)]

    def _strength_key(page: dict[str, Any]) -> tuple[int, float, int, float, int, float, str]:
        return (
            1 if page["clicks"] is not None else 0,
            page["clicks"] or 0.0,
            1 if page["impressions"] is not None else 0,
            page["impressions"] or 0.0,
            1 if page["links_in"] is not None else 0,
            page["links_in"] or 0.0,
            # Tie-breaker: lexicographically earlier URL wins consistently regardless of input order
            "",
        )

    def _pick_primary(left: dict[str, Any], right: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        lk, rk = _strength_key(left), _strength_key(right)
        if lk != rk:
            return (left, right) if lk > rk else (right, left)
        return (left, right) if left["url"] <= right["url"] else (right, left)

    overlaps = []
    for idx, left in enumerate(normalized_pages):
        for right in normalized_pages[idx + 1:]:
            shared_queries = sorted(left["queries"] & right["queries"])
            shared_tokens = sorted(left["tokens"] & right["tokens"])
            similarity = _jaccard(left["tokens"], right["tokens"])
            if not shared_queries and not (similarity >= 0.55 and len(shared_tokens) >= 2):
                continue

            reason = "shared_query" if shared_queries else "high_topic_overlap"
            stronger, weaker = _pick_primary(left, right)
            both_clicks_measured = stronger["clicks"] is not None and weaker["clicks"] is not None

            if shared_queries and similarity >= 0.25 and both_clicks_measured and stronger["clicks"] > 0 and weaker["clicks"] == 0:
                recommended_action = "consolidate_301"
                thin_note = " (weaker page is also thin)" if (weaker["word_count"] is not None and weaker["word_count"] < 300) else ""
                action_note = f"Merge unique points into {stronger['url']} and 301-redirect {weaker['url']} after operator review{thin_note}."
            elif not both_clicks_measured:
                recommended_action = "insufficient_data"
                action_note = "Measure clicks/impressions in GSC for both URLs before consolidating or redirecting; review intent overlap manually."
            else:
                recommended_action = "differentiate_intent"
                action_note = "Both pages overlap in topic or both have measured clicks; sharpen title/H1/angle or confirm shared-query cannibalization manually."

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
    total_overlaps = len(overlaps)
    truncated = total_overlaps > MAX_RETURNED_OVERLAPS
    return {
        "page_count": len(normalized_pages),
        "overlap_count": min(total_overlaps, MAX_RETURNED_OVERLAPS),
        "total_overlap_count": total_overlaps,
        "truncated": truncated,
        "prune_candidate_count": len(prune_candidates),
        "overlaps": overlaps[:MAX_RETURNED_OVERLAPS],
        "prune_candidates": prune_candidates,
        "provenance": "supplied_page_inventory_no_automatic_mutation",
    }
