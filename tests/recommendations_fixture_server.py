#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import orrery  # noqa: E402
from tests.test_recommendations_api import QUOTE_DOMAIN, completed_scan, page_record  # noqa: E402


def seed_fixture(store: orrery.MissionStore) -> dict[str, str]:
    quote = store.create_project(
        {"name": "QuoteOtter Fixture", "brand": "QuoteOtter", "domain": QUOTE_DOMAIN, "scenario": "local"}
    )
    other = store.create_project(
        {"name": "Other Fixture", "brand": "OtherBrand", "domain": "otherbrand.example", "scenario": "local"}
    )
    evidence = [
        {
            "page_id": "local_quotes",
            "url": f"https://{QUOTE_DOMAIN}/read/local-service-quotes/",
            "field": "h1",
            "observed": "Compare Local Service Quotes by ZIP",
        }
    ]
    scan, _ = store.create_site_scan({"url": f"https://{QUOTE_DOMAIN}/read/", "client_request_id": "recommendations-fixture", "crawl_mode": "full"})
    store.update_site_scan(
        scan["id"],
        completed_scan(
            f"https://{QUOTE_DOMAIN}/read/",
            [
                page_record(
                    "local_quotes",
                    f"https://{QUOTE_DOMAIN}/read/local-service-quotes/",
                    "Compare Local Service Quotes by ZIP | QuoteOtter",
                    h1=["Compare Local Service Quotes by ZIP"],
                    field_text="QuoteOtter helps homeowners compare local service quotes by ZIP code before sharing contact details.",
                ),
                page_record(
                    "roofing",
                    f"https://{QUOTE_DOMAIN}/read/roofing-estimates/",
                    "Roofing Estimate Comparison Guide | QuoteOtter",
                    h1=["Roofing Estimate Comparison Guide"],
                    field_text="A guide to comparing roofing estimates, timelines and contractor fit.",
                ),
            ],
            findings=[
                {
                    "id": "finding_h1_quotes",
                    "category": "content",
                    "title": "Local quote comparison topic observed",
                    "severity": "info",
                    "status": "verified_observation",
                    "summary": "The scan captured a local service quote comparison page.",
                    "evidence": evidence,
                    "proposed_action": "Use this page topic as a real buyer investigation.",
                    "verification_plan": "Open the captured URL and compare the H1/title topic.",
                    "impact_status": "unmeasured",
                }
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
