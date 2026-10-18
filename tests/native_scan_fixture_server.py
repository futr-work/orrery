#!/usr/bin/env python3
"""Serve saved synthetic crawl records for native Orrery browser verification."""
from __future__ import annotations

import argparse
import copy
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import orrery  # noqa: E402
import sitescan  # noqa: E402

DAILY_COUNT = 12
UNSAFE_QUOTE = '<img src=x onerror="window.__nativeXss=true">'
REPEATED = [
    "Each daily observation includes a consistent explanation of the method and applicable limitations.",
    "Readers should preserve unique quotations while reviewing the supporting explanation for this particular date.",
]


def page(host: str, route: str, title: str, paragraphs: list[str], links: list[str]) -> dict:
    url = f"https://{host}{route}"
    if len(" ".join(paragraphs).split()) < 25:
        paragraphs = [*paragraphs, f"{title} includes a bounded explanation of its subject, the purpose of the saved links, and the limits of this synthetic HTML observation."]
    text = " ".join(paragraphs)
    return {
        "id": "page_" + hashlib.sha256(url.encode()).hexdigest()[:12],
        "url": url, "status_code": 200, "collected_at": "2026-10-18T12:00:00Z",
        "title": title, "meta_description": title + " captured synthetic content.",
        "canonical": url, "meta_robots": "index,follow", "h1": [title],
        "h2": ["Method and limits"], "schema_types": ["Article"], "jsonld_errors": [],
        "word_count": len(text.split()), "content_hash": hashlib.sha256(text.encode()).hexdigest(),
        "text_excerpt": text, "content_type": "text/html", "raw_html_only": True,
        "internal_links": links, "internal_link_count": len(links), "internal_links_truncated": False,
        "content_evidence": {
            "scope": "main_or_article", "coverage": "full", "word_count": len(text.split()),
            "paragraph_count": len(paragraphs), "paragraphs_truncated": False,
            "paragraphs": [{"section": "Method and limits", "excerpt": item, "scope": "main_or_article"} for item in paragraphs],
            "sections": [{"heading": "Method and limits"}], "table_count": 0,
            "list_item_count": 0, "external_sources": [], "external_source_count": 0,
            "external_sources_truncated": False,
        },
    }


def saved_scan(host: str, *, partial: bool = False) -> dict:
    root = f"https://{host}/"
    daily = [f"https://{host}/daily/2026-10-{day:02d}/" for day in range(1, DAILY_COUNT + 1)]
    hub = f"https://{host}/guides/"
    calculator = f"https://{host}/calculator/"
    isolated = [f"https://{host}/guides/disconnected-{key}/" for key in ("alpha", "beta")]
    pages = [
        page(host, "/", "Native Review Home", ["Readers can follow the astronomy guide hub and the daily observations from this homepage."], [hub, calculator, *daily]),
        page(host, "/guides/", "Astronomy Guides Hub", ["The reachable guide hub links readers to each dated observation and its local explanation."], [root, *daily]),
        page(host, "/calculator/", "Astronomy Calculator", [f"The calculator is accurate to within 1-2 arc-minutes. {UNSAFE_QUOTE} Validate the numerical tolerance against its implementation and relevant conditions."], [root]),
        page(host, "/guides/disconnected-alpha/", "Astronomy Observation Alpha", ["This saved guide points to its companion but has no path from the captured homepage."], [isolated[1]]),
        page(host, "/guides/disconnected-beta/", "Astronomy Observation Beta", ["This companion guide closes a two-page cycle outside the captured homepage navigation paths."], [isolated[0]]),
    ]
    for day, url in enumerate(daily, 1):
        pages.append(page(host, url.split(host, 1)[1], f"Daily Observation October {day}", [*REPEATED, f"Unique quotation for day {day}: the evening observation describes its own distinct position and local conditions."], [root, hub]))
    return {
        "status": "partial" if partial else "completed", "completed_at": "2026-10-18T12:00:00Z",
        "crawl_mode": "full", "progress": {"pages_scanned": len(pages), "requests": len(pages), "elapsed_seconds": 0.1},
        "coverage": {"complete": not partial, "discovered": len(pages) + int(partial), "checked": len(pages),
                     "remaining": int(partial), "failed": 0, "blocked": 0, "skipped": 0,
                     "sitemaps_checked": 1, "discovery_limited": partial,
                     "pending_urls": [root + "pending/"] if partial else [], "failed_urls": [], "blocked_urls": [], "skipped_urls": []},
        "pages": pages, "findings": [], "buyer_questions": [], "resources": [], "roles": [],
        "warnings": ["Synthetic crawl stopped at its request limit; captured graph completeness is unknown."] if partial else [],
        "stopping_reason": "max_requests" if partial else "completed", "error": None,
        "project_hint": {"brand": "Native Review Fixture", "domain": host, "scenario": "software"},
    }


class FixtureHandler(orrery.Handler):
    def route_get(self, path, parsed):
        if path == "/__fixture/state":
            records = [self.server.store.get_site_scan(item["id"]) for item in self.server.store.list_site_scans()]
            self.json_response({"scan_count": len(records), "scans": records,
                                "network_fetch_attempts": self.server.fixture_fetch_attempts,
                                "complete_id": self.server.fixture_complete_id, "partial_id": self.server.fixture_partial_id})
            return
        return super().route_get(path, parsed)


def build_fixture_server(port: int, data_dir: Path):
    server = orrery.build_server(port, data_dir)
    server.RequestHandlerClass = FixtureHandler
    server.fixture_fetch_attempts = []

    def deny_fetch(url, **kwargs):
        server.fixture_fetch_attempts.append(url)
        raise AssertionError("Native saved-scan review must never fetch a page")

    server.scan_runner.close()
    server.scan_runner = orrery.SiteScanManager(server.store, scanner=sitescan.SiteScanner(fetcher=deny_fetch))
    for host, partial in [("partial.native-review.example", True), ("native-review.example", False)]:
        scan, _ = server.store.create_site_scan({"url": f"https://{host}/", "client_request_id": "native-saved-fixture", "crawl_mode": "full"})
        server.store.update_site_scan(scan["id"], copy.deepcopy(saved_scan(host, partial=partial)))
        setattr(server, "fixture_partial_id" if partial else "fixture_complete_id", scan["id"])
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    if not args.data_dir.is_absolute():
        parser.error("--data-dir must be absolute")
    server = build_fixture_server(args.port, args.data_dir)
    print("Native saved-scan fixture ready; public transport forbidden", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
