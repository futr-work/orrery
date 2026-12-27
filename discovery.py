"""Bounded, operator-driven discovery and manual listing evidence. No submission client."""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import ipaddress
import json
import math
import re
import time
import threading
import urllib.parse
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any

from opportunities import (
    CONVERSION_TYPES,
    FUNNEL_STAGES,
    LEVERAGE_TYPES,
    ROUTE_DECISIONS,
    SERP_OPENNESS,
    audit_cannibalization,
    diff_competitor_sitemaps,
    qualify_opportunity,
)
from providers import fetch_public_document

GATE_FIELDS = ("relevance", "discovery", "governance", "paid", "network", "automation", "reciprocal")
KINDS = {"directory", "resource", "guest_post", "community"}
METRICS = {"estimated_visits", "keyword_volume", "referring_domains", "payment_intent_visits"}
OUTCOMES = {"submitted", "awaiting_approval", "awaiting_email_verification", "published", "outcome_unknown", "failed", "removed"}
LINK_PRIORITY_TIERS = (
    {"tier": 1, "slug": "tier_1_directories", "label": "1. Directories"},
    {"tier": 2, "slug": "tier_2_launch_platforms", "label": "2. Launch platforms"},
    {"tier": 3, "slug": "tier_3_expert_quotes", "label": "3. Expert quotes"},
    {"tier": 4, "slug": "tier_4_events_meetups", "label": "4. Events & meetups"},
    {"tier": 5, "slug": "tier_5_podcasts", "label": "5. Podcasts"},
    {"tier": 6, "slug": "tier_6_linkable_assets", "label": "6. Linkable assets & embeds"},
    {"tier": 7, "slug": "tier_7_press_kit_pr", "label": "7. Press kit & selective PR"},
)
_TIER_BY_NUM = {item["tier"]: item for item in LINK_PRIORITY_TIERS}
_TIER_BY_SLUG = {item["slug"]: item for item in LINK_PRIORITY_TIERS}
MAX_PROSPECTS = 200
MAX_OPPORTUNITIES = 200
MAX_BATCH = 10
MAX_EVENTS = 200
MAX_SNAPSHOTS = 100
_CATALOG_DIR = Path(__file__).resolve().parent / "docs/research/directory-discovery"
SECRET = re.compile(r"(?i)(?:password|api[_-]?key|secret|auth[_-]?token|cookie)\s*[:=]|(?<![a-z0-9_-])bearer\s+[a-z0-9._-]{12,}|(?<![a-z0-9_-])sk-[a-z0-9_-]{12,}")
SENSITIVE_QUERY = re.compile(r"(?i)(?:token|secret|password|authorization|api[_-]?key|cookie|session|signature|credential|code|email)")


def _now():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _text(value, limit=1000):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("Text fields must be strings")
    value = value.strip()
    if len(value) > limit or "\x00" in value:
        raise ValueError("Text exceeds field limit or contains invalid characters")
    if SECRET.search(value):
        raise ValueError("Do not store credentials in discovery records")
    return value


def normalize_url(value):
    value = _text(value, 2048)
    if not value:
        raise ValueError("A public URL is required")
    if "://" not in value:
        value = "https://" + value
    try:
        p = urllib.parse.urlsplit(value)
        host = (p.hostname or "").lower().rstrip(".").encode("idna").decode("ascii")
        port = p.port
    except (ValueError, UnicodeError) as exc:
        raise ValueError("Invalid public URL") from exc
    if p.scheme not in {"https", "http"} or not host or p.username or p.password or "\\" in value or any(ord(c) < 32 for c in value):
        raise ValueError("URL must be public HTTP(S) without credentials")
    if "." not in host or host.endswith((".localhost", ".local", ".internal", ".test", ".invalid")):
        raise ValueError("URL must use a public hostname")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if re.fullmatch(r"[0-9.x]+", host) or not re.fullmatch(r"[a-z0-9.-]+", host):
            raise ValueError("URL must use a public hostname")
    else:
        raise ValueError("IP literal URLs are not accepted")
    query = []
    for key, item in urllib.parse.parse_qsl(p.query, keep_blank_values=True):
        if SENSITIVE_QUERY.search(key):
            raise ValueError("Do not store authentication or personal URL parameters")
        if key.lower().startswith("utm_") or key.lower() in {"gclid", "fbclid", "msclkid"}:
            continue
        query.append((key, item))
    netloc = host + (f":{port}" if port and (p.scheme, port) not in {("http", 80), ("https", 443)} else "")
    return urllib.parse.urlunsplit((p.scheme, netloc, p.path or "/", urllib.parse.urlencode(sorted(query)), ""))


