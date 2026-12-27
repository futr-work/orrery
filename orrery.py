from __future__ import annotations

import argparse
import base64
import binascii
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import json
import hashlib
import math
import mimetypes
import os
import re
import secrets
import socket
import sqlite3
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from providers import MODEL_NAME, OpenAIResponsesProvider, url_matches_domain
from nvidia import NVIDIA_MODEL_NAME, NvidiaChatProvider
from swarm import MissionRunner, iso_now, new_id
from sitescan import SiteScanner, compare_scans, normalize_scan_url, normalize_scan_limits
from growth import GrowthService
from measurement import (
    AccountsPodAuthError,
    AccountsPodUnavailableError,
    MeasurementPodAuthError,
    MeasurementService,
    MeasurementUnavailableError,
)
from discovery import DiscoveryService, query_catalog
from worker_integration import WorkerIntegrationService


MAX_JSON_BODY_BYTES = 65_536
MAX_TEXT_FIELD_BYTES = 12_000
MAX_SCAN_RECORD_BYTES = 50 * 1024 * 1024
ALLOWED_SCENARIOS = {"software", "product", "local"}
ALLOWED_MODES = {"sandbox", "live", "nvidia"}
ACTIVE_STATUSES = {"queued", "running"}


def ui_version() -> str:
    public = Path(__file__).resolve().parent / "public"
    digest = hashlib.sha256()
    for name in ("index.html", "app.js", "style.css", "growth.js"):
        target = public / name
        if target.exists():
            digest.update(target.read_bytes())
    return digest.hexdigest()[:16]


