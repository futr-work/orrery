"""Deterministic review proposals grounded in a saved public-HTML crawl.

No fetching, model calls, rendered interaction checks, or visibility inference.
Paragraph samples prove only the text that was captured, never whole-page sameness.
"""

from collections import Counter, defaultdict, deque
from hashlib import sha256
from heapq import nsmallest
import math
import re
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit


VERSION = "1.0"
MIN_FAMILY_PAGES = 10
MIN_PARAGRAPH_WORDS = 8
MIN_RECURRENCE = 0.8
EXAMPLE_LIMIT = 5
MAX_FINDINGS = 20
MAX_PLACEMENT_SOURCES = 200
STOPWORDS = {"the", "and", "for", "with", "your", "from", "this", "that", "guide", "www", "com"}
TOLERANCE = re.compile(
    r"\b(?:accurate|accuracy|precision|precise)\b"
    r"(?:\s+(?:to|of|is|a|tolerance|error|margin|has|measured|at|up))*\s*"
    r"(?:\bwithin\s+|\btolerance\s+(?:of\s+)?|±\s*)"
    r"\d+(?:\.\d+)?(?:\s*(?:[-–—]|to)\s*\d+(?:\.\d+)?)?\s*"
    r"(?:%|(?:arc[-\s]?)?(?:minutes?|seconds?|degrees?)\b|"
    r"(?:mm|cm|km|met(?:er|re)s?|inches|feet|milliseconds?|ppm)\b)", re.I
)