def _host(url):
    return urllib.parse.urlsplit(url).hostname.removeprefix("www.")


def _date(value):
    value = _text(value, 10)
    try:
        result = dt.date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("observed_at must be YYYY-MM-DD") from exc
    if result.isoformat() != value:
        raise ValueError("observed_at must be YYYY-MM-DD")
    return value


def normalize_priority_tier(value: Any) -> dict[str, Any] | None:
    """Validate and normalize a 7-tier link-building priority tag (1..7 or canonical slug)."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("link_priority_tier must be an integer 1-7 or a valid tier slug")
    if isinstance(value, int):
        if value not in _TIER_BY_NUM:
            raise ValueError("link_priority_tier must be an integer 1-7 or a valid tier slug")
        return dict(_TIER_BY_NUM[value])
    if isinstance(value, str):
        cleaned = value.strip().lower()
        if cleaned.isdigit() and int(cleaned) in _TIER_BY_NUM:
            return dict(_TIER_BY_NUM[int(cleaned)])
        if cleaned in _TIER_BY_SLUG:
            return dict(_TIER_BY_SLUG[cleaned])
    raise ValueError("link_priority_tier must be an integer 1-7 or a valid tier slug")


def load_vertical_packs() -> dict[str, Any]:
    path = _CATALOG_DIR / "vertical-packs.json"
    if not path.exists():
        return {"version": 1, "status": "curated_unverified", "verticals": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("verticals"), dict):
            return {"version": 1, "status": "curated_unverified", "verticals": {}}
        return data
    except (OSError, json.JSONDecodeError):
        return {"version": 1, "status": "curated_unverified", "verticals": {}}


def available_verticals() -> list[dict[str, Any]]:
    packs = load_vertical_packs().get("verticals", {})
    return [
        {"slug": slug, "label": info["label"], "description": info.get("description", ""), "count": len(info.get("candidates", []))}
        for slug, info in packs.items()
    ]


def query_catalog(query: str = "", vertical: str = "", limit: int = 10) -> dict[str, Any]:
    """Search the Flaq AI historical catalog or curated portfolio vertical directory packs."""
    q = _text(query, 120).lower()
    vert = _text(vertical, 60).lower()
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 25:
        raise ValueError("catalog limit must be an integer between 1 and 25")

    packs_doc = load_vertical_packs()
    verticals_map = packs_doc.get("verticals", {})
    vert_summary = available_verticals()

    if not vert or vert == "flaq_ai":
        catalog_path = _CATALOG_DIR / "candidates.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        candidates = [
            row for row in catalog["candidates"]
            if q in row["domain"].lower() or q in row["url"].lower()
        ]
        return {
            "candidates": candidates[:limit],
            "total": len(candidates),
            "limit": limit,
            "status": "historical_unverified",
            "source_url": catalog["source_url"],
            "source_commit": catalog["source_commit"],
            "vertical": "flaq_ai",
            "available_verticals": vert_summary,
        }

    def _enrich(slug: str, row: dict[str, Any]) -> dict[str, Any]:
        tier = normalize_priority_tier(row.get("link_priority_tier"))
        return {
            **row,
            "vertical": slug,
            "link_priority_tier": tier["slug"] if tier else None,
            "link_priority_tier_number": tier["tier"] if tier else None,
            "status": "curated_unverified",
        }

    if vert == "all":
        combined = []
        for slug, info in verticals_map.items():
            for row in info.get("candidates", []):
                if q in row["domain"].lower() or q in row["url"].lower() or q in row.get("name", "").lower() or q in row.get("notes", "").lower():
                    combined.append(_enrich(slug, row))
        catalog_path = _CATALOG_DIR / "candidates.json"
        if catalog_path.exists():
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            for row in catalog["candidates"]:
                if q in row["domain"].lower() or q in row["url"].lower():
                    combined.append({**row, "vertical": "flaq_ai", "status": "historical_unverified"})
        return {
            "candidates": combined[:limit],
            "total": len(combined),
            "limit": limit,
            "status": "curated_unverified",
            "vertical": "all",
            "available_verticals": vert_summary,
        }

    if vert not in verticals_map:
        raise ValueError("Unknown directory vertical pack")

    pack = verticals_map[vert]
    matches = [
        _enrich(vert, row)
        for row in pack.get("candidates", [])
        if q in row["domain"].lower() or q in row["url"].lower() or q in row.get("name", "").lower() or q in row.get("notes", "").lower()
    ]
    return {
        "candidates": matches[:limit],
        "total": len(matches),
        "limit": limit,
        "status": packs_doc.get("status", "curated_unverified"),
        "provenance": packs_doc.get("provenance", "operator_curated_portfolio_verticals"),
        "vertical": vert,
        "vertical_label": pack["label"],
        "available_verticals": vert_summary,
    }


class DiscoveryService:
    def __init__(self, store, fetcher=None):
        self.store = store
        self.fetcher = fetcher or fetch_public_document
        self._inspections = threading.BoundedSemaphore(1)
        self._init_db()

    def _init_db(self):
        with self.store._lock, closing(self.store._connect()) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS discovery_prospects (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, dedup_key TEXT NOT NULL, data_json TEXT NOT NULL, UNIQUE(project_id,dedup_key))")
            conn.execute("CREATE TABLE IF NOT EXISTS discovery_snapshots (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, client_request_id TEXT NOT NULL, data_json TEXT NOT NULL, UNIQUE(project_id,client_request_id))")
            conn.execute("CREATE TABLE IF NOT EXISTS discovery_opportunities (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, dedup_key TEXT NOT NULL, data_json TEXT NOT NULL, UNIQUE(project_id,dedup_key))")

    def _get(self, conn, project_id, prospect_id):
        row = conn.execute("SELECT data_json FROM discovery_prospects WHERE project_id=? AND id=?", (project_id, prospect_id)).fetchone()
        if not row:
            raise KeyError("Discovery prospect not found")
        return json.loads(row[0])

    def _save(self, conn, item):
        serialized = json.dumps(item, allow_nan=False)
        if len(serialized.encode("utf-8")) > 50000:
            raise ValueError("Prospect ledger size limit reached; preserve and export this record")
        conn.execute("UPDATE discovery_prospects SET data_json=? WHERE project_id=? AND id=?", (serialized, item["project_id"], item["id"]))

    def _version(self, item, payload):
        version = payload.get("expected_version")
        if isinstance(version, bool) or not isinstance(version, int) or version != item["version"]:
            raise ValueError("Saved prospect changed; reopen before continuing")

    def _event(self, item, action, detail):
        if len(item["events"]) >= MAX_EVENTS:
            raise ValueError("Prospect event limit reached; preserve and export this ledger")
        item["events"].append({"action": action, "at": _now(), "detail": detail})
        item["version"] += 1
        item["updated_at"] = _now()

    def _eligible(self, gates, inspection=None):
        if any(v["status"] == "fail" for v in gates.values()):
            return {"status": "ineligible", "reason": "One or more quality checks failed"}
        if gates["automation"]["status"] == "manual_only":
            return {"status": "requires_manual", "reason": "Site terms require manual handling"}
        if inspection and inspection["status"] != "reachable":
            return {"status": "requires_manual", "reason": "Resolve the recorded page-check result before approval"}
        if all(v["status"] == "pass" for v in gates.values()):
            return {"status": "eligible", "reason": "Seven evidence-backed operator checks passed; not independent certification"}
        return {"status": "requires_review", "reason": "Complete all seven checks with evidence"}

    def overview(self, project_id):
        self.store.get_project(project_id)
        with self.store._lock, closing(self.store._connect()) as conn:
            prospects = [json.loads(r[0]) for r in conn.execute("SELECT data_json FROM discovery_prospects WHERE project_id=? ORDER BY rowid DESC", (project_id,))]
            snapshots = [json.loads(r[0]) for r in conn.execute("SELECT data_json FROM discovery_snapshots WHERE project_id=? ORDER BY rowid DESC", (project_id,))]
            opportunities = [json.loads(r[0]) for r in conn.execute("SELECT data_json FROM discovery_opportunities WHERE project_id=? ORDER BY rowid DESC", (project_id,))]
        return {"project_id": project_id, "prospects": prospects, "snapshots": snapshots, "opportunities": opportunities, "gate_fields": list(GATE_FIELDS), "link_priority_tiers": [dict(t) for t in LINK_PRIORITY_TIERS], "available_verticals": available_verticals(), "limits": {"max_batch": MAX_BATCH, "max_prospects": MAX_PROSPECTS, "max_opportunities": MAX_OPPORTUNITIES, "csv_bytes": 50000, "csv_rows": 200}, "capabilities": {"columbus_connected": False, "automatic_submission": False, "recurring_collection": False}, "provenance": "operator_records_and_user_imports"}

    def queries(self, project_id, payload):
        self.store.get_project(project_id)
        topic = _text(payload.get("topic"), 120)
        market = _text(payload.get("market"), 80)
        if not topic:
            raise ValueError("Enter a topic or product category")
        topic = topic.replace('"', " ")
        suffix = (" " + market.replace('"', " ")) if market else ""
        templates = [("resource", "Resource pages", f'{topic} inurl:resources{suffix}'), ("resource", "Submission-friendly link pages", f'{topic} inurl:links "submit"{suffix}'), ("guest_post", "Contributor guidelines", f'{topic} "guest post guidelines"{suffix}'), ("guest_post", "Write for us", f'{topic} "write for us"{suffix}'), ("directory", "Relevant product directories", f'{topic} "submit" "directory"{suffix}')]
        queries = [{"kind": kind, "label": label, "query": q, "url": "https://www.google.com/search?" + urllib.parse.urlencode({"q": q})} for kind, label, q in templates]
        if payload.get("include_tier_queries") is True:
            tier_templates = [
                ("resource", "Expert quote & journalist requests", f'{topic} "expert quotes" OR "seeking experts"{suffix}', "tier_3_expert_quotes"),
                ("community", "Local meetups & industry events", f'{topic} "meetup" OR "conference" "sponsors"{suffix}', "tier_4_events_meetups"),
                ("community", "Niche podcast guesting", f'{topic} "podcast" "guest" OR "be a guest"{suffix}', "tier_5_podcasts"),
                ("resource", "Press kits & data citations", f'{topic} "statistics" OR "study" "press"{suffix}', "tier_7_press_kit_pr"),
            ]
            for kind, label, q, tier_slug in tier_templates:
                queries.append({"kind": kind, "label": label, "query": q, "url": "https://www.google.com/search?" + urllib.parse.urlencode({"q": q}), "link_priority_tier": tier_slug, "manual_only": True})
        if payload.get("include_comments") is True:
            q = f'inurl:blog "leave a reply" {topic}{suffix}'
            queries.append({"kind": "community", "label": "Community discussions (manual review only)", "query": q, "url": "https://www.google.com/search?" + urllib.parse.urlencode({"q": q}), "manual_only": True, "caveat": "Comment availability is not permission to place promotional links or evidence of ranking benefit"})
        return {"queries": queries, "scope": "search_queries_only", "executed_searches": 0}

    def save_prospect(self, project_id, payload):
        self.store.get_project(project_id)
        url = normalize_url(payload.get("url"))
        kind = _text(payload.get("kind") or "directory", 30)
        if kind not in KINDS:
            raise ValueError("Unknown prospect kind")
        alias = _text(payload.get("account_alias"), 80)
        notes = _text(payload.get("notes"), 2000)
        tier = normalize_priority_tier(payload.get("link_priority_tier"))
        # Product identity is the project, not editable brand text. Canonical route keeps meaningful query params.
        parsed = urllib.parse.urlsplit(url)
        key = hashlib.sha256(json.dumps([_host(url), project_id, alias.casefold(), parsed.path, parsed.query]).encode()).hexdigest()
        with self.store._lock, closing(self.store._connect()) as conn:
            row = conn.execute("SELECT data_json FROM discovery_prospects WHERE project_id=? AND dedup_key=?", (project_id, key)).fetchone()
            if row:
                return json.loads(row[0])
            if conn.execute("SELECT COUNT(*) FROM discovery_prospects WHERE project_id=?", (project_id,)).fetchone()[0] >= MAX_PROSPECTS:
                raise ValueError("Project prospect limit reached")
            now = _now()
            item = {"id": "pros_" + uuid.uuid4().hex[:16], "project_id": project_id, "url": url, "platform_domain": _host(url), "kind": kind, "link_priority_tier": tier["slug"] if tier else None, "link_priority_tier_number": tier["tier"] if tier else None, "account_alias": alias, "notes": notes, "version": 1, "status": "requires_review", "gates": {k: {"status": "unknown", "evidence_url": "", "note": ""} for k in GATE_FIELDS}, "reviewer": "", "reviewed_at": None, "approval": None, "inspection": None, "outcome": None, "created_at": now, "updated_at": now, "events": [{"action": "created", "at": now, "detail": "Prospect recorded; no submission performed"}], "provenance": "operator_recorded"}
            item["eligibility"] = self._eligible(item["gates"])
            conn.execute("INSERT INTO discovery_prospects VALUES (?,?,?,?)", (item["id"], project_id, key, json.dumps(item)))
            return item

    def review(self, project_id, prospect_id, payload):
        self.store.get_project(project_id)
        reviewer = _text(payload.get("reviewer"), 100)
        if not reviewer:
            raise ValueError("A reviewer is required")
        supplied = payload.get("gates")
        if not isinstance(supplied, dict) or set(supplied) != set(GATE_FIELDS):
            raise ValueError("All seven quality checks are required")
        gates = {}
        for key in GATE_FIELDS:
            value = supplied[key]
            if not isinstance(value, dict):
                raise ValueError("Each quality check must include status and evidence")
            status = value.get("status")
            if status not in {"pass", "fail", "unknown"} and not (key == "automation" and status == "manual_only"):
                raise ValueError("Invalid quality check status")
            note = _text(value.get("note"), 1000)
            evidence = normalize_url(value["evidence_url"]) if value.get("evidence_url") else ""
            if status != "unknown" and (not note or not evidence):
                raise ValueError("Pass, fail and manual-only checks require an evidence URL and note")
            gates[key] = {"status": status, "evidence_url": evidence, "note": note}
        with self.store._lock, closing(self.store._connect()) as conn:
            item = self._get(conn, project_id, prospect_id)
            self._version(item, payload)
            item.update(gates=gates, reviewer=reviewer, reviewed_at=_now(), approval=None)
            item["eligibility"] = self._eligible(gates, item["inspection"])
            item["status"] = item["outcome"]["status"] if item["outcome"] else item["eligibility"]["status"]
            self._event(item, "reviewed", {"reviewer": reviewer, "gates": gates, "approval_invalidated": True})
            self._save(conn, item)
            return item

    def _items(self, project_id, payload):
        self.store.get_project(project_id)
        items = payload.get("items")
        if not isinstance(items, list) or not 1 <= len(items) <= MAX_BATCH or any(not isinstance(x, dict) for x in items):
            raise ValueError("Select between one and ten prospects")
        ids = [x.get("id") for x in items]
        if any(not isinstance(x, str) or not x for x in ids) or len(set(ids)) != len(ids):
            raise ValueError("Prospect IDs must be unique")
        return items

    def approve(self, project_id, payload):
        selected = self._items(project_id, payload)
        reviewer = _text(payload.get("reviewer"), 100)
        if not reviewer or payload.get("acknowledge") is not True:
            raise ValueError("Reviewer and explicit manual-handoff acknowledgement are required")
        project = self.store.get_project(project_id)
        with self.store._lock, closing(self.store._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                records = [self._get(conn, project_id, x["id"]) for x in selected]
                for item, x in zip(records, selected):
                    self._version(item, x)
                    if item["eligibility"]["status"] != "eligible" or item["outcome"] or item["approval"]:
                        raise ValueError("Only eligible, unsubmitted and unapproved prospects can be approved")
                    if len(item["events"]) >= MAX_EVENTS:
                        raise ValueError("Prospect event limit reached")
                for item in records:
                    item["approval"] = {"reviewer": reviewer, "at": _now(), "review_version": item["version"], "project_snapshot": project, "scope": "manual_handoff_only"}
                    item["status"] = "approved_for_manual_submission"
                    self._event(item, "approved", {"approval": dict(item["approval"]), "scope": "Manual handoff only; no external action"})
                    self._save(conn, item)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return {"prospects": records, "submitted": 0}

    def outcome(self, project_id, prospect_id, payload):
        project = self.store.get_project(project_id)
        status = _text(payload.get("status"), 50)
        if status not in OUTCOMES:
            raise ValueError("Unknown outcome status")
        evidence = normalize_url(payload.get("evidence_url"))
        note = _text(payload.get("note"), 2000)
        if not note:
            raise ValueError("Outcome evidence needs a note")
        public_url = normalize_url(payload["public_url"]) if payload.get("public_url") else ""
        anchor = _text(payload.get("anchor"), 200)
        rel = _text(payload.get("rel"), 100)
        if status == "published" and (not public_url or not anchor or not rel):
            raise ValueError("Published listings require public URL, observed anchor and rel (use none if absent)")
        next_check = _date(payload["next_check"]) if payload.get("next_check") else None
        with self.store._lock, closing(self.store._connect()) as conn:
            item = self._get(conn, project_id, prospect_id)
            self._version(item, payload)
            approval = item["approval"] or ((item["outcome"] or {}).get("submission_approval"))
            if not approval or approval["project_snapshot"] != project:
                raise ValueError("Current product identity and manual approval are required before recording an outcome")
            previous = item["outcome"]
            if previous:
                old = previous["status"]
                if status == "submitted" or old == "removed" or (old == "published" and status != "removed"):
                    raise ValueError("Do not repeat a final submission; record an evidence-led resolution")
                if old == "outcome_unknown" and evidence == previous["evidence_url"] and note == previous["note"]:
                    raise ValueError("Resolve an unknown outcome with new evidence before advancing")
            item["outcome"] = {"status": status, "evidence_url": evidence, "note": note, "public_url": public_url, "anchor": anchor, "rel": rel, "next_check": next_check, "at": _now(), "provenance": "operator_reported_not_independently_verified", "submission_approval": approval}
            item["status"] = status
            self._event(item, "outcome_recorded", dict(item["outcome"]))
            self._save(conn, item)
            return item

    def inspect(self, project_id, payload):
        if not self._inspections.acquire(blocking=False):
            raise ValueError("A page-check batch is already running; wait for it to finish")
        try:
            return self._inspect(project_id, payload)
        finally:
            self._inspections.release()

    def _inspect(self, project_id, payload):
        selected = self._items(project_id, payload)
        with self.store._lock, closing(self.store._connect()) as conn:
            records = [self._get(conn, project_id, x["id"]) for x in selected]
            for item, x in zip(records, selected):
                self._version(item, x)
        results = []
        request_count = 0
        deadline = time.monotonic() + 60
        for original in records:
            inspection = {"at": _now(), "status": "unknown", "requested_url": original["url"], "provenance": "public_http_observation", "quality_verified": False}
            remaining = deadline - time.monotonic()
            if remaining <= 0 or request_count >= 10:
                inspection["reason"] = "Batch time or request limit reached; not requested"
            else:
                try:
                    def admit(_url):
                        nonlocal request_count
                        budget = deadline - time.monotonic()
                        if budget <= 0 or request_count >= 10:
                            raise ValueError("Batch time or request limit reached")
                        request_count += 1
                        return min(6, budget)
                    response = self.fetcher(original["url"], timeout_seconds=min(6, remaining), max_redirects=3, on_request=admit)
                    final = normalize_url(response.get("url") or original["url"])
                    code = int(response.get("status_code", 0))
                    state = "reachable" if 200 <= code < 300 else "unavailable"
                    if code in {401, 403, 406, 429} or _host(final) != _host(original["url"]):
                        state = "requires_manual"
                    inspection.update(status=state, status_code=code, final_url=final, cross_domain_redirect=_host(final) != _host(original["url"]))
                except Exception:
                    inspection["reason"] = "Page check failed; no retry or access bypass was attempted"
            with self.store._lock, closing(self.store._connect()) as conn:
                item = self._get(conn, project_id, original["id"])
                if item["version"] != original["version"]:
                    results.append(item)
                    continue
                item.update(inspection=inspection, approval=None, reviewer="", reviewed_at=None, gates={k: {"status": "unknown", "evidence_url": "", "note": ""} for k in GATE_FIELDS})
                item["eligibility"] = self._eligible(item["gates"], inspection)
                item["status"] = item["outcome"]["status"] if item["outcome"] else item["eligibility"]["status"]
                self._event(item, "page_checked", inspection)
                self._save(conn, item)
                results.append(item)
        return {"prospects": results, "max_seconds": 60, "requests": request_count, "request_cap": 10, "automatic_submission": False}

    def import_snapshot(self, project_id, payload):
        self.store.get_project(project_id)
        request_id = _text(payload.get("client_request_id"), 180)
        if not request_id:
            raise ValueError("client_request_id is required")
        with self.store._lock, closing(self.store._connect()) as conn:
            row = conn.execute("SELECT data_json FROM discovery_snapshots WHERE project_id=? AND client_request_id=?", (project_id, request_id)).fetchone()
            if row:
                return json.loads(row[0])
        source = normalize_url(payload.get("source_url"))
        date = _date(payload.get("observed_at"))
        metric = _text(payload.get("metric_kind"), 50)
        if metric not in METRICS:
            raise ValueError("Unsupported estimate metric")
        raw = _text(payload.get("csv_text"), 50000)
        if len(raw.encode("utf-8")) > 50000:
            raise ValueError("CSV is limited to 50KB")
        reader = csv.DictReader(io.StringIO(raw))
        if reader.fieldnames not in (["domain", "value"], ["domain", "value", "keyword"]):
            raise ValueError("CSV columns must be domain,value with optional keyword")
        rows, seen = [], set()
        for record in reader:
            if len(rows) >= 200:
                raise ValueError("CSV is limited to 200 rows")
            if None in record or any(v is None for v in record.values()):
                raise ValueError("CSV rows must match the declared columns")
            domain = _host(normalize_url(record["domain"]))
            keyword = _text(record.get("keyword"), 200)
            key = (domain, keyword.casefold())
            if key in seen:
                raise ValueError("Duplicate domain/keyword rows are not allowed")
            seen.add(key)
            try:
                value = float(record["value"])
            except (ValueError, TypeError) as exc:
                raise ValueError("Estimate values must be finite nonnegative numbers") from exc
            if not math.isfinite(value) or value < 0:
                raise ValueError("Estimate values must be finite nonnegative numbers")
            rows.append({"domain": domain, "value": value, "keyword": keyword})
        if not rows:
            raise ValueError("CSV needs at least one estimate row")
        with self.store._lock, closing(self.store._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                prior = [json.loads(r[0]) for r in conn.execute("SELECT data_json FROM discovery_snapshots WHERE project_id=? ORDER BY rowid DESC", (project_id,))]
                existing = next((x for x in prior if x["client_request_id"] == request_id), None)
                if existing:
                    conn.rollback()
                    return existing
                if len(prior) >= MAX_SNAPSHOTS:
                    raise ValueError("Snapshot limit reached")
                compatible = [x for x in prior if x["source_url"] == source and x["metric_kind"] == metric and x["observed_at"] < date]
                baseline = max(compatible, key=lambda x: x["observed_at"], default=None)
                comparison = {"baseline_id": baseline["id"] if baseline else None, "items": [], "scope": "same-source imported estimate changes; not causal or verified revenue"}
                if baseline:
                    before = {(x["domain"], x["keyword"].casefold()): x["value"] for x in baseline["rows"]}
                    for row in rows:
                        old = before.get((row["domain"], row["keyword"].casefold()))
                        if old is not None:
                            delta = row["value"] - old
                            percent_change = delta / old * 100 if old else None
                            if not math.isfinite(delta) or (percent_change is not None and not math.isfinite(percent_change)):
                                raise ValueError("Estimate change exceeds supported finite numeric range")
                            comparison["items"].append({**row, "before": old, "after": row["value"], "delta": delta, "percent_change": percent_change})
                item = {"id": "snap_" + uuid.uuid4().hex[:16], "project_id": project_id, "client_request_id": request_id, "source_url": source, "observed_at": date, "metric_kind": metric, "rows": rows, "comparison": comparison, "created_at": _now(), "provenance": "user_imported_estimate", "revenue_verified": False}
                conn.execute("INSERT INTO discovery_snapshots VALUES (?,?,?,?)", (item["id"], project_id, request_id, json.dumps(item, allow_nan=False)))
                conn.commit()
                return item
            except Exception:
                conn.rollback()
                raise

    def save_opportunity(self, project_id, payload):
        self.store.get_project(project_id)
        qualified = qualify_opportunity(payload, url_normalizer=normalize_url)
        if qualified["observed_at"]:
            qualified["observed_at"] = _date(qualified["observed_at"])
        expected_version = payload.get("expected_version") if isinstance(payload, dict) else None
        key = hashlib.sha256(json.dumps([project_id, qualified["normalized_keyword"]]).encode()).hexdigest()
        with self.store._lock, closing(self.store._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT data_json FROM discovery_opportunities WHERE project_id=? AND dedup_key=?", (project_id, key)).fetchone()
                now = _now()
                if row:
                    existing = json.loads(row[0])
                    if expected_version is None or isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version != existing.get("version", 1):
                        raise ValueError("Opportunity already exists; supply matching expected_version to update")
                    item = {
                        "id": existing["id"],
                        "project_id": project_id,
                        **qualified,
                        "version": existing.get("version", 1) + 1,
                        "created_at": existing["created_at"],
                        "updated_at": now,
                    }
                    conn.execute("UPDATE discovery_opportunities SET data_json=? WHERE project_id=? AND id=?", (json.dumps(item, allow_nan=False), project_id, existing["id"]))
                else:
                    if expected_version is not None:
                        raise ValueError("Opportunity not found; cannot update a missing or deleted record")
                    if conn.execute("SELECT COUNT(*) FROM discovery_opportunities WHERE project_id=?", (project_id,)).fetchone()[0] >= MAX_OPPORTUNITIES:
                        raise ValueError("Project opportunity limit reached")
                    item = {"id": "opp_" + uuid.uuid4().hex[:16], "project_id": project_id, **qualified, "version": 1, "created_at": now, "updated_at": now}
                    conn.execute("INSERT INTO discovery_opportunities VALUES (?,?,?,?)", (item["id"], project_id, key, json.dumps(item, allow_nan=False)))
                conn.commit()
                return item
            except Exception:
                conn.rollback()
                raise

    def delete_opportunity(self, project_id, opportunity_id, expected_version):
        self.store.get_project(project_id)
        if expected_version is None or isinstance(expected_version, bool) or not isinstance(expected_version, int):
            raise ValueError("expected_version is required to delete an opportunity")
        with self.store._lock, closing(self.store._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT data_json FROM discovery_opportunities WHERE project_id=? AND id=?", (project_id, opportunity_id)).fetchone()
                if not row:
                    raise KeyError("Discovery opportunity not found")
                existing = json.loads(row[0])
                if expected_version != existing.get("version", 1):
                    raise ValueError("Saved opportunity changed; reopen before deleting")
                conn.execute("DELETE FROM discovery_opportunities WHERE project_id=? AND id=?", (project_id, opportunity_id))
                conn.commit()
                return {"deleted": True, "id": opportunity_id}
            except Exception:
                conn.rollback()
                raise

    def list_opportunities(self, project_id):
        self.store.get_project(project_id)
        with self.store._lock, closing(self.store._connect()) as conn:
            items = [json.loads(r[0]) for r in conn.execute("SELECT data_json FROM discovery_opportunities WHERE project_id=? ORDER BY rowid DESC", (project_id,))]
        return {
            "project_id": project_id,
            "opportunities": items,
            "schema": {
                "funnel_stages": list(FUNNEL_STAGES),
                "serp_openness": list(SERP_OPENNESS),
                "leverage_types": list(LEVERAGE_TYPES),
                "route_decisions": list(ROUTE_DECISIONS),
                "conversion_types": list(CONVERSION_TYPES),
            },
            "provenance": "operator_qualified_no_external_fetch",
        }

    def sitemap_diff(self, project_id, payload):
        self.store.get_project(project_id)
        if not isinstance(payload, dict) or "own_urls" not in payload or "competitor_urls" not in payload:
            raise ValueError("Sitemap diff payload must include both own_urls and competitor_urls lists")
        return diff_competitor_sitemaps(payload["own_urls"], payload["competitor_urls"], url_normalizer=normalize_url)

    def cannibalization_audit(self, project_id, payload):
        self.store.get_project(project_id)
        if not isinstance(payload, dict) or "pages" not in payload:
            raise ValueError("Cannibalization payload must include a pages list")
        return audit_cannibalization(payload["pages"], url_normalizer=normalize_url)

    def export_markdown(self, project_id):
        data = self.overview(project_id)
        lines = ["# External growth opportunity ledger", "", "Operator-recorded reviews and outcomes; not independently verified. No automatic submissions or recurring checks. Traffic/payment-intent estimates are not revenue.", ""]
        for item in data["prospects"]:
            lines += [f"## {item['platform_domain']}", f"URL: {item['url']}", f"Status: {item['status']} | Version: {item['version']}"]
            if item.get("link_priority_tier"):
                lines.append(f"Priority Tier: {item['link_priority_tier']}")
            lines.append(f"Notes: {item['notes']}")
            for key, gate in item["gates"].items():
                lines.append(f"- {key}: {gate['status']} | {gate['evidence_url']} | {gate['note']}")
            lines += ["", "```json", json.dumps({"inspection": item["inspection"], "approval": item["approval"], "outcome": item["outcome"], "events": item["events"]}, indent=2).replace("```", "\u0060\u0060\u0060"), "```", ""]
        if data["opportunities"]:
            lines += ["## Qualified BOFU opportunities", "```json", json.dumps(data["opportunities"], indent=2).replace("```", "\u0060\u0060\u0060"), "```", ""]
        lines += ["## Estimate snapshots", "```json", json.dumps(data["snapshots"], indent=2).replace("```", "\u0060\u0060\u0060"), "```", ""]
        return "\n".join(lines)