def clamp_number(value: Any, default: float, minimum: float, maximum: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    if not math.isfinite(number):
        raise ValueError("numeric budget values must be finite")
    return max(minimum, min(maximum, number))


def clean_text(value: Any, limit: int = MAX_TEXT_FIELD_BYTES) -> str:
    if value is None:
        return ""
    text = str(value).replace("\x00", "").strip()
    encoded = text.encode("utf-8")[:limit]
    return encoded.decode("utf-8", errors="ignore").strip()


def json_loads(value: str | None, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return fallback


def json_list(value: str | None) -> list[Any]:
    loaded = json_loads(value, [])
    return loaded if isinstance(loaded, list) else []


def json_dict(value: str | None) -> dict[str, Any]:
    loaded = json_loads(value, {})
    return loaded if isinstance(loaded, dict) else {}


def parse_utc(value: str | None) -> datetime:
    if not value:
        raise ValueError("missing timestamp")
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return fallback


class ProcessConfig:
    def __init__(self) -> None:
        self._openai_api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        self._nvidia_api_key = os.environ.get("NVIDIA_API_KEY", "").strip()

    def set_nvidia_api_key(self, key: str) -> bool:
        self._nvidia_api_key = key.strip()
        return bool(self._nvidia_api_key)

    def get_nvidia_api_key(self) -> str:
        return self._nvidia_api_key

    def nvidia_configured(self) -> bool:
        return bool(self._nvidia_api_key)

    def set_openai_api_key(self, key: str) -> bool:
        self._openai_api_key = key.strip()
        return bool(self._openai_api_key)

    def get_openai_api_key(self) -> str:
        return self._openai_api_key

    def openai_configured(self) -> bool:
        return bool(self._openai_api_key)


class MissionStore:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "orrery.sqlite3"
        self._lock = threading.RLock()
        self._init_db()
        self._seed_projects()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    brand TEXT NOT NULL,
                    domain TEXT NOT NULL,
                    scenario TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS missions (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    client_request_id TEXT NOT NULL,
                    intent TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    project_json TEXT,
                    stopping_reason TEXT,
                    error TEXT,
                    budget_json TEXT NOT NULL,
                    decision_json TEXT,
                    forge_json TEXT,
                    tasks_json TEXT NOT NULL,
                    events_json TEXT NOT NULL,
                    answers_json TEXT NOT NULL,
                    sources_json TEXT NOT NULL,
                    findings_json TEXT NOT NULL,
                    UNIQUE(project_id, client_request_id)
                )
                """
            )
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(missions)")}
            if "project_json" not in columns:
                conn.execute("ALTER TABLE missions ADD COLUMN project_json TEXT")
            conn.execute("""CREATE TABLE IF NOT EXISTS site_scans (
                id TEXT PRIMARY KEY, url TEXT NOT NULL, client_request_id TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, status TEXT NOT NULL,
                data_json TEXT NOT NULL, UNIQUE(url, client_request_id)
            )""")

    def create_site_scan(self, payload: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        if not isinstance(payload, dict):
            raise ValueError("scan payload must be a JSON object")
        url = normalize_scan_url(clean_text(payload.get("url"), 2048))
        limits = normalize_scan_limits(payload)
        request_id = clean_text(payload.get("client_request_id"), 180) or new_id("scanreq")
        now = iso_now()
        scan = {
            "id": new_id("scan"), "url": url, "status": "queued",
            "created_at": now, "updated_at": now, "completed_at": None,
            "collection_mode": "public-html", "limits": limits,
            "crawl_mode": limits["crawl_mode"],
            "coverage": {
                "complete": False, "discovered": 0, "checked": 0,
                "remaining": 0, "failed": 0, "blocked": 0, "skipped": 0,
                "sitemaps_checked": 0, "pending_urls": [], "failed_urls": [],
                "blocked_urls": [], "skipped_urls": [], "discovery_limited": False,
            },
            "progress": {"pages_scanned": 0, "requests": 0, "elapsed_seconds": 0},
            "pages": [], "findings": [], "buyer_questions": [], "resources": [],
            "roles": [], "warnings": [], "project_hint": None,
            "stopping_reason": None, "error": None, "changes": None,
        }
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("SELECT data_json FROM site_scans WHERE url = ? AND client_request_id = ?", (url, request_id)).fetchone()
            if existing:
                return json_dict(existing["data_json"]), False
            conn.execute("INSERT INTO site_scans VALUES (?, ?, ?, ?, ?, ?, ?)", (scan["id"], url, request_id, now, now, "queued", json.dumps(scan)))
        return scan, True

    def get_site_scan(self, scan_id: str) -> dict[str, Any]:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT data_json FROM site_scans WHERE id = ?", (scan_id,)).fetchone()
        if not row:
            raise KeyError("site scan not found")
        return json_dict(row["data_json"])

    def list_site_scans(self, url: str | None = None) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            if url:
                rows = conn.execute("SELECT data_json FROM site_scans WHERE url = ? ORDER BY created_at DESC, rowid DESC LIMIT 20", (normalize_scan_url(url),)).fetchall()
            else:
                rows = conn.execute("SELECT data_json FROM site_scans ORDER BY created_at DESC, rowid DESC LIMIT 20").fetchall()
        return [json_dict(row["data_json"]) for row in rows]

    def get_project_recommendations(self, project_id: str) -> dict[str, Any]:
        from recommendations import build_scan_recommendations

        project = self.get_project(project_id)
        return build_scan_recommendations(self.latest_project_scan(project_id), project)

    def latest_project_scan(self, project_id: str, require_pages: bool = False) -> dict[str, Any] | None:
        project = self.get_project(project_id)

        def site_identity(value: str) -> tuple[str, int | None]:
            try:
                parsed = urllib.parse.urlparse(value if "://" in value else "https://" + value)
                host = (parsed.hostname or "").lower().rstrip(".").removeprefix("www.")
                port = parsed.port
                return host, None if port in {None, 80, 443} else port
            except ValueError:
                return "", None

        expected = site_identity(project["domain"])
        with closing(self._connect()) as conn:
            for row in conn.execute("SELECT id, url FROM site_scans ORDER BY created_at DESC, rowid DESC"):
                if site_identity(row["url"]) == expected:
                    scan = self.get_site_scan(row["id"])
                    if not require_pages or (scan["status"] in {"completed", "partial"} and scan.get("pages")):
                        return scan
        return None

    def update_site_scan(self, scan_id: str, values: dict[str, Any]) -> dict[str, Any]:
        allowed = {"status", "completed_at", "progress", "pages", "findings", "buyer_questions", "resources", "roles", "warnings", "project_hint", "stopping_reason", "error", "changes", "coverage", "crawl_mode"}
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT data_json FROM site_scans WHERE id = ?", (scan_id,)).fetchone()
            if not row:
                raise KeyError("site scan not found")
            scan = json_dict(row["data_json"])
            if scan["status"] == "cancelled" and isinstance(values.get("progress"), dict):
                accounted = values["progress"]
                prior = scan["progress"]
                prior["requests"] = max(prior["requests"], int(accounted.get("requests", prior["requests"])))
                prior["elapsed_seconds"] = max(prior["elapsed_seconds"], float(accounted.get("elapsed_seconds", prior["elapsed_seconds"])))
                scan["updated_at"] = iso_now()
                conn.execute("UPDATE site_scans SET data_json = ?, updated_at = ? WHERE id = ?", (json.dumps(scan, allow_nan=False), scan["updated_at"], scan_id))
                return scan
            if scan["status"] in {"completed", "partial", "cancelled", "failed"}:
                return scan
            scan.update({key: value for key, value in values.items() if key in allowed})
            if scan["status"] not in {"queued", "running", "completed", "partial", "cancelled", "failed"}:
                raise ValueError("invalid scan status")
            scan["updated_at"] = iso_now()
            if scan["status"] in {"completed", "partial", "cancelled", "failed"}:
                scan["completed_at"] = scan.get("completed_at") or iso_now()
            encoded = json.dumps(scan, allow_nan=False)
            if len(encoded.encode("utf-8")) > MAX_SCAN_RECORD_BYTES:
                raise ValueError("scan record exceeds size limit")
            conn.execute("UPDATE site_scans SET data_json = ?, status = ?, updated_at = ? WHERE id = ?", (encoded, scan["status"], scan["updated_at"], scan_id))
        return scan

    def cancel_site_scan(self, scan_id: str) -> dict[str, Any]:
        return self.update_site_scan(scan_id, {"status": "cancelled", "stopping_reason": "cancelled"})

    def recover_site_scans(self) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute("SELECT id, data_json FROM site_scans WHERE status IN ('queued','running')").fetchall()
            for row in rows:
                scan = json_dict(row["data_json"])
                scan.update(status="partial", stopping_reason="server_restarted", completed_at=iso_now(), updated_at=iso_now())
                scan.setdefault("warnings", []).append("This scan was interrupted by a server restart. Run a new scan to collect fresh evidence.")
                conn.execute("UPDATE site_scans SET status = 'partial', data_json = ?, updated_at = ? WHERE id = ?", (json.dumps(scan), scan["updated_at"], row["id"]))

    def _seed_projects(self) -> None:
        with closing(self._connect()) as conn:
            count = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
            if count:
                return
            for name, brand, domain, scenario in [
                ("Northstar Ledger Demo", "Northstar Ledger", "northstarledger.example", "software"),
                ("Cascadia Packworks Demo", "Cascadia Packworks", "cascadiapackworks.example", "product"),
                ("Arroyo Cycle Studio Demo", "Arroyo Cycle Studio", "arroyocyclestudio.example", "local"),
            ]:
                now = iso_now()
                conn.execute(
                    "INSERT INTO projects (id, name, brand, domain, scenario, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (new_id("proj"), name, brand, domain, scenario, now),
                )

    def list_projects(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY created_at ASC").fetchall()
        return [dict(row) for row in rows]

    def _project_values(self, payload: dict[str, Any]) -> dict[str, str]:
        if not isinstance(payload, dict):
            raise ValueError("project payload must be a JSON object")
        name = clean_text(payload.get("name"), 180)
        brand = clean_text(payload.get("brand"), 180)
        domain = clean_text(payload.get("domain"), 250).lower()
        scenario = clean_text(payload.get("scenario"), 40)
        if not name or not brand or not domain:
            raise ValueError("name, brand, and domain are required")
        if scenario not in ALLOWED_SCENARIOS:
            raise ValueError("scenario must be software, product, or local")
        parsed = urllib.parse.urlparse(domain if "://" in domain else "https://" + domain)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("domain must be a hostname or website URL")
        if parsed.username or parsed.password:
            raise ValueError("website must not contain sign-in information")
        host = parsed.hostname.lower().rstrip(".")
        if not re.fullmatch(r"[a-z0-9.-]+", host):
            raise ValueError("domain must be a hostname")
        domain = host + (f":{parsed.port}" if parsed.port else "")
        return {"name": name, "brand": brand, "domain": domain, "scenario": scenario}

    @staticmethod
    def _project_identity(project: dict[str, Any]) -> tuple[str, str]:
        domain = project["domain"].lower().rstrip(".")
        if domain.startswith("www."):
            domain = domain[4:]
        return project["brand"].strip().casefold(), domain

    def create_project(self, payload: dict[str, Any]) -> dict[str, Any]:
        values = self._project_values(payload)
        project = {
            "id": new_id("proj"),
            **values,
            "created_at": iso_now(),
        }
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = [dict(row) for row in conn.execute("SELECT * FROM projects ORDER BY created_at ASC")]
            matches = [item for item in existing if self._project_identity(item) == self._project_identity(project)]
            if matches:
                same_type = next((item for item in matches if item["scenario"] == project["scenario"]), None)
                if same_type:
                    return same_type
                raise ValueError(f"{matches[0]['brand']} is already saved for this website. Select the saved brand and click Edit selected brand to change its business type.")
            conn.execute(
                "INSERT INTO projects (id, name, brand, domain, scenario, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    project["id"],
                    project["name"],
                    project["brand"],
                    project["domain"],
                    project["scenario"],
                    project["created_at"],
                ),
            )
        return project

    def update_project(self, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("project payload must be a JSON object")
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not row:
                raise KeyError("project not found")
            before = dict(row)
            project = {**before, **self._project_values({**before, **payload})}
            if self._project_identity(before) != self._project_identity(project):
                others = [dict(item) for item in conn.execute("SELECT * FROM projects WHERE id != ?", (project_id,))]
                if any(self._project_identity(item) == self._project_identity(project) for item in others):
                    raise ValueError("This brand and website already belong to another saved project.")
            conn.execute("UPDATE missions SET project_json = ? WHERE project_id = ? AND project_json IS NULL", (json.dumps(before), project_id))
            conn.execute("UPDATE projects SET name = ?, brand = ?, domain = ?, scenario = ? WHERE id = ?", (project["name"], project["brand"], project["domain"], project["scenario"], project_id))
        return project

    def get_project(self, project_id: str) -> dict[str, Any]:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not row:
            raise KeyError("project not found")
        return dict(row)

    def list_project_missions(self, project_id: str) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM missions WHERE project_id = ? ORDER BY created_at DESC",
                (project_id,),
            ).fetchall()
        return [self._mission_from_row(row) for row in rows]

    def create_mission(self, payload: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        with self._lock:
            return self._create_mission(payload)

    def _create_mission(self, payload: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        project_id = clean_text(payload.get("project_id"), 80)
        project = self.get_project(project_id)
        intent = clean_text(payload.get("intent"), 6000)
        mode = clean_text(payload.get("mode") or "sandbox", 20)
        client_request_id = clean_text(payload.get("client_request_id"), 180)
        if not intent:
            raise ValueError("intent is required")
        if mode not in ALLOWED_MODES:
            raise ValueError("mode must be sandbox, live or nvidia")
        if not client_request_id:
            raise ValueError("client_request_id is required for deduplication")
        # Deduplication precedes snapshot admission: old requests remain replayable.
        try:
            return self.get_mission_by_request(project_id, client_request_id), False
        except KeyError:
            pass
        frozen_sources = []
        source_scan = None
        if mode == "nvidia":
            if len(intent.encode("utf-8")) > 1500:
                raise ValueError("NVIDIA question must be at most 1500 UTF-8 bytes")
            source_scan = self.latest_project_scan(project_id, require_pages=True)
            if not source_scan:
                raise ValueError("Scan this brand before NVIDIA analysis; no captured website evidence is available")
            frozen_sources = captured_scan_sources(source_scan, project, intent)
            if not frozen_sources:
                raise ValueError("NVIDIA analysis needs successful captured public HTML pages")
        budget = {
            "max_calls": int(clamp_number(payload.get("max_calls"), 8, 0, 16)),
            "calls": 0,
            "max_seconds": int(clamp_number(payload.get("max_seconds"), 120, 5, 300)),
            "elapsed_seconds": 0.0,
            "max_cost_usd": round(clamp_number(payload.get("max_cost_usd"), 0.50, 0.0, 2.0), 4),
            "reserved_usd": 0.0,
            "estimated_usd": 0.0,
            "billed_usd": None,
            "estimate_note": "reserved_usd and estimated_usd are conservative local controls; billed_usd is null because provider billing is not fetched or guaranteed by this MVP",
        }
        if mode == "nvidia":
            budget.update({"source_scan_id": source_scan["id"], "evidence_mode": "captured-source-api", "provider_model": NVIDIA_MODEL_NAME,
                           "estimate_note": "NVIDIA prototype endpoint: local estimated charge is zero; actual billing/quota is unverified. Call and time caps remain enforced."})
        mission = {
            "id": new_id("mis"),
            "project_id": project_id,
            "project_snapshot": project,
            "intent": intent,
            "mode": mode,
            "status": "queued",
            "created_at": iso_now(),
            "updated_at": iso_now(),
            "stopping_reason": None,
            "error": None,
            "tasks": [],
            "events": [],
            "answers": [],
            "sources": frozen_sources,
            "findings": [],
            "budget": budget,
            "decision": None,
            "forge": None,
        }
        if mode == "nvidia":
            mission["source_scan_id"] = source_scan["id"]
            mission["evidence_mode"] = "captured-source-api"
        try:
            with closing(self._connect()) as conn:
                conn.execute(
                    """
                    INSERT INTO missions (
                        id, project_id, client_request_id, intent, mode, status, created_at,
                        updated_at, stopping_reason, error, budget_json, decision_json,
                        forge_json, tasks_json, events_json, answers_json, sources_json,
                        findings_json, project_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        mission["id"],
                        project_id,
                        client_request_id,
                        intent,
                        mode,
                        "queued",
                        mission["created_at"],
                        mission["updated_at"],
                        None,
                        None,
                        json.dumps(budget),
                        None,
                        None,
                        "[]",
                        "[]",
                        "[]",
                        json.dumps(frozen_sources),
                        "[]",
                        json.dumps(project),
                    ),
                )
            return mission, True
        except sqlite3.IntegrityError:
            return self.get_mission_by_request(project_id, client_request_id), False

    def get_mission_by_request(self, project_id: str, client_request_id: str) -> dict[str, Any]:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM missions WHERE project_id = ? AND client_request_id = ?",
                (project_id, client_request_id),
            ).fetchone()
        if not row:
            raise KeyError("mission not found")
        return self._mission_from_row(row)

    def get_mission(self, mission_id: str) -> dict[str, Any]:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM missions WHERE id = ?", (mission_id,)).fetchone()
        if not row:
            raise KeyError("mission not found")
        return self._mission_from_row(row)

    def _mission_from_row(self, row: sqlite3.Row) -> dict[str, Any]:
        mission = {
            "id": row["id"],
            "project_id": row["project_id"],
            "project_snapshot": json_loads(row["project_json"], None),
            "intent": row["intent"],
            "mode": row["mode"],
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "stopping_reason": row["stopping_reason"],
            "error": row["error"],
            "tasks": json_list(row["tasks_json"]),
            "events": json_list(row["events_json"]),
            "answers": json_list(row["answers_json"]),
            "sources": json_list(row["sources_json"]),
            "findings": json_list(row["findings_json"]),
            "budget": json_dict(row["budget_json"]),
            "decision": json_loads(row["decision_json"], None),
            "forge": json_loads(row["forge_json"], None),
        }
        if mission["mode"] == "nvidia":
            mission["source_scan_id"] = mission["budget"].get("source_scan_id")
            mission["evidence_mode"] = "captured-source-api"
            mission["quality_report"] = mission["budget"].get("quality_report")
        return self._reinterpret_source_kinds(mission)

    def _reinterpret_source_kinds(self, mission: dict[str, Any]) -> dict[str, Any]:
        try:
            project = mission.get("project_snapshot") or self.get_project(mission["project_id"])
        except Exception:
            return mission
        sources = mission.get("sources")
        if not isinstance(sources, list):
            mission["sources"] = []
            return mission
        for source in sources:
            if not isinstance(source, dict):
                continue
            original_kind = source.get("publisher_kind") or source.get("kind")
            if "publisher_kind" not in source and original_kind:
                source["publisher_kind"] = original_kind
            if "raw_original_text" not in source and source.get("text"):
                source["raw_original_text"] = source["text"]
            if url_matches_domain(source.get("url", ""), project.get("domain", "")):
                source["kind"] = "owned"
            elif original_kind == "owned":
                source["kind"] = "competitor"
        return mission

    def _update_json_field(self, mission_id: str, field: str, value: Any) -> None:
        if field not in {
            "budget_json",
            "decision_json",
            "forge_json",
            "tasks_json",
            "events_json",
            "answers_json",
            "sources_json",
            "findings_json",
        }:
            raise ValueError("invalid JSON field")
        with self._lock:
            with closing(self._connect()) as conn:
                conn.execute(
                    f"UPDATE missions SET {field} = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(value), iso_now(), mission_id),
                )

    def set_quality_report(self, mission_id: str, report: dict[str, Any]) -> None:
        with self._lock:
            budget = self.get_mission(mission_id)["budget"]
            budget["quality_report"] = report
            self._update_json_field(mission_id, "budget_json", budget)

    def _append_json_list(self, mission_id: str, field: str, item: dict[str, Any]) -> str:
        with self._lock:
            mission = self.get_mission(mission_id)
            key = field.replace("_json", "")
            values = mission[key]
            values.append(item)
            self._update_json_field(mission_id, field, values)
            return item["id"]

    def mark_running(self, mission_id: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE missions SET status = 'running', updated_at = ? WHERE id = ? AND status = 'queued'",
                (iso_now(), mission_id),
            )

    def finish_mission(self, mission_id: str, status: str, stopping_reason: str, error: str | None) -> None:
        with self._lock:
            mission = self.get_mission(mission_id)
            if mission["status"] == "cancelled" and status != "cancelled":
                return
            budget = mission["budget"]
            budget["elapsed_seconds"] = round(self.active_elapsed_seconds(mission), 3)
            budget.pop("active_segment_started_at", None)
            tasks = mission["tasks"]
            terminal_task_status = "cancelled" if status in {"cancelled", "partial", "budget_exceeded"} else "failed"
            if status == "completed":
                terminal_task_status = "completed"
            for task in tasks:
                if task.get("status") in {"queued", "running"}:
                    task["status"] = terminal_task_status
                    task["completed_at"] = iso_now()
                    task["result"] = task.get("result") or f"Mission ended: {stopping_reason}"
            with closing(self._connect()) as conn:
                conn.execute(
                    """
                    UPDATE missions
                    SET status = ?, stopping_reason = ?, error = ?, budget_json = ?,
                        tasks_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (status, stopping_reason, error, json.dumps(budget), json.dumps(tasks), iso_now(), mission_id),
                )

    def reserve_budget(self, mission_id: str, calls: int, reserved_usd: float, elapsed_seconds: float) -> None:
        with self._lock:
            mission = self.get_mission(mission_id)
            budget = mission["budget"]
            budget["calls"] = int(budget.get("calls", 0)) + calls
            budget["reserved_usd"] = round(float(budget.get("reserved_usd", 0.0)) + reserved_usd, 6)
            budget["elapsed_seconds"] = round(elapsed_seconds, 3)
            self._update_json_field(mission_id, "budget_json", budget)

    def elapsed_seconds(self, mission: dict[str, Any]) -> float:
        return self.active_elapsed_seconds(mission)

    def active_elapsed_seconds(self, mission: dict[str, Any]) -> float:
        budget = mission.get("budget") or {}
        stored = float(budget.get("elapsed_seconds") or 0.0)
        if mission.get("status") in ACTIVE_STATUSES:
            try:
                created = parse_utc(mission["created_at"])
                return max(stored, max(0.0, (datetime.now(timezone.utc) - created).total_seconds()))
            except (KeyError, TypeError, ValueError):
                return stored
        try:
            started = parse_utc(budget.get("active_segment_started_at"))
            return stored + max(0.0, (datetime.now(timezone.utc) - started).total_seconds())
        except (TypeError, ValueError):
            return stored

    def remaining_seconds(self, mission_id: str, ceiling: float) -> float:
        mission = self.get_mission(mission_id)
        budget = mission.get("budget") or {}
        remaining = float(budget.get("max_seconds", 0.0)) - self.active_elapsed_seconds(mission)
        return max(0.1, min(float(ceiling), remaining))

    def complete_active_segment(self, mission_id: str) -> None:
        with self._lock:
            mission = self.get_mission(mission_id)
            budget = mission["budget"]
            budget["elapsed_seconds"] = round(self.active_elapsed_seconds(mission), 3)
            budget.pop("active_segment_started_at", None)
            self._update_json_field(mission_id, "budget_json", budget)

    def wall_elapsed_seconds(self, mission: dict[str, Any]) -> float:
        try:
            created = parse_utc(mission["created_at"])
            return max(0.0, (datetime.now(timezone.utc) - created).total_seconds())
        except (KeyError, TypeError, ValueError):
            return float((mission.get("budget") or {}).get("elapsed_seconds") or 0.0)

    def reserve_budget_if_available(
        self,
        mission_id: str,
        calls: int,
        reserved_usd: float,
        allowed_statuses: set[str],
    ) -> tuple[bool, str]:
        with self._lock:
            mission = self.get_mission(mission_id)
            if mission["status"] not in allowed_statuses:
                return False, "mission_not_admitting_work"
            budget = mission["budget"]
            elapsed = self.active_elapsed_seconds(mission)
            if elapsed >= float(budget.get("max_seconds", 0)):
                return False, "time_limit"
            if int(budget.get("calls", 0)) + calls > int(budget.get("max_calls", 0)):
                return False, "call_limit"
            if round(float(budget.get("reserved_usd", 0.0)) + reserved_usd, 6) > float(budget.get("max_cost_usd", 0.0)):
                return False, "cost_reservation_limit"
            budget["calls"] = int(budget.get("calls", 0)) + calls
            budget["reserved_usd"] = round(float(budget.get("reserved_usd", 0.0)) + reserved_usd, 6)
            budget["elapsed_seconds"] = round(elapsed, 3)
            if mission["status"] not in ACTIVE_STATUSES and not budget.get("active_segment_started_at"):
                budget["active_segment_started_at"] = iso_now()
            self._update_json_field(mission_id, "budget_json", budget)
            return True, "reserved"

    def add_estimated_cost(self, mission_id: str, estimated_usd: float) -> None:
        with self._lock:
            mission = self.get_mission(mission_id)
            budget = mission["budget"]
            budget["estimated_usd"] = round(float(budget.get("estimated_usd", 0.0)) + estimated_usd, 6)
            budget["billed_usd"] = None
            self._update_json_field(mission_id, "budget_json", budget)

    def add_task(self, mission_id: str, role: str, title: str, trigger: str) -> str:
        task = {
            "id": new_id("task"),
            "role": role,
            "title": title,
            "status": "running",
            "trigger": trigger,
            "result": "",
            "started_at": iso_now(),
        }
        return self._append_json_list(mission_id, "tasks_json", task)

    def _update_task(self, mission_id: str, task_id: str, status: str, result: str) -> None:
        mission = self.get_mission(mission_id)
        for task in mission["tasks"]:
            if task["id"] == task_id:
                task["status"] = status
                task["result"] = clean_text(result, 2000)
                task["completed_at"] = iso_now()
                break
        self._update_json_field(mission_id, "tasks_json", mission["tasks"])

    def complete_task(self, mission_id: str, task_id: str, result: str) -> None:
        self._update_task(mission_id, task_id, "completed", result)

    def fail_task(self, mission_id: str, task_id: str, result: str) -> None:
        self._update_task(mission_id, task_id, "failed", result)

    def add_event(self, mission_id: str, role: str, message: str, kind: str) -> str:
        event = {
            "id": new_id("evt"),
            "timestamp": iso_now(),
            "role": role,
            "message": clean_text(message, 1200),
            "kind": kind,
        }
        return self._append_json_list(mission_id, "events_json", event)

    def add_answer(self, mission_id: str, answer: dict[str, Any]) -> str:
        public_answer = {k: v for k, v in answer.items() if not k.startswith("_") and k != "estimated_usd"}
        return self._append_json_list(mission_id, "answers_json", public_answer)

    def add_source(self, mission_id: str, source: dict[str, Any]) -> str:
        source = dict(source)
        source["text"] = clean_text(source.get("text", ""), 1400)
        return self._append_json_list(mission_id, "sources_json", source)

    def add_finding(self, mission_id: str, finding: dict[str, Any]) -> str:
        return self._append_json_list(mission_id, "findings_json", finding)

    def set_decision(self, mission_id: str, status: str, note: str) -> dict[str, Any]:
        if status not in {"accepted", "rejected", "deferred"}:
            raise ValueError("status must be accepted, rejected, or deferred")
        decision = {"status": status, "note": clean_text(note, 2000), "recorded_at": iso_now()}
        self._update_json_field(mission_id, "decision_json", decision)
        self.add_event(mission_id, "Coordinator", f"Decision recorded: {status}", "decision")
        return self.get_mission(mission_id)

    def set_forge(self, mission_id: str, forge: dict[str, Any]) -> None:
        self._update_json_field(mission_id, "forge_json", forge)

    def cancel_mission(self, mission_id: str) -> dict[str, Any]:
        with self._lock:
            mission = self.get_mission(mission_id)
            if mission["status"] in {"completed", "failed", "budget_exceeded", "cancelled"}:
                return mission
            for task in mission["tasks"]:
                if task["status"] in {"queued", "running"}:
                    task["status"] = "cancelled"
                    task["completed_at"] = iso_now()
                    task["result"] = task.get("result") or "Cancelled before further dispatch."
            self._update_json_field(mission_id, "tasks_json", mission["tasks"])
            self.add_event(mission_id, "Coordinator", "Cancellation requested; no new work will be dispatched.", "state")
            with closing(self._connect()) as conn:
                conn.execute(
                    "UPDATE missions SET status = 'cancelled', stopping_reason = 'cancelled', updated_at = ? WHERE id = ?",
                    (iso_now(), mission_id),
                )
            return self.get_mission(mission_id)


class SiteScanManager:
    def __init__(self, store: MissionStore, scanner=None) -> None:  # type: ignore[no-untyped-def]
        self.store = store
        self.scanner = scanner or SiteScanner()
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="orrery-site-scan")
        self._futures = {}
        self._lock = threading.RLock()
        self._closed = False
        store.recover_site_scans()

    def dispatch(self, scan_id: str) -> None:
        with self._lock:
            self._futures = {key: future for key, future in self._futures.items() if not future.done()}
            if scan_id in self._futures:
                return
            if self._closed or len(self._futures) >= 8:
                self.store.update_site_scan(scan_id, {"status": "failed", "error": "Too many active scans. Wait for one to finish.", "stopping_reason": "capacity_limit"})
                raise ValueError("Too many active scans. Wait for one to finish.")
            self._futures[scan_id] = self._executor.submit(self._run, scan_id)

    def _run(self, scan_id: str) -> None:
        try:
            scan = self.store.get_site_scan(scan_id)
            if scan["status"] != "queued":
                return
            baseline = next((item for item in self.store.list_site_scans(scan["url"]) if item["id"] != scan_id and item["status"] in {"completed", "partial"} and item.get("pages")), None)
            self.store.update_site_scan(scan_id, {"status": "running"})
            result = self.scanner.scan(
                scan["url"], scan["limits"],
                update=lambda partial: self.store.update_site_scan(scan_id, {key: value for key, value in partial.items() if key not in {"status", "completed_at", "changes"}}),
                cancelled=lambda: self._closed or self.store.get_site_scan(scan_id)["status"] == "cancelled",
            )
            if baseline:
                result["changes"] = compare_scans(baseline, result)
            self.store.update_site_scan(scan_id, result)
        except Exception as exc:
            retained = self.store.get_site_scan(scan_id)
            storage_limit = isinstance(exc, ValueError) and str(exc) == "scan record exceeds size limit"
            self.store.update_site_scan(scan_id, {
                "status": "partial" if retained.get("pages") else "failed",
                "stopping_reason": "storage_limit" if storage_limit else "scan_failed",
                "error": "Report reached the local storage limit; recorded coverage is incomplete." if storage_limit else "Site scan failed: " + exc.__class__.__name__,
            })

    def close(self) -> None:
        with self._lock:
            self._closed = True
            for scan_id in self._futures:
                self.store.cancel_site_scan(scan_id)
            self._executor.shutdown(wait=False, cancel_futures=True)


class OrreryHTTPServer(ThreadingHTTPServer):
    def __init__(self, server_address, RequestHandlerClass, store: MissionStore, runner: MissionRunner, config: ProcessConfig, scan_runner=None):  # type: ignore[no-untyped-def]
        super().__init__(server_address, RequestHandlerClass)
        self.store = store
        self.runner = runner
        self.config = config
        self.scan_runner = scan_runner or SiteScanManager(store)
        self.growth = GrowthService(store, getattr(runner, "nvidia", None))
        self.measurement = MeasurementService.from_env(store)
        self.discovery = DiscoveryService(store)
        self.workers = WorkerIntegrationService(store, self.growth)
        self.csrf_token = secrets.token_urlsafe(32)
        host, port = self.server_address
        self.allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.allowed_origins = {f"http://{host}" for host in self.allowed_hosts}

    def worker_measurement(self, brief: dict[str, Any], action: str = "read", payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Reconcile existing records on explicit writes; opening history is read-only."""
        project_id = brief["project_id"]
        version = (brief.get("draft") or {}).get("version") or 1
        request_id = f"worker:{brief['id']}:{version}"
        with closing(self.store._connect()) as conn:
            row = conn.execute("SELECT data_json FROM growth_cycles WHERE project_id = ? AND client_request_id = ?", (project_id, request_id)).fetchone()
        cycle = json.loads(row["data_json"]) if row else None
        approval = brief.get("approval") or {}
        publication = brief.get("publication") or {}
        applicability = brief.get("applicability") or {}
        writable = action != "read" and (applicability.get("status") == "current" or bool(cycle and applicability.get("delivery_verified")))
        sync_error = None
        try:
            if not cycle and writable and brief.get("evidence"):
                cycle = self.growth.create_draft(project_id, {
                    "page_url": brief["target_url"], "mode": "manual", "client_request_id": request_id,
                })
            if cycle and writable and not cycle.get("versions"):
                cycle = self.growth.recover_worker_cycle(project_id, cycle["id"])
            if cycle and writable and approval and cycle.get("status") == "draft_requires_human_review":
                current = cycle["versions"][-1]
                cycle = self.growth.approve(project_id, cycle["id"], {
                    "expected_hash": current["hash"], "expected_version": current["version"],
                    "revised_text": brief["draft"]["text"], "reviewer": approval.get("reviewer") or "operator",
                }, worker_reconciliation=True)
            reported_date = publication.get("reported_published_date")
            if cycle and writable and approval and publication.get("status") == "verified" and reported_date and cycle.get("status") == "approved" and (cycle.get("versions") or [{}])[-1].get("hash") == (brief.get("draft") or {}).get("hash"):
                current = cycle["versions"][-1]
                cycle = self.growth.record_publication(project_id, cycle["id"], {
                    "expected_hash": current["hash"], "expected_version": current["version"],
                    "url": brief["target_url"], "published_date": reported_date,
                })
        except (ValueError, KeyError, sqlite3.Error, OSError, RuntimeError) as exc:
            # The worker record is already durable. Keep it inspectable and make
            # the incomplete projection explicit rather than asking for a new job.
            sync_error = type(exc).__name__
        if not cycle:
            pending = bool(brief.get("evidence"))
            return {**brief, "measurement": {"status": "sync_pending" if pending else "unavailable",
                    "sync_status": "pending" if pending else "unavailable", "error_type": sync_error,
                    "reason": "Measurement link needs synchronization." if pending else "An existing captured page is needed for the measurement journal.",
                    "next_action": "Retry measurement sync." if pending else "Capture page evidence before starting measured work."}}
        cycle = self.growth.get_cycle(project_id, cycle["id"])
        current = (cycle.get("versions") or [{}])[-1]
        approval_pending = bool(approval and (not cycle.get("approvals") or current.get("hash") != (brief.get("draft") or {}).get("hash")))
        publication_pending = bool(publication.get("status") == "verified" and publication.get("reported_published_date") and not cycle.get("publication"))
        conflict = bool(approval and cycle.get("approvals") and current.get("hash") != (brief.get("draft") or {}).get("hash"))
        pending = bool(sync_error or approval_pending or publication_pending or not cycle.get("versions"))
        return {**brief, "measurement": {"cycle_id": cycle["id"], "status": cycle["status"],
                "sync_status": "conflict" if conflict else "pending" if pending else "synced", "error_type": sync_error,
                "reason": "The linked journal revision differs from the approved worker draft." if conflict else "The saved worker result needs measurement synchronization." if pending else "Worker and measurement records agree for this revision.",
                "next_action": "Review the conflicting journal and start a new worker revision." if conflict else "Retry measurement sync." if pending else (cycle.get("measurement_readiness") or {}).get("next_action"),
                "readiness": cycle.get("measurement_readiness"),
                "version": version, "publication_date_basis": "operator-reported release date" if cycle.get("publication") else "release date unknown; evaluation waits for a reported date",
                "baseline_import_ids": cycle.get("source_import_ids", []),
                "evaluation_url": f"/api/projects/{project_id}/growth/cycles/{cycle['id']}/evaluate"}}

    def server_close(self) -> None:
        scan_runner = getattr(self, "scan_runner", None)
        if scan_runner is not None:
            scan_runner.close()
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    server: OrreryHTTPServer

    def log_message(self, fmt: str, *args: Any) -> None:
        safe = fmt % tuple(str(arg).replace("\n", " ") for arg in args)
        safe = re.sub(r"([A-Z]+) ([^ ?]+)\?[^ ]+", r"\1 \2?...", safe)
        sys.stderr.write(f"{self.address_string()} - {safe}\n")

    def do_GET(self) -> None:
        self.handle_request("GET")

    def do_POST(self) -> None:
        self.handle_request("POST")

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Allow", "GET, POST, OPTIONS")
        self.end_headers()

    def handle_request(self, method: str) -> None:
        try:
            self.connection.settimeout(10)
        except OSError:
            pass
        try:
            if not self._host_allowed():
                self.json_error(403, "foreign host rejected")
                return
            if method == "POST" and not self._csrf_allowed():
                self.json_error(403, "csrf validation failed")
                return
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path.rstrip("/") or "/"
            if method == "GET":
                self.route_get(path, parsed)
            elif method == "POST":
                self.route_post(path)
            else:
                self.json_error(405, "method not allowed")
        except ValueError as exc:
            self.json_error(400, str(exc), extra_headers=self._dirty_headers(exc))
        except KeyError as exc:
            self.json_error(404, str(exc).strip("'") or "not found")
        except (MeasurementPodAuthError, AccountsPodAuthError) as exc:
            self.json_response({"error": str(exc), "status": "forbidden"}, 403, extra_headers=self._dirty_headers(exc))
        except (MeasurementUnavailableError, AccountsPodUnavailableError) as exc:
            self.json_response({"error": str(exc), "status": "unavailable"}, 503, extra_headers=self._dirty_headers(exc))
        except (TimeoutError, socket.timeout):
            self.json_error(408, "request timed out")
        except Exception:
            self.json_error(500, "server error")

    @staticmethod
    def _dirty_headers(exc: BaseException) -> dict[str, str] | None:
        if (
            getattr(exc, "_orrery_state_dirty", False)
            or getattr(exc, "_orrery_ambiguous_publish", False)
            or getattr(exc, "_orrery_partial_publish", False)
        ):
            return {"X-Orrery-State-Dirty": "1"}
        return None

    def _host_allowed(self) -> bool:
        host = self.headers.get("Host", "")
        return host in self.server.allowed_hosts

    def _csrf_allowed(self) -> bool:
        origin = self.headers.get("Origin")
        if origin and origin not in self.server.allowed_origins:
            return False
        referer = self.headers.get("Referer")
        if referer:
            parsed = urllib.parse.urlparse(referer)
            referer_origin = f"{parsed.scheme}://{parsed.netloc}"
            if referer_origin not in self.server.allowed_origins:
                return False
        return self.headers.get("X-CSRF-Token") == self.server.csrf_token

    def read_json_body(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ValueError("invalid Content-Length") from exc
        if length < 0:
            raise ValueError("invalid Content-Length")
        if length > MAX_JSON_BODY_BYTES:
            raise ValueError("request body too large")
        try:
            raw = self.rfile.read(length)
        except (TimeoutError, socket.timeout) as exc:
            raise ValueError("request body timed out") from exc
        if not raw:
            return {}
        try:
            decoded = raw.decode("utf-8")
            payload = json.loads(decoded)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("request body must be valid JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("request body must be a JSON object")
        return payload

    def route_get(self, path: str, parsed: urllib.parse.SplitResult) -> None:
        match = re.fullmatch(r"/api/measurement/evidence/([a-f0-9]{64})", path)
        if match:
            digest = match.group(1)
            source = self.server.measurement.source(digest)
            if source is None:
                self.json_error(404, "Evidence file not found")
                return
            body, extension = source
            suffix = str(extension).lstrip(".")
            # Never use an uploaded filename in response headers.
            filename = digest + ("." + suffix if suffix in {"zip", "json"} else ".bin")
            self.download_bytes(body, "application/octet-stream", filename)
            return
        if path == "/api/measurement/search":
            self.json_response(self.server.measurement.search_summary())
            return
        if path == "/api/measurement/search/site":
            qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
            domain = (qs.get("domain") or [""])[0].strip().lower()
            if not re.fullmatch(r"[a-z0-9.-]{1,253}", domain):
                self.json_error(400, "domain is required")
                return
            self.json_response(self.server.measurement.search_site(domain, (qs.get("end") or [None])[0]))
            return
        if path == "/api/measurement/collectors":
            self.json_response(self.server.measurement.collector_matrix())
            return
        if path == "/api/accounts/matrix":
            qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
            raw_kind = (qs.get("asset_kind") or [None])[0]
            if raw_kind is not None:
                raw_kind = raw_kind.strip().lower()
                if raw_kind not in {"site", "domain", "repo", "worker", "database", "server", "project"}:
                    self.json_error(400, "invalid asset_kind filter")
                    return
            self.json_response(self.server.measurement.accounts_matrix(asset_kind=raw_kind))
            return
        if path == "/api/measurement":
            self.json_response(self.server.measurement.overview())
            return
        if path == "/api/knowledge":
            from knowledge import knowledge_summary, playbook_principles, principles_for

            self.json_response({**knowledge_summary(), "principles": principles_for(), "playbooks": playbook_principles()})
            return
        if path == "/api/ui-version":
            self.json_response({"version": ui_version()})
            return
        if path == "/api/health":
            self.json_response({"ok": True})
            return
        if path == "/api/bootstrap":
            from knowledge import knowledge_summary

            self.json_response(
                {
                    "csrf_token": self.server.csrf_token,
                    "ui_version": ui_version(),
                    "projects": self.server.store.list_projects(),
                    "capabilities": {
                        "openai_configured": self.server.config.openai_configured(),
                        "live_available": self.server.config.openai_configured(),
                        "model": MODEL_NAME,
                        "local_only": True,
                        "site_scan_available": True,
                        "recommendations_available": True,
                        "growth_available": True,
                        "discovery_available": True,
                        "worker_handoff_available": True,
                        "reviewed_guidance_available": knowledge_summary()["status"] == "active",
                        "live_unavailable_reason": None if self.server.config.openai_configured() else "openai_key_missing",
                        "nvidia_configured": self.server.config.nvidia_configured(),
                        "nvidia_available": self.server.config.nvidia_configured(),
                        "nvidia_model": NVIDIA_MODEL_NAME,
                        "measurement_authority": self.server.measurement.authority,
                        "measurement_api_version": self.server.measurement.status_summary()["api_version"],
                        "measurement_writes_frozen": self.server.measurement.freeze_writes,
                        "accounts_pod_configured": self.server.measurement.accounts_client is not None,
                    },
                }
            )
            return
        if path == "/api/projects":
            self.json_response(self.server.store.list_projects())
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/discovery/catalog", path)
        if match:
            self.server.store.get_project(match.group(1))
            qs = urllib.parse.parse_qs(parsed.query)
            query = (qs.get("q") or [""])[0].strip()
            vertical = (qs.get("vertical") or [""])[0].strip()
            raw_limit = (qs.get("limit") or ["10"])[0].strip()
            try:
                limit = int(raw_limit)
            except ValueError as exc:
                raise ValueError("catalog limit must be an integer between 1 and 25") from exc
            self.json_response(query_catalog(query=query, vertical=vertical, limit=limit))
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/discovery/opportunities", path)
        if match:
            self.json_response(self.server.discovery.list_opportunities(match.group(1)))
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/discovery(/export)?", path)
        if match:
            project_id = match.group(1)
            if not match.group(2):
                self.json_response(self.server.discovery.overview(project_id))
                return
            fmt = (urllib.parse.parse_qs(parsed.query).get("format") or ["json"])[0]
            if fmt == "markdown":
                self.download_bytes(self.server.discovery.export_markdown(project_id).encode("utf-8"), "text/markdown; charset=utf-8", "orrery-growth-opportunities.md")
            elif fmt == "json":
                self.download_bytes(json.dumps(self.server.discovery.overview(project_id), indent=2).encode("utf-8"), "application/json; charset=utf-8", "orrery-growth-opportunities.json")
            else:
                raise ValueError("format must be json or markdown")
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/workers/evidence-gaps", path)
        if match:
            self.json_response(self.server.workers.evidence_gap_overview(match.group(1)))
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/workers", path)
        if match:
            result = self.server.workers.overview(match.group(1))
            result["briefs"] = [self.server.worker_measurement(brief) for brief in result["briefs"]]
            self.json_response(result)
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/workers/briefs/([^/]+)", path)
        if match:
            self.json_response(self.server.worker_measurement(self.server.workers.get_brief(match.group(1), match.group(2))))
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/growth", path)
        if match:
            self.json_response(self.server.growth.overview(match.group(1)))
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/growth/changelog", path)
        if match:
            if (query.get("format") or [""])[0].lower() == "markdown":
                self.download_bytes(self.server.growth.export_change_log_markdown(match.group(1)).encode("utf-8"), "text/markdown; charset=utf-8", "orrery-change-log.md")
            else:
                self.json_response(self.server.growth.change_log(match.group(1)))
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/growth/cycles/([^/]+)(/export)?", path)
        if match:
            cycle = self.server.growth.get_cycle(match.group(1), match.group(2))
            if not match.group(3):
                self.json_response(cycle)
                return
            fmt = (urllib.parse.parse_qs(parsed.query).get("format") or ["json"])[0]
            if fmt == "json":
                self.download_bytes(json.dumps(cycle, indent=2).encode("utf-8"), "application/json; charset=utf-8", cycle["id"] + ".json")
            elif fmt == "markdown":
                self.download_bytes(self.server.growth.export_markdown(cycle).encode("utf-8"), "text/markdown; charset=utf-8", cycle["id"] + ".md")
            else:
                raise ValueError("format must be json or markdown")
            return
        if path == "/api/site-scans":
            params = urllib.parse.parse_qs(parsed.query)
            self.json_response(self.server.store.list_site_scans((params.get("url") or [None])[0]))
            return
        match = re.fullmatch(r"/api/site-scans/([^/]+)/export", path)
        if match:
            scan = scan_with_recommendations(self.server.store.get_site_scan(match.group(1)))
            fmt = (urllib.parse.parse_qs(parsed.query).get("format") or ["json"])[0]
            if fmt == "markdown":
                self.download_bytes(render_site_scan_markdown(scan).encode("utf-8"), "text/markdown; charset=utf-8", scan["id"] + ".md")
            elif fmt == "json":
                self.download_bytes(json.dumps(scan, indent=2).encode("utf-8"), "application/json; charset=utf-8", scan["id"] + ".json")
            elif fmt == "html":
                from scan_report import render_scan_report

                body = render_scan_report(scan).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)
            else:
                raise ValueError("format must be json, markdown or html")
            return
        match = re.fullmatch(r"/api/site-scans/([^/]+)", path)
        if match:
            self.json_response(scan_with_recommendations(self.server.store.get_site_scan(match.group(1))))
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/missions", path)
        if match:
            self.json_response(self.server.store.list_project_missions(match.group(1)))
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/recommendations", path)
        if match:
            self.json_response(self.server.store.get_project_recommendations(match.group(1)))
            return
        match = re.fullmatch(r"/api/missions/([^/]+)/export", path)
        if match:
            mission = self.server.store.get_mission(match.group(1))
            params = urllib.parse.parse_qs(parsed.query)
            fmt = (params.get("format") or ["json"])[0]
            if fmt == "markdown":
                self.download_bytes(
                    render_mission_markdown(mission).encode("utf-8"),
                    "text/markdown; charset=utf-8",
                    f"{mission['id']}.md",
                )
            elif fmt == "json":
                self.download_bytes(
                    json.dumps(mission, indent=2).encode("utf-8"),
                    "application/json; charset=utf-8",
                    f"{mission['id']}.json",
                )
            else:
                raise ValueError("format must be json or markdown")
            return
        match = re.fullmatch(r"/api/missions/([^/]+)", path)
        if match:
            self.json_response(self.server.store.get_mission(match.group(1)))
            return
        self.serve_static(path)

    def route_post(self, path: str) -> None:
        payload = self.read_json_body()
        if path == "/api/measurement/import":
            from measurement_import import import_receipt, stage_import_receipt

            encoded = payload.get("data")
            if not isinstance(encoded, str) or not encoded:
                raise ValueError("Choose a nonempty receipt file")
            try:
                body = base64.b64decode(encoded, validate=True)
            except (ValueError, binascii.Error) as exc:
                raise ValueError("Invalid base64 file data") from exc
            if len(body) > 44 * 1024:
                raise ValueError("Files larger than 44 KiB require the measurement import CLI")
            kind = payload.get("kind")
            extension = {"gsc": ".zip", "governor": ".json", "governor-legacy": ".json"}.get(kind) if isinstance(kind, str) else None
            filename = payload.get("filename")
            if not extension or not isinstance(filename, str) or not filename.lower().endswith(extension):
                raise ValueError("Choose a ZIP file for Search Console or a JSON file for Governor")
            domain = payload.get("domain")
            property_id, brand = payload.get("property"), payload.get("brand")
            if not isinstance(domain, str) or not domain.strip():
                raise ValueError("Enter the property hostname")
            required = property_id if kind == "gsc" else brand
            if not isinstance(required, str) or not required.strip():
                raise ValueError("Enter the Search Console property or Governor brand for this file")
            phase = getattr(self, "_measurement_phase", None)
            if phase == "stage":
                self.json_response(stage_import_receipt(self.server.measurement, body, kind, domain, property_id, brand))
            elif phase == "publish":
                stage_token = getattr(self, "_measurement_stage_token", "")
                if not stage_token:
                    raise ValueError("missing measurement stage token")
                self.json_response(
                    import_receipt(
                        self.server.measurement,
                        body,
                        kind,
                        domain,
                        property_id,
                        brand,
                        pre_staged_token=stage_token,
                    )
                )
            else:
                self.json_response(import_receipt(self.server.measurement, body, kind, domain, property_id, brand))
            return
        if path == "/api/measurement":
            if "observations" in payload:
                self.json_response(self.server.measurement.record_many(payload["observations"]))
            else:
                self.json_response(self.server.measurement.record(payload))
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/discovery/(queries|prospects|approve|inspect|snapshots|opportunities|sitemap-diff|cannibalization)", path)
        if match:
            actions = {"queries": self.server.discovery.queries,
                       "prospects": self.server.discovery.save_prospect,
                       "approve": self.server.discovery.approve,
                       "inspect": self.server.discovery.inspect,
                       "snapshots": self.server.discovery.import_snapshot,
                       "opportunities": self.server.discovery.save_opportunity,
                       "sitemap-diff": self.server.discovery.sitemap_diff,
                       "cannibalization": self.server.discovery.cannibalization_audit}
            self.json_response(actions[match.group(2)](match.group(1), payload))
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/discovery/prospects/([^/]+)/(review|outcome)", path)
        if match:
            action = self.server.discovery.review if match.group(3) == "review" else self.server.discovery.outcome
            self.json_response(action(match.group(1), match.group(2), payload))
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/discovery/opportunities/([^/]+)/delete", path)
        if match:
            expected_version = payload.get("expected_version") if isinstance(payload, dict) else None
            self.json_response(self.server.discovery.delete_opportunity(match.group(1), match.group(2), expected_version=expected_version))
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/workers/evidence-gaps", path)
        if match:
            self.json_response(self.server.workers.save_evidence_gap(match.group(1), payload))
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/workers/evidence-gaps/([^/]+)/brief", path)
        if match:
            result = self.server.workers.prepare_evidence_brief(match.group(1), match.group(2), payload)
            with self.server.store._lock:
                result = self.server.worker_measurement(self.server.workers.get_brief(match.group(1), result["id"]), "brief")
            self.json_response(result)
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/workers/(facts|briefs)", path)
        if match:
            action = self.server.workers.save_fact if match.group(2) == "facts" else self.server.workers.create_brief
            result = action(match.group(1), payload)
            if match.group(2) == "briefs":
                with self.server.store._lock:
                    result = self.server.worker_measurement(self.server.workers.get_brief(match.group(1), result["id"]), "brief")
            self.json_response(result)
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/workers/briefs/([^/]+)/(draft|render|live-render|approve|verify-publication|reconcile)", path)
        if match:
            actions = {"draft": self.server.workers.review_draft, "render": self.server.workers.record_render,
                       "live-render": self.server.workers.record_live_render,
                       "approve": self.server.workers.approve, "verify-publication": self.server.workers.verify_publication}
            if match.group(3) == "reconcile":
                with self.server.store._lock:
                    result = self.server.workers.get_brief(match.group(1), match.group(2))
                    draft = result.get("draft") or {}
                    if payload.get("expected_hash") != draft.get("hash") or payload.get("expected_version") != draft.get("version") or payload.get("expected_source_hash") != result.get("source_hash"):
                        raise ValueError("Saved revision changed; reopen it before retrying measurement sync.")
                    if (result.get("applicability") or {}).get("status") != "current" and not (result.get("applicability") or {}).get("delivery_verified"):
                        raise ValueError("Recapture current evidence before advancing this revision.")
                    result = self.server.worker_measurement(result, "reconcile", payload)
            else:
                actions[match.group(3)](match.group(1), match.group(2), payload)
                # Public readback performs network I/O outside the store lock.
                # Project from the latest durable revision, not an older response
                # if another valid writer advanced it in the meantime.
                with self.server.store._lock:
                    result = self.server.worker_measurement(self.server.workers.get_brief(match.group(1), match.group(2)), match.group(3), payload)
            self.json_response(result)
            return
        if path == "/api/config":
            if "openai_api_key" in payload:
                self.server.config.set_openai_api_key(clean_text(payload["openai_api_key"], 20_000))
            if "nvidia_api_key" in payload:
                self.server.config.set_nvidia_api_key(clean_text(payload["nvidia_api_key"], 20_000))
            self.json_response({"openai_configured": self.server.config.openai_configured(), "nvidia_configured": self.server.config.nvidia_configured()})
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/growth/(import|drafts)", path)
        if match:
            action = self.server.growth.import_metrics if match.group(2) == "import" else self.server.growth.create_draft
            self.json_response(action(match.group(1), payload))
            return
        match = re.fullmatch(r"/api/projects/([^/]+)/growth/cycles/([^/]+)/(approve|publication|evaluate)", path)
        if match:
            actions = {"approve": self.server.growth.approve, "publication": self.server.growth.record_publication, "evaluate": self.server.growth.evaluate}
            self.json_response(actions[match.group(3)](match.group(1), match.group(2), payload))
            return
        if path == "/api/audit" or path == "/api/direct-audit":
            raw_url = payload.get("url")
            if not raw_url or not isinstance(raw_url, str):
                raise ValueError("url is required")
            sample_cap = int(payload.get("sample_cap", payload.get("max_pages", 10)))
            request_budget = int(payload.get("request_budget", payload.get("max_requests", 25)))
            from sitescan import SiteScanner
            scanner = SiteScanner()
            limits = {"crawl_mode": "sample", "max_pages": max(1, min(sample_cap, 50)), "max_requests": max(1, min(request_budget, 100))}
            scan_result = scanner.scan(raw_url, limits)
            pages = scan_result.get("pages", [])
            findings = scan_result.get("findings", [])
            schema_types = sorted(list(set(st for p in pages for st in p.get("schema_types", []))))
            robots = next((r for r in scan_result.get("resources", []) if r.get("type") == "robots"), {})
            self.json_response({
                "url": raw_url,
                "stopping_reason": scan_result.get("stopping_reason"),
                "robots_status": robots.get("status"),
                "robots_error_code": robots.get("error_code"),
                "status": scan_result.get("status", "completed"),
                "pages_crawled": len(pages),
                "pages": pages,
                "findings": findings,
                "summary": {
                    "total_pages": len(pages),
                    "total_findings": len(findings),
                    "schema_types_found": schema_types,
                    "has_schema": len(schema_types) > 0,
                    "has_robots_txt": robots.get("status") == "available",
                }
            })
            return
        if path == "/api/site-scans":
            scan, created = self.server.store.create_site_scan(payload)
            if created:
                self.server.scan_runner.dispatch(scan["id"])
            self.json_response(scan)
            return
        match = re.fullmatch(r"/api/site-scans/([^/]+)/cancel", path)
        if match:
            self.json_response(self.server.store.cancel_site_scan(match.group(1)))
            return
        if path == "/api/projects":
            self.json_response(self.server.store.create_project(payload))
            return
        match = re.fullmatch(r"/api/projects/([^/]+)", path)
        if match:
            self.json_response(self.server.store.update_project(match.group(1), payload))
            return
        if path == "/api/missions":
            if clean_text(payload.get("mode") or "sandbox", 20) == "live" and not self.server.config.openai_configured():
                raise ValueError("live mode is unavailable until an OpenAI API key is configured")
            if clean_text(payload.get("mode"), 20) == "nvidia" and not self.server.config.nvidia_configured():
                raise ValueError("NVIDIA analysis is unavailable until a NVIDIA API key is configured")
            mission, created = self.server.store.create_mission(payload)
            if created:
                self.server.runner.dispatch(mission["id"])
            self.json_response(mission)
            return
        match = re.fullmatch(r"/api/missions/([^/]+)/cancel", path)
        if match:
            self.json_response(self.server.store.cancel_mission(match.group(1)))
            return
        match = re.fullmatch(r"/api/missions/([^/]+)/decision", path)
        if match:
            mission = self.server.store.set_decision(
                match.group(1),
                clean_text(payload.get("status"), 40),
                clean_text(payload.get("note"), 2000),
            )
            self.json_response(mission)
            return
        match = re.fullmatch(r"/api/missions/([^/]+)/forge", path)
        if match:
            mission = self.server.runner.run_forge(
                match.group(1),
                clean_text(payload.get("finding_id"), 80),
                clean_text(payload.get("candidate"), 4000) or None,
                source_id=clean_text(payload.get("source_id"), 180),
            )
            self.json_response(mission)
            return
        self.json_error(404, "not found")

    def serve_static(self, path: str) -> None:
        base = Path(__file__).resolve().parent / "public"
        base_resolved = base.resolve()
        decoded_path = urllib.parse.unquote(path)
        relative = "index.html" if decoded_path == "/" else decoded_path.lstrip("/")
        relative_path = Path(relative)
        if relative_path.is_absolute() or ".." in relative_path.parts:
            self.json_error(404, "not found")
            return
        target = base / relative_path
        try:
            resolved = target.resolve()
        except FileNotFoundError:
            self.json_error(404, "not found")
            return
        try:
            resolved.relative_to(base_resolved)
        except ValueError:
            self.json_error(404, "not found")
            return
        if not resolved.is_file():
            self.json_error(404, "not found")
            return
        body = resolved.read_bytes()
        if relative == "index.html":
            body = body.replace(b"__ORRERY_UI_VERSION__", ui_version().encode("ascii"))
        content_type = mimetypes.guess_type(resolved.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def json_response(self, data: Any, status: int = 200, *, extra_headers: dict[str, str] | None = None) -> None:
        body = json.dumps(data, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def json_error(self, status: int, message: str, *, extra_headers: dict[str, str] | None = None) -> None:
        self.json_response({"error": clean_text(message, 1000)}, status=status, extra_headers=extra_headers)

    def download_bytes(self, body: bytes, content_type: str, filename: str) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def captured_scan_sources(scan: dict[str, Any], project: dict[str, Any], intent: str) -> list[dict[str, Any]]:
    """Freeze a balanced, bounded fact pack; reserve affected pages before controls."""
    from providers import tokenize
    from recommendations import clean_domain, same_project_page

    terms = tokenize(intent)
    domain = clean_domain(project["domain"])
    pages = [page for page in scan.get("pages", []) if same_project_page(page, domain)
             and 200 <= int(page.get("status_code") or 0) < 400]
    if not pages:
        return []
    sid = scan["id"] + ":summary"
    parsed_root = urllib.parse.urlparse(scan["url"])
    root_url = urllib.parse.urlunparse((parsed_root.scheme, parsed_root.netloc, "/", "", "", ""))
    root_pages = [page for page in pages if page["url"].rstrip("/") + "/" != root_url
                  and str(page.get("canonical") or "").rstrip("/") + "/" == root_url]
    title_groups: dict[str, list[dict[str, Any]]] = {}
    for page in pages:
        title_groups.setdefault(str(page.get("title") or ""), []).append(page)
    sparse = [page for page in pages if (page.get("content_evidence") or {}).get("coverage") == "full"
              and int((page.get("content_evidence") or {}).get("word_count") or 0) < 25]
    summary = {
        "captured_pages": len(pages),
        "duplicate_title_groups": [{"title": title[:180], "count": len(group),
            "urls": [page["url"] for page in group[:2]], "page_ids": [sid], "examples_are_sampled": True}
            for title, group in title_groups.items() if title and len(group) > 1][:2],
        "root_canonical_count": len(root_pages),
        "root_canonical_pages": [{"url": page["url"], "canonical": page.get("canonical"), "page_id": sid}
                                 for page in root_pages[:2]],
        "raw_sparse_count": len(sparse),
        "schema_checked_pages": len(pages),
        "scope": "Raw HTML census; affected URLs are samples. Full URL ledger is in the saved scan. Rendering and indexing are unknown.",
    }
    sources = [{"id": sid, "url": scan["url"], "requested_url": scan["url"],
                "title": "Captured crawl summary", "text": json.dumps(summary, ensure_ascii=False), "facts": summary,
                "kind": "owned", "is_synthetic": False, "collected_at": scan.get("created_at"),
                "status": "derived-scan-observations", "source_scan_id": scan["id"], "evidence_mode": "captured-public-html", "raw_html_only": True}]
    rich = sorted([page for page in pages if int((page.get("content_evidence") or {}).get("word_count") or 0) >= 25],
                  key=lambda page: (-len(terms & tokenize(str(page.get("title") or ""))), page["url"]))
    # One affected route, a healthy control, and the homepage come before extra excerpts.
    ordered = (root_pages[:1] or sparse[:1]) + rich[:1] + [page for page in pages if page["url"].rstrip("/") + "/" == root_url][:1]
    ordered += sparse[:2] + rich[1:3] + pages[:2]
    seen = set()
    for page in ordered:
        if page["id"] in seen:
            continue
        seen.add(page["id"])
        body = page.get("content_evidence") or {}
        facts = {"url": page["url"], "http_status": page.get("status_code"), "title": str(page.get("title") or "")[:180],
                 "canonical": page.get("canonical"), "h1": [str(value)[:120] for value in (page.get("h1") or [])[:2]],
                 "schema_types": (page.get("schema_types") or [])[:8], "jsonld_errors": (page.get("jsonld_errors") or [])[:2],
                 "raw_body_words": body.get("word_count"), "body_coverage": body.get("coverage", "not_captured"),
                 "table_count": body.get("table_count"), "list_items": body.get("list_item_count"),
                 "source_link_count": body.get("external_source_count"),
                 "paragraph_samples": [str(item.get("excerpt") or "")[:160] for item in body.get("paragraphs", [])[:1]],
                 "rendered": {"status": "not_measured"}, "excerpts_are_sampled": True}
        source = {"id": scan["id"] + ":" + str(page["id"]), "url": page["url"], "requested_url": page["url"],
                  "title": facts["title"] or page["url"], "text": json.dumps(facts, ensure_ascii=False), "facts": facts,
                  "kind": "owned", "is_synthetic": False, "collected_at": page.get("collected_at") or scan.get("created_at"),
                  "status": "captured-public-html", "source_scan_id": scan["id"], "evidence_mode": "captured-public-html", "raw_html_only": True}
        if len(json.dumps(sources + [source], ensure_ascii=False).encode("utf-8")) <= 6500:
            sources.append(source)
        if len(sources) >= 5:
            break
    return sources


def scan_with_recommendations(scan: dict[str, Any]) -> dict[str, Any]:
    """Derive current advice on a copy; never rewrite collected scan evidence."""
    from recommendations import build_scan_recommendations

    return {**scan, "recommendations": build_scan_recommendations(scan, scan.get("project_hint") or {})}


def render_site_scan_markdown(scan: dict[str, Any]) -> str:
    lines = ["# Orrery Website Scan", "", "- Website: " + scan["url"], "- Status: " + scan["status"], "- Collected: " + scan["created_at"], "- Evidence: public raw HTML; search rankings and AI citations were not measured.", "- Coverage: " + str(scan["progress"]["pages_scanned"]) + " pages; " + str(scan["progress"]["requests"]) + " HTTP requests.", "", "## Findings"]
    coverage = scan.get("coverage")
    if coverage:
        lines[lines.index("## Findings"):lines.index("## Findings")] = [
            "## Crawl coverage", "",
            "- Mode: " + str(scan.get("crawl_mode", "sample")),
            "- Complete for discovered crawlable URLs: " + ("yes" if coverage.get("complete") else "no"),
            "- Discovered: " + str(coverage.get("discovered", 0)),
            "- Checked: " + str(coverage.get("checked", 0)),
            "- Remaining: " + str(coverage.get("remaining", 0)),
            "- Failed: " + str(coverage.get("failed", 0)),
            "- Robots blocked: " + str(coverage.get("blocked", 0)),
            "- Excluded: " + str(coverage.get("skipped", 0)),
            "- Sitemap documents checked: " + str(coverage.get("sitemaps_checked", 0)),
            "- Stopping reason: " + str(scan.get("stopping_reason") or "running"), "",
        ]
    for finding in scan.get("findings", []):
        lines.extend(["", "### " + finding["title"], "- Severity: " + finding["severity"], "- Observation: " + finding["summary"], "- Proposed action: " + finding["proposed_action"], "- Recheck: " + finding["verification_plan"]])
        for evidence in finding.get("evidence", []):
            lines.append("- Evidence: " + evidence["url"] + "; " + evidence["field"] + " = " + str(evidence.get("observed", "")))
    advice = scan.get("recommendations") or scan_with_recommendations(scan)["recommendations"]
    lines.extend(["", "## Recommended changes", "", "Proposals from captured public HTML; effect on indexing and AI citations is unmeasured."])
    depth = advice.get("analysis_depth") or {}
    if depth:
        navigation = depth.get("navigation") or {}
        content_review = depth.get("content") or {}
        lines.extend(["", "## What Orrery checked", "",
                      "- Analysis version: " + str(depth.get("version", "unknown")),
                      "- Metadata: " + str((depth.get("metadata") or {}).get("pages", 0)) + " captured pages.",
                      "- Captured navigation: " + str(navigation.get("status", "unknown")) + "; reachable: " + str(navigation.get("reachable")) + "; disconnected: " + str(navigation.get("disconnected")),
                      "- Content: " + str(content_review.get("pages", 0)) + " pages with captured passages reviewed.",
                      "- Content scope: " + str(content_review.get("reason", "unknown")),
                      "- Not run: " + "; ".join(depth.get("not_run") or [])])
    if advice.get("knowledge", {}).get("status") == "active":
        lines.append("Reviewed editorial guidance: " + str(advice["knowledge"]["reviewed_sources"]) + " source principles; version " + advice["knowledge"]["version"] + ". These principles are rationale, not customer-page evidence.")
    for action in advice.get("actions", []):
        lines.extend(["", "### " + action["title"], "- Observation: " + action.get("reason", ""), "- Change: " + action.get("proposed_action", ""), "- Verify: " + action.get("verification_plan", "")])
        for item in action.get("evidence", []):
            lines.append("- Evidence: " + item.get("url", "") + "; " + item.get("field", "") + " = " + str(item.get("observed", "")))
        for principle in action.get("principles", []):
            lines.append("- Guidance: [" + principle["title"] + "](" + principle["source_url"] + ") (" + principle["id"] + ")")
    if advice.get("page_reviews"):
        lines.extend(["", "## Buyer passage review", ""])
        for review in advice["page_reviews"]:
            lines.extend(["- Page: " + review["url"], "  Evidence completeness: " + review["evidence_completeness"]["status"], "  Evidence adequacy: " + review["evidence_adequacy"]["status"] + "; " + review["evidence_adequacy"]["reason"]])
    lines.extend(["", "## Untested buyer visibility questions"])
    for item in advice.get("investigations", []):
        lines.append("- " + item["question"])
    lines.extend(["", "## Saved page observations"])
    for page in scan.get("pages", []):
        lines.append("- " + page["url"] + "; HTTP " + str(page["status_code"]) + "; title: " + str(page.get("title") or "not observed"))
    if scan.get("changes"):
        lines.extend(["", "## Changes since baseline", "- Compared captured pages: " + str(scan["changes"].get("pages_compared", 0))])
        for item in scan["changes"].get("items", []):
            lines.append("- " + item["url"] + "; " + item["field"] + ": " + str(item.get("before")) + " -> " + str(item.get("after")))
    lines.extend(["", "## Coverage notes"])
    lines.extend("- " + str(warning) for warning in scan.get("warnings", []))
    if coverage:
        for label, key in (("Pending pages", "pending_urls"), ("Failed pages", "failed_urls"), ("Robots-blocked pages", "blocked_urls"), ("Excluded URLs", "skipped_urls")):
            if coverage.get(key):
                lines.extend(["", "## " + label])
                lines.extend("- " + str(item) for item in coverage[key])
    return "\n".join(lines) + "\n"


def render_mission_markdown(mission: dict[str, Any]) -> str:
    project = mission.get("project_snapshot") or {}
    lines = [
        f"# Orrery Mission {mission['id']}",
        "",
        f"- Mode: {mission['mode']}",
        f"- Status: {mission['status']}",
        f"- Brand at run time: {project.get('brand') or 'not recorded'}",
        f"- Website at run time: {project.get('domain') or 'not recorded'}",
        f"- Business type at run time: {project.get('scenario') or 'not recorded'}",
        f"- Intent: {mission['intent']}",
        f"- Stopping reason: {mission.get('stopping_reason') or 'n/a'}",
        "",
        "## Answers",
    ]
    for answer in mission["answers"]:
        lines.extend(
            [
                f"### {answer['query']}",
                f"- Engine: {answer['engine']}",
                f"- Collection mode: {answer['collection_mode']}",
                f"- Brand present: {answer['brand_present']}",
                f"- Owned citation: {answer['owned_citation']}",
                *(["- Claims status: unchecked model draft; source references do not verify every claim."] if mission["mode"] == "nvidia" else []),
                "",
                answer["text"],
                "",
            ]
        )
        for citation in answer.get("citations", []):
            lines.append(f"- Source: {citation.get('title') or citation.get('url')} ({citation.get('url')})")
            if citation.get("quote"):
                lines.append(f"  Quote: {citation['quote']}")
        lines.append("")
    quality_report = mission.get("quality_report")
    if quality_report:
        lines.extend(["## Evidence checks", "", quality_report["scope"],
                      "- Kept checks: " + str(quality_report["accepted_count"]),
                      "- Withheld proposals: " + str(quality_report["rejected_count"]),
                      "- Re-scan verifies page changes. Search impact requires separate measurement.", ""])
        for rejected in quality_report.get("rejections", []):
            lines.append("- Withheld: " + rejected["title"] + "; " + rejected["reason"])
        lines.append("")
    lines.append("## Findings")
    for finding in mission["findings"]:
        lines.extend(
            [
                f"### {finding['title']}",
                f"- Status: {finding['status']}",
                f"- Severity: {finding['severity']}",
                f"- Summary: {finding['summary']}",
                f"- Proposed action: {finding['proposed_action']}",
                f"- Verification plan: {finding['verification_plan']}",
                *(["- Impact status: unmeasured; supported observation does not prove the proposed repair or search effect."] if finding.get("status") == "supported_observation" else []),
                "",
            ]
        )
    lines.append("## Sources")
    for source in mission["sources"]:
        synthetic = "synthetic" if source.get("is_synthetic") else "public"
        lines.extend(
            [
                f"- {source['title']} ({source['url']})",
                f"  Label: {source['kind']}; {synthetic}; status={source.get('status') or 'n/a'}",
                f"  Excerpt: {source.get('text') or ''}",
            ]
        )
    if mission.get("forge"):
        forge = mission["forge"]
        lines.extend(
            [
                "",
                "## Forge",
                f"- Status: {forge['status']}",
                f"- Mode: {forge['mode']}",
                f"- Delta: {forge['delta']}",
                f"- Baseline brand present: {forge['baseline_brand_present']}",
                f"- Intervention brand present: {forge['intervention_brand_present']}",
            ]
        )
    return "\n".join(lines).strip() + "\n"


def build_server(port: int, data_dir: Path, nvidia_provider=None) -> OrreryHTTPServer:
    config = ProcessConfig()
    store = MissionStore(data_dir)
    provider = OpenAIResponsesProvider(config.get_openai_api_key)
    nvidia_provider = nvidia_provider or NvidiaChatProvider(config.get_nvidia_api_key)
    runner = MissionRunner(store, provider, nvidia_provider=nvidia_provider)
    return OrreryHTTPServer(("127.0.0.1", port), Handler, store, runner, config)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the local Orrery MVP backend.")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--data-dir", required=True)
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir).expanduser()
    if not data_dir.is_absolute():
        parser.error("--data-dir must be an absolute path")
    server = build_server(args.port, data_dir)
    print(f"Orrery backend listening on http://127.0.0.1:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