def _host(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except (TypeError, ValueError):
        return ""
    return host[4:] if host.startswith("www.") else host


def _key(url: str, base: str = "") -> str:
    """Keep distinct query routes and paths, irrespective of canonical metadata."""
    try:
        parts = urlsplit(urljoin(base, url))
        port = parts.port
    except (TypeError, ValueError):
        return ""
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return ""
    host = _host(parts.geturl())
    if port and not (parts.scheme == "http" and port == 80 or parts.scheme == "https" and port == 443):
        host += f":{port}"
    return urlunsplit((parts.scheme.lower(), host, parts.path.rstrip("/") or "/", parts.query, ""))


def _id(kind: str, *parts: str) -> str:
    return "review_" + sha256("\x1f".join((kind, *parts)).encode()).hexdigest()[:16]


def _evidence(page: dict[str, Any], field: str, observed: Any) -> dict[str, Any]:
    return {"page_id": str(page.get("id") or ""), "url": str(page.get("url") or ""), "field": field, "observed": observed}


def _finding(kind: str, identity: str, title: str, reason: str, action: str,
             verification: str, urls: list[str], evidence: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    return {"id": _id(kind, identity), "kind": kind, "severity": "medium", "priority": 2,
            "title": title, "reason": reason, "proposed_action": action,
            "verification_plan": verification, "affected_urls": urls, "evidence": evidence,
            "observation_status": "captured_html_review_proposal", **extra}


def _valid_link_capture(page: dict[str, Any]) -> bool:
    links = page.get("internal_links")
    count = page.get("internal_link_count")
    return (isinstance(links, list) and all(isinstance(url, str) and bool(_key(url, page["url"])) for url in links)
            and type(count) is int and count == len(links)
            and page.get("internal_links_truncated") is False)


def _navigation(scan: dict[str, Any], pages: list[dict[str, Any]], invalid_saved_urls: bool = False) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    by_key = {_key(page["url"]): page for page in pages}
    adjacency: dict[str, set[str]] = {key: set() for key in by_key}
    unknown = {"status": "unknown", "complete": False, "basis": "captured_html_links",
               "reason": "complete_link_capture_unavailable", "pages_evaluated": len(by_key),
               "reachable_pages": None, "unreachable_pages": None, "disconnected_components": None}
    if invalid_saved_urls:
        return {**unknown, "reason": "malformed_saved_url"}, []
    start = _key(str(scan.get("url") or ""))
    if not by_key or start not in by_key:
        return {**unknown, "reason": "crawl_start_not_in_saved_pages"}, []
    graph = scan.get("link_graph") or {}
    graph_pages = graph.get("pages")
    edges = graph.get("edges")
    complete_graph = (
        graph.get("complete") is True and graph.get("truncated") is False
        and isinstance(graph_pages, list) and isinstance(edges, list)
        and set(by_key).issubset({_key(str(page.get("url") or "")) for page in graph_pages if isinstance(page, dict)})
        and all(isinstance(edge, dict) and _key(str(edge.get("source_url") or ""))
                and _key(str(edge.get("destination_url") or "")) for edge in edges)
        and all(graph.get(name, len(edges)) == len(edges) for name in ("edge_count", "edge_total_count"))
        and not any(page.get("outlinks_truncated") is True or page.get("inlinks_truncated") is True
                    for page in graph_pages if isinstance(page, dict))
        and not any(page.get("internal_links_truncated") is True for page in pages)
    )
    if complete_graph:
        source = "persisted_link_graph"
        for edge in edges:
            source_key, destination = _key(edge["source_url"]), _key(edge["destination_url"])
            if source_key in adjacency and destination in by_key:
                adjacency[source_key].add(destination)
    elif ((scan.get("coverage") or {}).get("complete") is True
          and pages and all(_valid_link_capture(page) for page in pages)):
        source = "persisted_internal_links"
        for page in pages:
            source_key = _key(page["url"])
            adjacency[source_key].update(_key(url, page["url"]) for url in page["internal_links"]
                                         if _key(url, page["url"]) in by_key)
    else:
        return unknown, []

    reached = {start}
    queue = deque([start])
    while queue:
        for target in sorted(adjacency[queue.popleft()]):
            if target not in reached:
                reached.add(target)
                queue.append(target)
    disconnected = set(by_key) - reached
    # Weak components retain cycles as one disconnected cluster, not false orphans.
    neighbors = {key: set(targets) for key, targets in adjacency.items()}
    for source_key, targets in adjacency.items():
        for target in targets:
            neighbors[target].add(source_key)
    components: list[list[str]] = []
    pending = set(disconnected)
    while pending:
        seed = min(pending)
        component = {seed}
        pending.remove(seed)
        queue = deque([seed])
        while queue:
            for target in sorted(neighbors[queue.popleft()] & pending):
                pending.remove(target)
                component.add(target)
                queue.append(target)
        components.append(sorted(component))

    site_terms = set(re.findall(r"[a-z]+", _host(str(scan.get("url") or ""))))

    def topics(key: str) -> set[str]:
        page = by_key[key]
        text = urlsplit(page["url"]).path + " " + str(page.get("title") or "")
        return {word for word in re.findall(r"[a-z]+", text.lower())
                if len(word) > 2 and word not in STOPWORDS and word not in site_terms}

    topic_terms = {key: topics(key) for key in by_key}
    findings = []
    for component in components[:MAX_FINDINGS]:
        urls = [by_key[key]["url"] for key in component]
        destinations = component[:EXAMPLE_LIMIT]
        destination_terms = set().union(*(topic_terms[key] for key in destinations))
        sources = nsmallest(MAX_PLACEMENT_SOURCES, reached,
                            key=lambda key: (-len(topic_terms[key] & destination_terms), key))
        matches = [(len(topic_terms[source_key] & topic_terms[target]), source_key, target)
                   for source_key in sources for target in destinations]
        matches.sort(key=lambda item: (-item[0], item[1], item[2]))
        placements = []
        if matches and matches[0][0] > 0:
            _overlap, source_key, target = matches[0]
            placements.append({"source_url": by_key[source_key]["url"], "destination_url": by_key[target]["url"],
                               "topic_basis": sorted(topic_terms[source_key] & topic_terms[target]), "status": "placement_proposal"})
        evidence = [_evidence(by_key[start], "navigation_review", {"start_url": scan["url"], "source": source,
                       "graph_complete": True, "reachable_pages": len(reached), "unreachable_pages": len(disconnected)})]
        evidence.extend(_evidence(by_key[key], "captured_link_graph", {
            "reachable_from_crawl_start": False,
            "incoming_saved_page_urls": sorted(by_key[other]["url"] for other in by_key if key in adjacency[other]),
            "outgoing_saved_page_urls": sorted(by_key[other]["url"] for other in adjacency[key]),
        }) for key in component[:EXAMPLE_LIMIT])
        proposal = "Review a relevant link placement from a reachable page into this group, then confirm that readers can follow its internal links."
        if placements:
            proposal += f" Candidate for editorial review: {placements[0]['source_url']} to {placements[0]['destination_url']} (shared captured path/title terms)."
        findings.append(_finding("navigation_reachability", "|".join(component),
            "Review navigation into a disconnected captured page group",
            f"{len(component)} saved page(s) cannot be reached from {scan['url']} by following links within the complete captured HTML graph. Links within the group may exist. This observation does not establish Google indexing or rendered navigation behavior.",
            proposal, "Review the rendered source and destination, then re-crawl and confirm a captured path from the crawl start. Ranking and engine visibility require separate measurements.",
            urls, evidence, placements=placements, observation_status="supported_captured_graph_observation",
            placement_review_scope={"reachable_candidates_considered": len(sources),
                                   "destination_examples_considered": len(destinations),
                                   "source_limit": MAX_PLACEMENT_SOURCES, "destination_limit": EXAMPLE_LIMIT}))
    return {"status": "complete", "complete": True, "basis": source, "reason": None,
            "pages_evaluated": len(by_key), "reachable_pages": len(reached),
            "unreachable_pages": len(disconnected), "disconnected_components": len(components)}, findings


def _paragraphs(page: dict[str, Any], main_only: bool = False) -> list[str]:
    body = page.get("content_evidence") or {}
    if main_only and body.get("scope") != "main_or_article":
        return []
    samples = body.get("paragraphs")
    if not isinstance(samples, list):
        return []
    return [" ".join(item["excerpt"].split()) for item in samples
            if isinstance(item, dict) and isinstance(item.get("excerpt"), str)
            and (not main_only or item.get("scope", body.get("scope")) == "main_or_article")]


def _families(pages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for page in pages:
        parts = urlsplit(_key(page["url"]))
        parent = parts.path.rsplit("/", 1)[0] or "/"
        grouped[urlunsplit((parts.scheme, parts.netloc, parent, "", ""))].append(page)
    families, findings = [], []
    for parent, members in sorted(grouped.items()):
        if len(members) < MIN_FAMILY_PAGES:
            continue
        counts: Counter[str] = Counter()
        for page in members:
            counts.update({text for text in _paragraphs(page, main_only=True)
                           if len(re.findall(r"\b\w+\b", text)) >= MIN_PARAGRAPH_WORDS})
        threshold = math.ceil(len(members) * MIN_RECURRENCE)
        recurring = [{"excerpt": text, "page_count": count, "fraction": round(count / len(members), 4)}
                     for text, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])) if count >= threshold]
        if len(recurring) < 2:
            continue
        urls = [page["url"] for page in members]
        family = {"id": _id("template_family", parent), "parent_url": parent, "page_count": len(members),
                  "recurring_paragraph_count": len(recurring), "recurring_paragraphs": recurring[:EXAMPLE_LIMIT],
                  "example_urls": urls[:EXAMPLE_LIMIT], "basis": "repeated_captured_main_paragraphs",
                  "whole_body_similarity": "not_established"}
        families.append(family)
        if len(findings) >= MAX_FINDINGS:
            continue
        evidence = [_evidence(members[0], "repeated_captured_main_paragraphs", family)]
        evidence.extend(_evidence(page, "content_evidence.paragraphs", {
            "matching_excerpts": [item["excerpt"] for item in recurring[:EXAMPLE_LIMIT] if item["excerpt"] in _paragraphs(page, True)],
            "paragraphs_truncated": (page.get("content_evidence") or {}).get("paragraphs_truncated"),
        }) for page in members[:EXAMPLE_LIMIT])
        findings.append(_finding("repeated_supporting_copy", parent,
            "Review page-specific value across repeated-template family",
            f"{len(recurring)} captured main paragraphs of at least {MIN_PARAGRAPH_WORDS} words recur on at least {min(item['page_count'] for item in recurring)} of {len(members)} pages sharing this parent path (review threshold: {threshold} pages). This supports reviewing the repeated supporting copy; paragraph samples do not establish whole-body duplication or insufficient page value.",
            "Review the bounded examples for useful page-specific explanation and reader intent. Preserve unique quotations and other distinct content. Revise only where editorial review finds a useful improvement; do not add words to meet a length target.",
            "Inspect full page content and unique quotations in the rendered examples; after any edits, re-crawl and compare the captured supporting paragraphs. Measure reader or visibility outcomes separately.",
            urls, evidence, family_id=family["id"]))
    return families, findings


