#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import orrery  # noqa: E402

STATE = {"version": "fixture-ui-v1"}


def fixture_ui_version() -> str:
    return STATE["version"]


def seed_project(store: orrery.MissionStore) -> dict[str, str]:
    project = store.create_project({"name": "Freshness Fixture", "brand": "FreshBrand", "domain": "freshness.example", "scenario": "local"})
    return {"project_id": project["id"]}


def install_fixture_routes(server):
    base_handler = server.RequestHandlerClass

    class FixtureHandler(base_handler):
        def do_GET(self):  # noqa: N802
            if self.path == "/__fixture/state":
                return self.json_response({"version": STATE["version"], "csrf_token": self.server.csrf_token})
            return super().do_GET()

        def do_POST(self):  # noqa: N802
            if self.path == "/__fixture/version":
                length = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                STATE["version"] = str(payload.get("version") or "fixture-ui-v2")
                return self.json_response({"version": STATE["version"]})
            if self.path == "/__fixture/rotate-csrf":
                self.server.csrf_token = secrets.token_urlsafe(32)
                return self.json_response({"csrf_token": self.server.csrf_token})
            return super().do_POST()

    server.RequestHandlerClass = FixtureHandler
    server.__class__.RequestHandlerClass = FixtureHandler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Orrery UI freshness fixture server.")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data-dir", required=True)
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir).expanduser()
    if not data_dir.is_absolute():
        parser.error("--data-dir must be absolute")
    orrery.ui_version = fixture_ui_version
    server = orrery.build_server(args.port, data_dir)
    seed = seed_project(server.store)
    install_fixture_routes(server)
    print(f"Orrery UI freshness fixture listening on http://127.0.0.1:{args.port} seed={seed}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
