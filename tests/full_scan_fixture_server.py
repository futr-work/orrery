#!/usr/bin/env python3
"""Controlled full-crawl Orrery server for browser E2E tests.

This keeps the real Orrery HTTP API, SQLite store, SiteScanManager, and
SiteScanner. Only the scanner transport is replaced with deterministic public
HTML/sitemap fixtures for example.com URLs.
"""
from __future__ import annotations

import argparse
import sys
import urllib.parse
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import orrery  # noqa: E402
import sitescan  # noqa: E402

TOTAL_PAGES = 130
LINK_ONLY_PAGES = 20


def page_url(index: int) -> str:
    return f"https://example.com/read/page-{index:03d}/"


def linked_url(index: int) -> str:
    return f"https://example.com/read/linked-{index:03d}/"


def xml_urlset(urls: list[str]) -> str:
    body = "".join(f"<url><loc>{url}</loc></url>" for url in urls)
    return f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>'


def xml_index(urls: list[str]) -> str:
    body = "".join(f"<sitemap><loc>{url}</loc></sitemap>" for url in urls)
    return f'<?xml version="1.0" encoding="UTF-8"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</sitemapindex>'


def html_page(url: str, title: str, links: list[str] | None = None) -> str:
    anchors = "".join(f'<a href="{href}">Related page</a>' for href in links or [])
    return f"""
<!doctype html>
<html lang="en">
  <head>
    <title>{title} | Example Full Crawl</title>
    <meta name="description" content="Generated full crawl fixture page for Orrery." />
    <link rel="canonical" href="{url}" />
  </head>
  <body>
    <main>
      <h1>{title}</h1>
      <h2>Fixture evidence</h2>
      <p>Example Full Crawl publishes enough public HTML pages to verify full-site discovery, storage and export behavior.</p>
      {anchors}
    </main>
  </body>
</html>
"""


def fixture_document(url: str, *, timeout_seconds: float | None = None, max_redirects: int = 0, on_request=None, **_: Any) -> dict[str, Any]:
    del timeout_seconds, max_redirects
    normalized = sitescan.normalize_scan_url(url)
    if on_request is not None:
        on_request(normalized)
    parsed = urllib.parse.urlparse(normalized)
    path = parsed.path or "/"

    if parsed.hostname not in {"example.com", "www.example.com"}:
        raise RuntimeError("fixture only serves public example.com URLs")

    if path == "/robots.txt":
        text = "User-agent: *\nAllow: /\nSitemap: https://example.com/sitemap-index.xml\n"
        return {"url": normalized, "status_code": 200, "content_type": "text/plain", "text": text, "html": text}

    if path == "/sitemap-index.xml":
        text = xml_index([
            "https://example.com/sitemap-a.xml",
            "https://example.com/nested-sitemap-index.xml",
            "https://example.com/cyclic-sitemap-index.xml",
        ])
        return {"url": normalized, "status_code": 200, "content_type": "application/xml", "text": text, "html": text}

    if path == "/nested-sitemap-index.xml":
        text = xml_index([
            "https://example.com/sitemap-b.xml",
            "https://example.com/sitemap-c.xml",
        ])
        return {"url": normalized, "status_code": 200, "content_type": "application/xml", "text": text, "html": text}

    if path == "/cyclic-sitemap-index.xml":
        text = xml_index(["https://example.com/sitemap-index.xml"])
        return {"url": normalized, "status_code": 200, "content_type": "application/xml", "text": text, "html": text}

    if path == "/sitemap-a.xml":
        urls = ["https://example.com/read/", "https://example.com/read/link-hub/"] + [page_url(index) for index in range(1, 51)]
        text = xml_urlset(urls)
        return {"url": normalized, "status_code": 200, "content_type": "application/xml", "text": text, "html": text}

    if path == "/sitemap-b.xml":
        text = xml_urlset([page_url(index) for index in range(51, 101)])
        return {"url": normalized, "status_code": 200, "content_type": "application/xml", "text": text, "html": text}

    if path == "/sitemap-c.xml":
        text = xml_urlset([page_url(index) for index in range(101, TOTAL_PAGES + 1)])
        return {"url": normalized, "status_code": 200, "content_type": "application/xml", "text": text, "html": text}

    if path == "/read/fail-one/":
        raise RuntimeError("controlled fixture page failure")

    if path in {"/", "/read/"}:
        links = ["/read/link-hub/", page_url(1), page_url(2)]
        html = html_page(normalized, "Example Full Crawl", links)
        return {"url": normalized, "status_code": 200, "content_type": "text/html", "html": html}

    if path == "/read/link-hub/":
        links = [linked_url(index) for index in range(1, LINK_ONLY_PAGES + 1)]
        html = html_page(normalized, "Example Link Hub", links)
        return {"url": normalized, "status_code": 200, "content_type": "text/html", "html": html}

    for index in range(1, TOTAL_PAGES + 1):
        if path == urllib.parse.urlparse(page_url(index)).path:
            html = html_page(normalized, f"Fixture Sitemap Page {index}")
            return {"url": normalized, "status_code": 200, "content_type": "text/html", "html": html}

    for index in range(1, LINK_ONLY_PAGES + 1):
        if path == urllib.parse.urlparse(linked_url(index)).path:
            html = html_page(normalized, f"Fixture Linked Page {index}")
            return {"url": normalized, "status_code": 200, "content_type": "text/html", "html": html}

    return {"url": normalized, "status_code": 404, "content_type": "text/html", "html": html_page(normalized, "Not Found")}


def build_fixture_server(port: int, data_dir: Path) -> orrery.OrreryHTTPServer:
    server = orrery.build_server(port, data_dir)
    server.scan_runner.close()
    scanner = sitescan.SiteScanner(fetcher=fixture_document)
    server.scan_runner = orrery.SiteScanManager(server.store, scanner=scanner)
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Orrery with generated full-crawl fixture transport.")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data-dir", required=True)
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir).expanduser()
    if not data_dir.is_absolute():
        parser.error("--data-dir must be absolute")
    server = build_fixture_server(args.port, data_dir)
    print(f"Orrery fixture backend listening on http://127.0.0.1:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
