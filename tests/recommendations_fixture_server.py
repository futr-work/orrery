#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import orrery  # noqa: E402
from tests.test_recommendations_api import QUOTE_DOMAIN, completed_scan, page_record, rich_page_record  # noqa: E402


def seed_fixture(store: orrery.MissionStore) -> dict[str, str]:
    quote = store.create_project(
        {"name": "QuoteOtter Fixture", "brand": "QuoteOtter", "domain": QUOTE_DOMAIN, "scenario": "local"}
    )
    other = store.create_project(
        {"name": "Other Fixture", "brand": "OtherBrand", "domain": "otherbrand.example", "scenario": "local"}
    )
    local_url = f"https://{QUOTE_DOMAIN}/read/local-service-quotes/"
    roofing_url = f"https://{QUOTE_DOMAIN}/read/roofing-estimates/"
    scan, _ = store.create_site_scan({"url": f"https://{QUOTE_DOMAIN}/read/", "client_request_id": "recommendations-fixture", "crawl_mode": "full"})
    store.update_site_scan(
        scan["id"],
        completed_scan(
            f"https://{QUOTE_DOMAIN}/read/",
            [
                rich_page_record(
                    "local_quotes",
                    local_url,
                    "Quote Comparison Guide | QuoteOtter",
                    "Compare Local Service Quotes by ZIP",
                    """
                    <h1>Compare Local Service Quotes by ZIP</h1>
                    <p>Compare local service quote options before sharing contact details.</p>
                    """,
                    canonical=f"https://{QUOTE_DOMAIN}/",
                    meta="Compare local service quotes by ZIP code before requesting help.",
                ),
                rich_page_record(
                    "roofing",
                    roofing_url,
                    "Quote Comparison Guide | QuoteOtter",
                    "Roofing Estimate Comparison Guide",
                    """
                    <h1>Roofing Estimate Comparison Guide</h1>
                    <p>Compare roofing estimates by scope, materials, warranty, insurance and timeline before calling contractors.</p>
                    <ul><li>Scope of work</li><li>Material grade</li><li>Warranty length</li><li>Start date</li></ul>
                    <table><tr><th>Criterion</th><th>What to verify</th></tr><tr><td>Warranty</td><td>Labor and manufacturer terms</td></tr></table>
                    <p>Confirm licensing with the <a href="https://licensing.example/roofing">state licensing board</a>.</p>
                    """,
                    meta="Compare roofing estimate terms, timelines and contractor fit.",
                ),
            ],
            suffix="5",
        ),
    )
    return {"quote_project_id": quote["id"], "other_project_id": other["id"], "scan_id": scan["id"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Orrery with seeded recommendation fixture data.")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data-dir", required=True)
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir).expanduser()
    if not data_dir.is_absolute():
        parser.error("--data-dir must be absolute")
    server = orrery.build_server(args.port, data_dir)
    seed = seed_fixture(server.store)
    print(f"Orrery recommendations fixture listening on http://127.0.0.1:{args.port} seed={seed}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
