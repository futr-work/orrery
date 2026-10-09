#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = Path("/Users/admin/orrery")
for candidate in (REPO_ROOT, ROOT):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

import orrery  # noqa: E402
from tests.test_growth_api import FakeNativeGrowthProvider, QUOTE_DOMAIN, completed_scan  # noqa: E402


def seed_fixture(store: orrery.MissionStore) -> dict[str, str]:
    project = store.create_project({"name": "QuoteOtter Growth Fixture", "brand": "QuoteOtter", "domain": QUOTE_DOMAIN, "scenario": "local"})
    scan, _ = store.create_site_scan({"url": f"https://{QUOTE_DOMAIN}/read/", "client_request_id": "growth-e2e-scan", "crawl_mode": "full"})
    store.update_site_scan(scan["id"], completed_scan(scan["url"]))
    return {"project_id": project["id"], "scan_id": scan["id"], "domain": QUOTE_DOMAIN}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Orrery with seeded growth-loop fixture data.")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data-dir", required=True)
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir).expanduser()
    if not data_dir.is_absolute():
        parser.error("--data-dir must be absolute")
    provider = FakeNativeGrowthProvider()
    try:
        server = orrery.build_server(args.port, data_dir, growth_provider=provider)
    except TypeError:
        server = orrery.build_server(args.port, data_dir, nvidia_provider=provider)
    seed = seed_fixture(server.store)
    print(f"Orrery growth fixture listening on http://127.0.0.1:{args.port} seed={seed}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