def _precision(pages: list[dict[str, Any]]) -> tuple[int, list[dict[str, Any]]]:
    findings = []
    count = 0
    for page in pages:
        body = page.get("content_evidence") or {}
        # An absent field is unknown, not proof of absent linked substantiation.
        if (body.get("coverage") != "full" or type(body.get("external_source_count")) is not int
                or body["external_source_count"] != 0 or body.get("external_sources_truncated") is not False
                or body.get("external_sources")):
            continue
        claims = [text for text in _paragraphs(page) if TOLERANCE.search(text)]
        if not claims:
            continue
        count += 1
        if len(findings) >= MAX_FINDINGS:
            continue
        evidence = [_evidence(page, "content_evidence.paragraphs", claim) for claim in claims[:EXAMPLE_LIMIT]]
        evidence.append(_evidence(page, "content_evidence.external_sources", {
            "count": 0, "truncated": False, "scope": body.get("scope"), "coverage": "full"}))
        findings.append(_finding("precision_substantiation", _key(page["url"]),
            "Review linked substantiation for a numeric precision claim",
            "A captured paragraph makes an explicit numeric accuracy or precision claim. Its captured content scope has zero external source links with complete source-link capture. That establishes absence of captured external links, not that the claim is false or unsupported elsewhere.",
            "Validate the quoted tolerance against the implementation, source methodology, and applicable conditions. Link suitable substantiation or qualify the claim where that review warrants it.",
            "Record the validation method and applicable limits, inspect any supporting material, then re-crawl to confirm the intended qualification or source link. A link alone does not validate the calculation.",
            [page["url"]], evidence))
    return count, findings


