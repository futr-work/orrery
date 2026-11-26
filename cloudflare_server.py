"""Container adapter for Orrery; the edge owns access and durable R2 checkpoints.

Every boot waits for an authenticated restore, including an explicit empty-state
restore on the first boot. Internal endpoints must never be forwarded publicly.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import tempfile
import threading
import urllib.parse
from typing import Any

from orrery import (
    DiscoveryService, GrowthService, Handler, MeasurementService, MissionRunner, MissionStore, NvidiaChatProvider,
    OpenAIResponsesProvider, OrreryHTTPServer, ProcessConfig, WorkerIntegrationService,
)


MAX_DATABASE_BYTES = 64 * 1024 * 1024
SQLITE_HEADER = b"SQLite format 3\x00"


def validate_origin(origin: str, *, allow_loopback_http: bool = False) -> str:
    parsed = urllib.parse.urlsplit(origin)
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError("ORRERY_PUBLIC_ORIGIN must be an exact HTTPS origin") from exc
    loopback = allow_loopback_http and parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    if (not parsed.hostname or parsed.scheme != "https" and not loopback
            or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment
            or origin != f"{parsed.scheme}://{parsed.netloc}" or any(c.isspace() for c in origin)):
        raise ValueError("ORRERY_PUBLIC_ORIGIN must be an exact HTTPS origin")
    return origin


def _check_integrity(conn: sqlite3.Connection) -> None:
    if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity validation failed")


def _prepare_state(data_dir: Path, *, empty: bool) -> MissionStore:
    # Reuse the existing migrations and recovery methods without constructor
    # seeding changing an imported database that intentionally has no projects.
    store = MissionStore.__new__(MissionStore)
    store.data_dir = data_dir
    store.db_path = data_dir / "orrery.sqlite3"
    store._lock = threading.RLock()
    store._init_db()
    growth = GrowthService(store)
    DiscoveryService(store)
    MeasurementService(store)
    WorkerIntegrationService(store, growth)
    if empty:
        store._seed_projects()
    store.recover_site_scans()
    with closing(store._connect()) as conn:
        active = [row[0] for row in conn.execute("SELECT id FROM missions WHERE status IN ('queued', 'running')")]
    for mission_id in active:
        store.finish_mission(mission_id, "failed", "server_restarted", "Mission interrupted by server restart; no work was resumed.")
    with closing(sqlite3.connect(store.db_path)) as conn:
        _check_integrity(conn)
    return store


class CloudflareHTTPServer(OrreryHTTPServer):
    def __init__(self, server_address, store: MissionStore, runner: MissionRunner,
                 config: ProcessConfig, *, cloud_token: str, public_origin: str,
                 allow_loopback_http: bool = False):
        if len(cloud_token) < 32 or not cloud_token.isascii() or any(c.isspace() for c in cloud_token):
            raise ValueError("ORRERY_CLOUD_TOKEN must contain at least 32 non-whitespace ASCII characters")
        public_origin = validate_origin(public_origin, allow_loopback_http=allow_loopback_http)
        self.cloud_token = cloud_token
        self.public_origin = public_origin
        self.ready = False
        self.boot_id = secrets.token_urlsafe(24)
        super().__init__(server_address, CloudflareHandler, store, runner, config)
        self.measurement.max_db_bytes = MAX_DATABASE_BYTES
        port = self.server_address[1]
        self.allowed_hosts.add(urllib.parse.urlsplit(public_origin).netloc)
        self.allowed_hosts.add(f"container:{port}")
        self.allowed_origins.add(public_origin)

    def restore(self, body: bytes, *, empty: bool = False, digest: str | None = None) -> None:
        with self.store._lock:
            if self.ready:
                raise FileExistsError("restore already completed")
            if len(body) > MAX_DATABASE_BYTES:
                raise ValueError("SQLite snapshot exceeds size limit")
            if digest is not None and (not re.fullmatch(r"[a-fA-F0-9]{64}", digest)
                    or not hmac.compare_digest(hashlib.sha256(body).hexdigest(), digest.lower())):
                raise ValueError("SQLite snapshot checksum mismatch")
            if (not body and not empty) or (body and empty):
                raise ValueError("empty state requires an explicit zero-length restore")
            if body and not body.startswith(SQLITE_HEADER):
                raise ValueError("invalid SQLite snapshot")
            with tempfile.TemporaryDirectory(prefix="orrery-restore-", dir=self.store.data_dir) as directory:
                data_dir = Path(directory)
                candidate_path = data_dir / "orrery.sqlite3"
                if body:
                    candidate_path.write_bytes(body)
                    with closing(sqlite3.connect(candidate_path)) as source:
                        _check_integrity(source)
                candidate = _prepare_state(data_dir, empty=empty)
                # Migrations and recovery complete before the live database is
                # replaced, so malformed imports cannot open the readiness gate.
                with closing(candidate._connect()) as source, closing(self.store._connect()) as target:
                    tables = [row[0] for row in target.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
                    for table in tables:
                        quoted = '"' + table.replace('"', '""') + '"'
                        expected = {row[1] for row in target.execute(f"PRAGMA table_info({quoted})")}
                        actual = {row[1] for row in source.execute(f"PRAGMA table_info({quoted})")}
                        if not expected <= actual:
                            raise ValueError("SQLite snapshot schema is incompatible")
                    source.backup(target)
                self.store._init_db()
                self.growth._init_db()
                self.workers._init_db()
                with closing(sqlite3.connect(self.store.db_path)) as conn:
                    _check_integrity(conn)
                self.ready = True

    def checkpoint(self) -> bytes:
        with self.store._lock:
            if not self.ready:
                raise RuntimeError("restore required")
            with tempfile.TemporaryDirectory(prefix="orrery-checkpoint-", dir=self.store.data_dir) as directory:
                path = Path(directory) / "checkpoint.sqlite3"
                with closing(self.store._connect()) as source, closing(sqlite3.connect(path)) as target:
                    source.backup(target)
                    _check_integrity(target)
                if path.stat().st_size > MAX_DATABASE_BYTES:
                    raise RuntimeError("SQLite checkpoint exceeds size limit")
                return path.read_bytes()

    def active_jobs(self) -> int:
        with self.store._lock, closing(self.store._connect()) as conn:
            return sum(conn.execute(f"SELECT COUNT(*) FROM {table} WHERE status IN ('queued', 'running')").fetchone()[0]
                       for table in ("missions", "site_scans"))

    def server_close(self) -> None:
        super().server_close()
        self.runner._executor.shutdown(wait=False, cancel_futures=True)


class CloudflareHandler(Handler):
    server: CloudflareHTTPServer

    def do_OPTIONS(self) -> None:
        self.handle_request("OPTIONS")

    def handle_request(self, method: str) -> None:
        self._measurement_phase: str | None = None
        self._measurement_stage_token: str = ""
        path = urllib.parse.urlsplit(self.path).path.rstrip("/") or "/"
        if not self._host_allowed():
            self.json_error(403, "foreign host rejected")
            return
        if path == "/__cloud" or path.startswith("/__cloud/"):
            token = self.headers.get("X-Orrery-Cloud-Token", "").encode("utf-8")
            if not hmac.compare_digest(token, self.server.cloud_token.encode("ascii")):
                self.json_error(403, "internal authentication required")
                return
            try:
                self.connection.settimeout(10)
                self._cloud_request(method, path)
            except FileExistsError:
                self.json_error(409, "restore already completed")
            except (ValueError, sqlite3.Error):
                self.json_error(400, "invalid SQLite restore")
            except RuntimeError:
                self.json_error(503, "checkpoint unavailable")
            except (TimeoutError, socket.timeout):
                self.close_connection = True
                self.json_error(408, "request timed out")
            except Exception:
                self.json_error(500, "internal operation failed")
            return
        if not self.server.ready:
            self.json_error(503, "restore required")
            return
        raw_phase = self.headers.get("X-Orrery-Measurement-Phase")
        raw_stage_token = self.headers.get("X-Orrery-Stage-Token")
        if raw_phase is not None or raw_stage_token is not None:
            token = self.headers.get("X-Orrery-Cloud-Token", "").encode("utf-8")
            if not hmac.compare_digest(token, self.server.cloud_token.encode("ascii")):
                self.json_error(403, "internal authentication required")
                return
            if path != "/api/measurement/import" or method != "POST":
                self.json_error(400, "invalid measurement import phase")
                return
            phase = (raw_phase or "").strip().lower()
            if phase not in {"stage", "publish"}:
                self.json_error(400, "invalid measurement import phase")
                return
            self._measurement_phase = phase
            self._measurement_stage_token = (raw_stage_token or "").strip()
        if method == "POST" and path == "/api/measurement/import" and self.server.measurement.authority == "pod":
            if self._measurement_phase not in {"stage", "publish"}:
                self.json_error(403, "hosted measurement import requires two-phase durable staging")
                return
        if method == "OPTIONS":
            if self.headers.get("Origin") and self.headers["Origin"] not in self.server.allowed_origins:
                self.json_error(403, "foreign origin rejected")
                return
            super().do_OPTIONS()
            return
        super().handle_request(method)

    def _cloud_request(self, method: str, path: str) -> None:
        if method == "GET" and path == "/__cloud/health":
            self.json_response({"ready": self.server.ready, "boot_id": self.server.boot_id})
        elif method == "GET" and path == "/__cloud/status":
            self.json_response({"ready": self.server.ready,
                                "active_jobs": self.server.active_jobs() if self.server.ready else 0})
        elif method == "POST" and path == "/__cloud/restore":
            if self.server.ready:
                raise FileExistsError("restore already completed")
            lengths = self.headers.get_all("Content-Length", [])
            if self.headers.get("Transfer-Encoding") or len(lengths) != 1 or not re.fullmatch(r"[0-9]+", lengths[0]):
                self.close_connection = True
                raise ValueError("invalid Content-Length")
            length = int(lengths[0])
            if length > MAX_DATABASE_BYTES:
                self.close_connection = True
                self.json_error(413, "SQLite snapshot exceeds size limit")
                return
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError("incomplete restore")
            self.server.restore(body, empty=self.headers.get("X-Orrery-Empty-State") == "1",
                                digest=self.headers.get("X-Orrery-DB-SHA256"))
            self.json_response({"ready": True, "boot_id": self.server.boot_id})
        elif method == "GET" and path == "/__cloud/checkpoint":
            body = self.server.checkpoint()
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.sqlite3")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Orrery-DB-SHA256", hashlib.sha256(body).hexdigest())
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        else:
            self.json_error(404, "internal endpoint not found")

    def json_response(self, data: Any, status: int = 200, *, extra_headers: dict[str, str] | None = None) -> None:
        if isinstance(data, dict) and isinstance(data.get("capabilities"), dict):
            data = {**data, "capabilities": {**data["capabilities"], "local_only": False, "hosting": "cloudflare"}}
        super().json_response(data, status, extra_headers=extra_headers)


def build_server(port: int, data_dir: Path, *, cloud_token: str | None = None,
                 public_origin: str | None = None, allow_loopback_http: bool = False) -> CloudflareHTTPServer:
    if not data_dir.is_absolute():
        raise ValueError("ORRERY_DATA_DIR must be an absolute path")
    token = cloud_token if cloud_token is not None else os.environ.get("ORRERY_CLOUD_TOKEN", "")
    origin = public_origin if public_origin is not None else os.environ.get("ORRERY_PUBLIC_ORIGIN", "")
    # Validate required configuration before creating any database or listener.
    if len(token) < 32 or not token.isascii() or any(c.isspace() for c in token):
        raise ValueError("ORRERY_CLOUD_TOKEN must contain at least 32 non-whitespace ASCII characters")
    validate_origin(origin, allow_loopback_http=allow_loopback_http)
    config = ProcessConfig()
    store = MissionStore(data_dir)
    runner = MissionRunner(store, OpenAIResponsesProvider(config.get_openai_api_key),
                           nvidia_provider=NvidiaChatProvider(config.get_nvidia_api_key))
    return CloudflareHTTPServer(("0.0.0.0", port), store, runner, config,
                                cloud_token=token, public_origin=origin,
                                allow_loopback_http=allow_loopback_http)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Orrery in a Cloudflare container.")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--data-dir", default=os.environ.get("ORRERY_DATA_DIR"))
    args = parser.parse_args(argv)
    if not args.data_dir:
        parser.error("ORRERY_DATA_DIR or --data-dir is required")
    try:
        server = build_server(args.port, Path(args.data_dir))
    except ValueError as exc:
        parser.error(str(exc))
    print(f"Orrery container listening on port {server.server_port}; restore required", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