def review_scan(scan: dict[str, Any], domain: str = "") -> dict[str, Any]:
    """Review only saved facts; return stable, action-compatible editorial proposals."""
    scan = scan or {}
    domain_url = domain if "://" in domain else "https://" + domain if domain else str(scan.get("url") or "")
    domain_host = _host(domain_url)
    raw_pages = [page for page in scan.get("pages", []) if isinstance(page, dict) and isinstance(page.get("url"), str)]
    pages = sorted((page for page in raw_pages if _key(page["url"]) and (not domain_host or _host(page["url"]) == domain_host)),
                   key=lambda page: (page["url"], str(page.get("id") or "")))
    navigation, navigation_findings = _navigation(scan, pages, any(not _key(page["url"]) for page in raw_pages))
    families, template_findings = _families(pages)
    precision_count, precision_findings = _precision(pages)
    findings = sorted(navigation_findings + template_findings + precision_findings,
                      key=lambda finding: (finding["priority"], finding["kind"], finding["id"]))[:MAX_FINDINGS]
    navigation_count = navigation["disconnected_components"] or 0
    total_findings = navigation_count + len(families) + precision_count
    body_pages = sum(bool(_paragraphs(page)) for page in pages)
    return {"version": VERSION,
            "coverage": {
                "evidence_mode": "saved_public_html", "pages_evaluated": len(pages),
                "metadata": {"status": "available" if pages else "unknown", "pages": len(pages),
                             "scope": "saved_metadata_only; metadata checks remain in scan findings"},
                "navigation": navigation,
                "content_review": {"status": "captured_samples_available" if body_pages else "unknown",
                                   "pages_with_captured_paragraphs": body_pages, "whole_body_similarity": "not_established"},
                "rendered_functionality": "not_run", "indexing": "not_run", "engine_visibility": "not_run",
                "content_framing_tension": {"status": "not_run", "reason": "requires contextual semantic review; lexical matches do not establish a contradiction"},
            },
            "summary": {"pages_reviewed": len(pages), "finding_count": len(findings), "family_count": len(families),
                        "finding_total_count": total_findings, "findings_truncated": total_findings > len(findings),
                        "finding_limit": MAX_FINDINGS,
                        "navigation_groups": navigation_count, "repeated_template_families": len(families),
                        "precision_claim_pages": precision_count, "status": "review_proposals" if findings else "no_supported_proposals"},
            "findings": findings, "families": families}
