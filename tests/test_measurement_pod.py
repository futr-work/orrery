"""Tests for shared Measurement Pod client, protected migration, cutover, and rollback (#11)."""
from __future__ import annotations

import base64
from contextlib import closing
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
from tempfile import TemporaryDirectory
import threading
import unittest
import urllib.parse
import zipfile

from measurement import MeasurementService
from measurement_import import import_receipt
from measurement_pod import (
    MeasurementPodAuthError,
    MeasurementPodClient,
    MeasurementPodConfig,
    MeasurementPodVersionMismatchError,
    MeasurementUnavailableError,
    MeasurementWritesFrozenError,
    PINNED_MEASUREMENT_API_VERSION,
    build_explicit_resource_map,
    sanitize_evidence_ref,
)
from orrery import MissionStore
from scripts.migrate_measurement_pod import (
    admit_protected_snapshot,
    create_protected_snapshot,
    migrate_snapshot_to_pod,
    reconcile_snapshot_with_pod,
)
from tests.test_scan_api import InProcessOrreryServer


class _FakeMeasurementPodState:
    """In-process simulator of pods/measurement HTTP contract for deterministic unit tests."""

    def __init__(self, *, token: str = "scoped-orrery-token",
                 allowed_tenants: set[str] | None = None,
                 allow_evidence_read: bool = True,
                 version: str = PINNED_MEASUREMENT_API_VERSION, role: str = "measurement"):
        self.token = token
        self.allowed_tenants = set(allowed_tenants or {"orrery"})
        self.allow_evidence_read = allow_evidence_read
        self.version = version
        self.role = role
        self.force_500 = False
        self.force_oversized = False
        self.redirect_to: str | None = None
        self.resources: dict[tuple[str, str], dict] = {}
        self.definitions: dict[tuple[str, str, str], dict] = {}
        self.runs: dict[tuple[str, str], dict] = {}
        self.evidence: dict[tuple[str, str], dict] = {}
        self.observations: dict[tuple[str, str], dict] = {}
        self.coverage: dict[tuple[str, str, str, str, str], dict] = {}
        self.events: list[dict] = []
        self._lock = threading.RLock()

    def _auth_ok(self, auth_header: str | None, tenant_id: str, *, action: str = "read") -> tuple[int, str | None]:
        if not auth_header or not auth_header.startswith("Bearer "):
            return 401, "unauthorized"
        presented = auth_header.split(" ", 1)[1]
        if presented != self.token:
            return 401, "unauthorized"
        if tenant_id not in self.allowed_tenants:
            return 403, "forbidden"
        if action == "evidence:read" and not self.allow_evidence_read:
            return 403, "forbidden: evidence:read required"
        return 200, None


def _start_fake_pod(state: _FakeMeasurementPodState):
    class PodHandler(BaseHTTPRequestHandler):
        def log_message(self, _fmt, *_args):
            pass

        def _send(self, code: int, body: dict | bytes):
            raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if state.redirect_to:
                self.send_response(302)
                self.send_header("Location", state.redirect_to)
                self.end_headers()
                return
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)
            if state.force_500:
                self._send(500, {"error": "PRIVATE_UPSTREAM_500_DETAIL"})
                return
            if state.force_oversized:
                self._send(200, b"{" + b" " * 20480 + b"}")
                return
            if path == "/health":
                self._send(200, {"status": "healthy", "mcpVersion": state.version, "role": state.role, "codeMode": True})
                return
            tenant_id = (qs.get("tenantId") or [""])[0]
            action = "evidence:read" if path.startswith("/api/measurement/evidence/") else "read"
            code, err = state._auth_ok(self.headers.get("Authorization"), tenant_id, action=action)
            if err:
                self._send(code, {"error": err})
                return
            with state._lock:
                if path == "/api/measurement/coverage":
                    rid = (qs.get("resourceId") or [None])[0]
                    items = [
                        v for (t, r, *_), v in state.coverage.items()
                        if t == tenant_id and (rid is None or r == rid)
                    ]
                    self._send(200, {"items": items, "limit": 500, "offset": 0})
                    return
                if path == "/api/measurement/events":
                    since = int((qs.get("sinceCursor") or ["0"])[0])
                    evs = [e for e in state.events if e["tenantId"] == tenant_id and e["cursor"] > since]
                    next_cur = evs[-1]["cursor"] if evs else since
                    self._send(200, {"tenantId": tenant_id, "sinceCursor": since, "nextCursor": next_cur, "events": evs})
                    return
                if path == "/api/measurement/series":
                    rid = (qs.get("resourceId") or [""])[0]
                    mid = (qs.get("metricId") or [""])[0]
                    offset = int((qs.get("offset") or ["0"])[0])
                    limit = int((qs.get("limit") or ["100"])[0])
                    pts = [
                        o for o in state.observations.values()
                        if o["tenantId"] == tenant_id and o["resourceId"] == rid and o["metricId"] == mid
                    ]
                    comp_keys = sorted({f"{o['comparabilityKey']}|source={o['source']}" for o in pts})
                    comparable = len(comp_keys) <= 1
                    body = {
                        "tenantId": tenant_id,
                        "resourceId": rid,
                        "metricId": mid,
                        "comparable": comparable,
                        "comparabilityKeys": comp_keys,
                        "points": pts[offset : offset + limit],
                        "total": len(pts),
                        "limit": limit,
                        "offset": offset,
                    }
                    if not comparable:
                        body["incompatibilityReason"] = "Multiple incompatible metric definition versions or sources present"
                    self._send(200, body)
                    return
                if path.startswith("/api/measurement/evidence/"):
                    ev_id = urllib.parse.unquote(path.split("/api/measurement/evidence/", 1)[1])
                    ev = state.evidence.get((tenant_id, ev_id))
                    if not ev:
                        self._send(404, {"error": "not found"})
                        return
                    self._send(200, ev)
                    return
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if state.redirect_to:
                self.send_response(307)
                self.send_header("Location", state.redirect_to)
                self.end_headers()
                return
            if state.force_500:
                self._send(500, {"error": "PRIVATE_UPSTREAM_500_DETAIL"})
                return
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            tenant_id = str(payload.get("tenantId") or "")
            code, err = state._auth_ok(self.headers.get("Authorization"), tenant_id, action="write")
            if err:
                self._send(code, {"error": err})
                return
            path = urllib.parse.urlsplit(self.path).path
            with state._lock:
                if path == "/api/measurement/resources":
                    state.resources[(tenant_id, payload["resourceId"])] = payload
                    self._send(201, {**payload, "entityUrn": f"site:{tenant_id}:{payload['resourceId']}"})
                    return
                if path == "/api/measurement/definitions":
                    key = (tenant_id, payload["metricId"], payload["version"])
                    state.definitions[key] = payload
                    self._send(201, payload)
                    return
                if path == "/api/measurement/runs":
                    key = (tenant_id, payload["idempotencyKey"])
                    if key in state.runs:
                        self._send(200, {**state.runs[key], "existing": True})
                        return
                    state.runs[key] = payload
                    self._send(201, {**payload, "existing": False})
                    return
                if path.endswith("/attempts"):
                    self._send(201, {"attemptId": "att_1", **payload})
                    return
                if path == "/api/measurement/ingest":
                    ev = payload["evidence"]
                    obs_list = payload["observations"]
                    staged = []
                    replayed = 0
                    for o in obs_list:
                        defn = state.definitions.get((tenant_id, o["metricId"], o["definitionVersion"]))
                        if not defn:
                            self._send(400, {"error": "UPSTREAM_SECRET_LEAK_400"})
                            return
                        digest = hashlib.sha256(
                            json.dumps(
                                {
                                    "metricId": o["metricId"],
                                    "definitionVersion": o["definitionVersion"],
                                    "windowStart": o["windowStart"],
                                    "windowEnd": o["windowEnd"],
                                    "dimensions": o["dimensions"],
                                    "valueNum": o.get("valueNum"),
                                    "valueText": o.get("valueText"),
                                    "numerator": o.get("numerator"),
                                    "denominator": o.get("denominator"),
                                    "evidenceSha256": ev["sha256"],
                                },
                                sort_keys=True,
                            ).encode("utf-8")
                        ).hexdigest()
                        ikey = (tenant_id, o["idempotencyKey"])
                        existing = state.observations.get(ikey)
                        if existing is not None:
                            if existing["_digest"] != digest:
                                self._send(409, {"error": "UPSTREAM_SECRET_LEAK_409"})
                                return
                            replayed += 1
                            continue
                        staged.append((ikey, {
                            "obsId": f"obs_{len(state.observations) + len(staged) + 1}",
                            "tenantId": tenant_id,
                            "resourceId": payload["resourceId"],
                            "source": payload["source"],
                            "runId": payload["runId"],
                            "evidenceId": ev["evidenceId"],
                            "metricId": o["metricId"],
                            "definitionVersion": o["definitionVersion"],
                            "comparabilityKey": defn["comparabilityKey"],
                            "windowStart": o["windowStart"],
                            "windowEnd": o["windowEnd"],
                            "windowTz": o["windowTz"],
                            "grain": o["grain"],
                            "dimensions": o["dimensions"],
                            "valueNum": o.get("valueNum"),
                            "valueText": o.get("valueText"),
                            "numerator": o.get("numerator"),
                            "denominator": o.get("denominator"),
                            "exclusions": o.get("exclusions"),
                            "interpretationVersion": o["interpretationVersion"],
                            "sourceRevision": o.get("sourceRevision", 1),
                            "sourceAsOf": o["sourceAsOf"],
                            "_digest": digest,
                        }))
                    state.evidence[(tenant_id, ev["evidenceId"])] = {
                        **ev,
                        "tenantId": tenant_id,
                        "resourceId": payload["resourceId"],
                    }
                    for ikey, rec in staged:
                        state.observations[ikey] = rec
                    if payload.get("coverage"):
                        cov = payload["coverage"]
                        state.coverage[(tenant_id, payload["resourceId"], payload["source"], payload["windowStart"], payload["windowEnd"])] = {
                            "tenantId": tenant_id,
                            "resourceId": payload["resourceId"],
                            "source": payload["source"],
                            "windowStart": payload["windowStart"],
                            "windowEnd": payload["windowEnd"],
                            **cov,
                        }
                    if staged:
                        state.events.append({
                            "cursor": len(state.events) + 1,
                            "tenantId": tenant_id,
                            "resourceId": payload["resourceId"],
                            "eventType": "observation.recorded",
                        })
                    self._send(200, {
                        "runId": payload["runId"],
                        "evidenceId": ev["evidenceId"],
                        "inserted": len(staged),
                        "replayedNoop": replayed,
                        "coverageStatus": (payload.get("coverage") or {}).get("status"),
                    })
                    return
            self._send(404, {"error": "not found"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), PodHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_port}"


def _sample_gsc_zip(domain: str = "callfinix.com") -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr(
            "Chart.csv",
            "Date,Clicks,Impressions,CTR,Position\n"
            "2026-11-02,1,10,10%,4\n2026-11-03,0,5,0%,5\n2026-11-04,2,10,20%,3\n"
            "2026-11-05,0,5,0%,6\n2026-11-06,1,10,10%,4\n2026-11-07,0,5,0%,5\n2026-11-08,1,5,20%,3\n"
            "2026-11-09,2,20,10%,3\n2026-11-10,1,10,10%,4\n2026-11-11,0,10,0%,5\n"
            "2026-11-12,1,10,10%,4\n2026-11-13,2,20,10%,3\n2026-11-14,0,10,0%,5\n2026-11-15,1,20,5%,4\n",
        )
        archive.writestr("Pages.csv", f"Top pages,Clicks,Impressions,CTR,Position\nhttps://{domain}/,12,150,8%,4\n")
        archive.writestr("Queries.csv", f"Top queries,Clicks,Impressions,CTR,Position\n{domain},12,150,8%,4\n")
        archive.writestr("Filters.csv", "Filter,Value\nSearch type,Web\n")
    return stream.getvalue()


class MeasurementPodClientAndMigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name)
        self.store = MissionStore(self.data_dir)
        self.pod_state = _FakeMeasurementPodState()
        self.pod_server, self.pod_url = _start_fake_pod(self.pod_state)
        self.addCleanup(self.pod_server.server_close)
        self.addCleanup(self.pod_server.shutdown)
        self.resource_map = build_explicit_resource_map(
            {"callfinix.com", "mediwells.com", "quoteotter.com"},
            tenant_id="orrery",
        )
        self.pod_config = MeasurementPodConfig(
            base_url=self.pod_url,
            bearer_token="scoped-orrery-token",
            resource_map=self.resource_map,
            tenant_id="orrery",
            allow_loopback_http=True,
        )
        self.pod_client = MeasurementPodClient(self.pod_config)

    def test_config_validation_tls_and_explicit_mapping_fail_closed(self):
        # Plain http disallowed without allow_loopback_http or on non-loopback host
        with self.assertRaises(ValueError):
            MeasurementPodConfig(base_url=self.pod_url, bearer_token="tok", resource_map=self.resource_map)
        with self.assertRaises(ValueError):
            MeasurementPodConfig(
                base_url="http://example.com", bearer_token="tok",
                resource_map=self.resource_map, allow_loopback_http=True,
            )
        with self.assertRaises(ValueError):
            MeasurementPodConfig(base_url="https://user:pass@pod.example", bearer_token="tok", resource_map=self.resource_map)
        with self.assertRaises(ValueError):
            MeasurementPodConfig(base_url=self.pod_url, bearer_token="", resource_map=self.resource_map, allow_loopback_http=True)
        # Empty resource map disallowed (no hostname-only tenant fallback)
        with self.assertRaises(ValueError):
            MeasurementPodConfig(base_url=self.pod_url, bearer_token="tok", resource_map={}, allow_loopback_http=True)
        # Unmapped domain fails closed
        with self.assertRaisesRegex(ValueError, "not mapped"):
            self.pod_config.resolve_resource("unmapped.org")

    def test_redirect_blocked_without_disclosing_bearer_token(self):
        captured_headers: list[str | None] = []

        class SinkHandler(BaseHTTPRequestHandler):
            def log_message(self, _fmt, *_args):
                pass

            def do_GET(self):
                captured_headers.append(self.headers.get("Authorization"))
                self.send_response(200)
                self.end_headers()

        sink = ThreadingHTTPServer(("127.0.0.1", 0), SinkHandler)
        threading.Thread(target=sink.serve_forever, daemon=True).start()
        self.addCleanup(sink.server_close)
        self.addCleanup(sink.shutdown)

        self.pod_state.redirect_to = f"http://127.0.0.1:{sink.server_port}/steal"
        with self.assertRaisesRegex(MeasurementUnavailableError, "redirect"):
            self.pod_client.query_coverage("orrery", _verify=False)
        self.assertEqual(captured_headers, [], "redirect target must never receive a request or Authorization header")
        self.pod_state.redirect_to = None

    def test_all_nine_metrics_unknown_rate_sanitized_paths_and_atomic_conflicts(self):
        svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        shared_ev = "sha256:" + "a" * 64
        batch = [
            {"domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property", "method": "gsc:web",
             "start_date": "2026-11-01", "end_date": "2026-11-07", "run_id": "r1", "numerator": 0, "evidence": shared_ev},
            {"domain": "callfinix.com", "metric": "gsc_impressions", "scope": "Property", "method": "gsc:web",
             "start_date": "2026-11-01", "end_date": "2026-11-07", "run_id": "r1", "numerator": 10, "evidence": shared_ev},
            {"domain": "callfinix.com", "metric": "gsc_ctr", "scope": "Property", "method": "gsc:web",
             "start_date": "2026-11-01", "end_date": "2026-11-07", "run_id": "r1", "numerator": 0, "denominator": 10, "evidence": shared_ev},
            {"domain": "callfinix.com", "metric": "gsc_position", "scope": "Property", "method": "gsc:web",
             "start_date": "2026-11-01", "end_date": "2026-11-07", "run_id": "r1", "numerator": 22.5, "denominator": 5, "evidence": shared_ev},
            {"domain": "callfinix.com", "metric": "gsc_indexed", "scope": "https://callfinix.com/", "method": "url_inspection",
             "start_date": "2026-11-01", "end_date": "2026-11-01", "run_id": "r2", "numerator": 1, "denominator": 1, "evidence": shared_ev},
            {"domain": "callfinix.com", "metric": "aeo_retrieval", "scope": "Q1", "method": "model-a",
             "start_date": "2026-11-01", "end_date": "2026-11-01", "run_id": "r3", "numerator": 1, "denominator": 1, "evidence": shared_ev},
            {"domain": "callfinix.com", "metric": "aeo_mention", "scope": "Q1", "method": "model-a",
             "start_date": "2026-11-01", "end_date": "2026-11-01", "run_id": "r3", "numerator": 1, "denominator": 1, "evidence": shared_ev},
            {"domain": "callfinix.com", "metric": "aeo_citation", "scope": "Q1", "method": "model-a",
             "start_date": "2026-11-01", "end_date": "2026-11-01", "run_id": "r3", "numerator": 0, "denominator": 1, "evidence": shared_ev},
            {"domain": "callfinix.com", "metric": "signup_click_rate", "scope": "cta:hero", "method": "posthog",
             "start_date": "2026-11-01", "end_date": "2026-11-07", "run_id": "r4", "numerator": 0, "denominator": 0, "evidence": shared_ev},
        ]
        self.assertEqual(svc.record_many(batch), {"inserted": 9, "duplicates": 0})
        self.assertEqual(svc.record_many(batch), {"inserted": 0, "duplicates": 9})

        # Private filesystem path evidence is sanitized to opaque handle (never leaked to pod or browser)
        svc.record({
            "domain": "mediwells.com", "metric": "signup_click_rate", "scope": "cta:private",
            "method": "posthog", "start_date": "2026-11-01", "end_date": "2026-11-07",
            "run_id": "r-priv", "numerator": 0, "denominator": 0,
            "evidence": "/Users/admin/private/secret-customer-export.csv",
        })
        overview = svc.overview()
        serialized = json.dumps(overview)
        self.assertNotIn("/Users/admin/private/secret-customer-export.csv", serialized)
        for obs in self.pod_state.observations.values():
            self.assertNotIn("/Users/admin/private/secret-customer-export.csv", json.dumps(obs))

        # Unknown denominator=0 rate is never labeled coverage 'zero'
        mw = next(p for p in overview["properties"] if p["domain"] == "mediwells.com")
        mw_series = mw["series"][0]
        self.assertIsNone(mw_series["value"])
        self.assertEqual(mw_series["value_status"], "unknown")
        self.assertEqual(mw_series["coverage_status"], "not-collected")

        # Multi-group conflict (different run_ids or chunks) leaves ZERO new committed observations
        before_count = len(self.pod_state.observations)
        with self.assertRaisesRegex(ValueError, "conflicting replay") as ctx:
            svc.record_many([
                {**batch[4], "scope": "https://callfinix.com/new-page", "run_id": "r-new"},
                {**batch[4], "numerator": 0},
            ])
        self.assertNotIn("UPSTREAM_SECRET_LEAK_409", str(ctx.exception))
        self.assertEqual(len(self.pod_state.observations), before_count)

        # Multi-chunk conflict via allow_multi_group=True also commits ZERO new rows
        small_chunk_client = MeasurementPodClient(MeasurementPodConfig(
            base_url=self.pod_url, bearer_token="scoped-orrery-token",
            resource_map=self.resource_map, tenant_id="orrery",
            batch_size=1, allow_loopback_http=True,
        ))
        with self.assertRaisesRegex(ValueError, "conflicting replay"):
            small_chunk_client.record_receipts(
                [
                    ("callfinix.com", "gsc_indexed", "https://callfinix.com/chunk1", "url_inspection",
                     "2026-11-02", "2026-11-02", "r-c1", 1, 1, shared_ev),
                    ("callfinix.com", "gsc_indexed", "https://callfinix.com/", "url_inspection",
                     "2026-11-01", "2026-11-01", "r2", 0, 1, shared_ev),
                ],
                allow_multi_group=True,
            )
        self.assertEqual(len(self.pod_state.observations), before_count)

    def test_stage_before_publish_and_scoped_evidence_download_authorization(self):
        svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        zip_bytes = _sample_gsc_zip("callfinix.com")
        digest = hashlib.sha256(zip_bytes).hexdigest()

        # Capacity refusal during local staging happens BEFORE pod write -> 0 pod observations committed
        svc.max_db_bytes = 1
        with self.assertRaisesRegex(ValueError, "capacity"):
            import_receipt(svc, zip_bytes, "gsc", "callfinix.com", "https://callfinix.com/")
        self.assertEqual(len(self.pod_state.observations), 0)
        self.assertIsNone(svc.source(digest))
        svc.max_db_bytes = None

        # Pod outage during publish rolls back uncommitted local staged bytes
        self.pod_state.force_500 = True
        with self.assertRaises(MeasurementUnavailableError):
            import_receipt(svc, zip_bytes, "gsc", "callfinix.com", "https://callfinix.com/")
        with closing(self.store._connect()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM measurement_sources").fetchone()[0], 0)
        self.pod_state.force_500 = False

        # Healthy import commits both staged bytes + ownership + pod observations
        res = import_receipt(svc, zip_bytes, "gsc", "callfinix.com", "https://callfinix.com/")
        self.assertGreater(res["inserted"], 0)
        self.assertEqual(svc.source(digest), (zip_bytes, "zip"))

        # Without evidence:read permission on the pod, raw download fails closed (403)
        self.pod_state.allow_evidence_read = False
        with self.assertRaises(MeasurementPodAuthError):
            svc.source(digest)
        self.pod_state.allow_evidence_read = True

    def test_multi_tenant_mapping_consistent_across_reads_and_writes(self):
        self.pod_state.allowed_tenants = {"tenant-a", "tenant-b"}
        rmap = {
            "callfinix.com": build_explicit_resource_map(["callfinix.com"], tenant_id="tenant-a")["callfinix.com"],
            "mediwells.com": build_explicit_resource_map(["mediwells.com"], tenant_id="tenant-b")["mediwells.com"],
        }
        client = MeasurementPodClient(MeasurementPodConfig(
            base_url=self.pod_url, bearer_token="scoped-orrery-token",
            resource_map=rmap, tenant_id="tenant-a", allow_loopback_http=True,
        ))
        svc = MeasurementService(self.store, authority="pod", pod_client=client)
        svc.record({
            "domain": "mediwells.com", "metric": "gsc_clicks", "scope": "Property",
            "method": "gsc:web", "start_date": "2026-11-01", "end_date": "2026-11-07",
            "run_id": "t-b-1", "numerator": 7, "evidence": "sha256:" + "c" * 64,
        })
        ov = svc.overview()
        mw = next(p for p in ov["properties"] if p["domain"] == "mediwells.com")
        self.assertEqual(mw["series"][0]["value"], 7)
        self.assertEqual(ov["tenants"], ["tenant-a", "tenant-b"])

    def test_version_revalidation_detects_mid_session_pod_upgrade(self):
        svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        svc.record({
            "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property",
            "method": "gsc:web", "start_date": "2026-11-01", "end_date": "2026-11-07",
            "run_id": "v-ok", "numerator": 1, "evidence": "sha256:" + "d" * 64,
        })
        # Pod changes to incompatible version mid-session -> next write & read MUST fail closed
        self.pod_state.version = "2099-01-01"
        with self.assertRaises(MeasurementPodVersionMismatchError):
            svc.record({
                "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property",
                "method": "gsc:web", "start_date": "2026-11-08", "end_date": "2026-11-14",
                "run_id": "v-bad", "numerator": 2, "evidence": "sha256:" + "d" * 64,
            })
        with self.assertRaises(MeasurementPodVersionMismatchError):
            svc.overview()
        self.pod_state.version = PINNED_MEASUREMENT_API_VERSION

    def test_snapshot_safety_digest_admission_stored_value_reconciliation_and_real_rollback(self):
        local_svc = MeasurementService(self.store, authority="local")
        zip_bytes = _sample_gsc_zip("callfinix.com")
        import_receipt(local_svc, zip_bytes, "gsc", "callfinix.com", "https://callfinix.com/")
        local_svc.record({
            "domain": "callfinix.com", "metric": "gsc_indexed", "scope": "https://callfinix.com/",
            "method": "url_inspection", "start_date": "2026-11-15", "end_date": "2026-11-15",
            "run_id": "idx-1", "numerator": 1, "denominator": 1, "evidence": "inspect-receipt",
        })
        pre_overview = local_svc.overview()
        live_db = self.data_dir / "orrery.sqlite3"
        live_sha_before = hashlib.sha256(live_db.read_bytes()).hexdigest()

        snap_path = self.data_dir / "protected-snapshot.sqlite3"
        manifest_path = self.data_dir / "snapshot-manifest.json"

        # 1. Refuses aliasing source == dest or manifest == source
        with self.assertRaisesRegex(ValueError, "aliases"):
            create_protected_snapshot(live_db, live_db, manifest_path)
        with self.assertRaisesRegex(ValueError, "aliases"):
            create_protected_snapshot(live_db, snap_path, live_db)
        self.assertEqual(hashlib.sha256(live_db.read_bytes()).hexdigest(), live_sha_before)

        # 2. Creates fresh mode-0600 snapshot + manifest and refuses overwriting existing files
        manifest = create_protected_snapshot(live_db, snap_path, manifest_path)
        self.assertEqual(stat.S_IMODE(snap_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(manifest_path.stat().st_mode), 0o600)
        with self.assertRaises(FileExistsError):
            create_protected_snapshot(live_db, snap_path, self.data_dir / "m2.json")
        with self.assertRaises(FileExistsError):
            create_protected_snapshot(live_db, self.data_dir / "s2.sqlite3", manifest_path)

        # 3. Digest-bound admission rejects live DB or tampered manifest
        with self.assertRaisesRegex(ValueError, "live source"):
            admit_protected_snapshot(live_db, manifest_path)
        bad_manifest = self.data_dir / "bad-manifest.json"
        bad_manifest.write_text(json.dumps({**manifest, "sha256": "0" * 64}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            admit_protected_snapshot(snap_path, bad_manifest)

        # 4. Migrate & reconcile (must pass cleanly)
        mig = migrate_snapshot_to_pod(snap_path, manifest_path, self.pod_client, verify_replay=True)
        self.assertTrue(mig["reconciliation"]["reconciled"], mig)
        self.assertEqual(mig["reconciliation"]["evidence_link_mismatches"], 0)
        self.assertEqual(mig["reconciliation"]["verified_evidence_handles"], 1)

        # 5. Tampering stored valueText in pod MUST fail reconciliation
        ctr_obs = next(o for o in self.pod_state.observations.values() if o["metricId"] == "gsc_ctr")
        orig_val_text = ctr_obs["valueText"]
        ctr_obs["valueText"] = "999"
        tampered = reconcile_snapshot_with_pod(snap_path, manifest_path, self.pod_client)
        self.assertFalse(tampered["reconciled"])
        self.assertEqual(tampered["value_mismatches"], 1)
        ctr_obs["valueText"] = orig_val_text

        # 6. Post-cutover writes land ONLY in pod, and real immutable snapshot rollback restores pre-cutover state
        pod_svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        pod_svc.record({
            "domain": "callfinix.com", "metric": "gsc_indexed", "scope": "https://callfinix.com/post-cutover",
            "method": "url_inspection", "start_date": "2026-11-16", "end_date": "2026-11-16",
            "run_id": "idx-post", "numerator": 1, "denominator": 1, "evidence": "post-ev",
        })
        rollback_dir = self.data_dir / "rollback-restore"
        rollback_dir.mkdir()
        shutil.copy2(snap_path, rollback_dir / "orrery.sqlite3")
        rollback_svc = MeasurementService(MissionStore(rollback_dir), authority="local", freeze_writes=True)
        self.assertEqual(rollback_svc.overview()["weekly_search"], pre_overview["weekly_search"])
        # Snapshot itself was never mutated
        self.assertEqual(admit_protected_snapshot(snap_path, manifest_path)["sha256"], manifest["sha256"])

    def test_incompatible_series_blocks_weekly_search_and_deltas(self):
        svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        svc.record({
            "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property",
            "method": "GSC Chart.csv | https://callfinix.com/ | Search type=Web | Mon-Sun",
            "start_date": "2026-11-02", "end_date": "2026-11-08",
            "run_id": "gsc-1", "numerator": 5, "evidence": "sha256:" + "e" * 64,
        })
        self.pod_state.observations[("orrery", "synthetic-incompat")] = {
            "obsId": "obs_incompat",
            "tenantId": "orrery",
            "resourceId": "site:callfinix.com",
            "source": "bing_webmaster",
            "runId": "orrery:callfinix.com:bing-1",
            "evidenceId": "ev_bing",
            "metricId": "gsc_clicks",
            "definitionVersion": "2.0.0",
            "comparabilityKey": "orrery:gsc_clicks:v2:bing",
            "windowStart": "2026-11-09",
            "windowEnd": "2026-11-15",
            "windowTz": "UTC",
            "grain": "window",
            "dimensions": {
                "scope": "Property",
                "method": "GSC Chart.csv | https://callfinix.com/ | Search type=Web | Mon-Sun",
                "run_id": "bing-1",
                "legacy_context": "unknown",
                "evidence_ref": sanitize_evidence_ref("ev-2"),
                "value_status": "measured",
            },
            "valueNum": 9,
            "valueText": None,
            "numerator": 9,
            "denominator": None,
            "exclusions": None,
            "interpretationVersion": "v2",
            "sourceRevision": 1,
            "sourceAsOf": "2026-11-15T00:00:00Z",
            "_digest": "x",
        }
        overview = svc.overview()
        prop = next(p for p in overview["properties"] if p["domain"] == "callfinix.com")
        series = next(s for s in prop["series"] if s["metric"] == "gsc_clicks")
        self.assertFalse(series["comparable"])
        self.assertIsNone(series["delta"])
        self.assertIsNone(series["previous"])
        weekly_cf = next(p for p in overview["weekly_search"]["properties"] if p["domain"] == "callfinix.com")
        self.assertEqual(weekly_cf["status"], "incompatible")
        self.assertIsNone(weekly_cf["clicks"])

    def test_http_api_503_outage_403_evidence_denial_and_credential_isolation(self):
        env_keys = (
            "ORRERY_MEASUREMENT_AUTHORITY", "ORRERY_MEASUREMENT_POD_URL",
            "ORRERY_MEASUREMENT_POD_TOKEN", "ORRERY_MEASUREMENT_RESOURCE_MAP",
            "ORRERY_MEASUREMENT_ALLOW_LOOPBACK_HTTP",
        )
        backup = {k: os.environ.get(k) for k in env_keys}
        os.environ["ORRERY_MEASUREMENT_AUTHORITY"] = "pod"
        os.environ["ORRERY_MEASUREMENT_POD_URL"] = self.pod_url
        os.environ["ORRERY_MEASUREMENT_POD_TOKEN"] = "scoped-orrery-token"
        os.environ["ORRERY_MEASUREMENT_ALLOW_LOOPBACK_HTTP"] = "1"
        os.environ["ORRERY_MEASUREMENT_RESOURCE_MAP"] = json.dumps({
            "callfinix.com": {"tenantId": "orrery", "resourceId": "site:callfinix.com"},
            "mediwells.com": {"tenantId": "orrery", "resourceId": "site:mediwells.com"},
            "quoteotter.com": {"tenantId": "orrery", "resourceId": "site:quoteotter.com"},
        })
        try:
            http = InProcessOrreryServer(self)
            http.start()
            self.addCleanup(http.cleanup)
            self.addCleanup(http.stop)

            boot = http.get("/api/bootstrap")
            self.assertEqual(boot.status, 200)
            self.assertEqual(boot.json["capabilities"]["measurement_authority"], "pod")
            self.assertNotIn("scoped-orrery-token", boot.body.decode("utf-8"))

            zip_bytes = _sample_gsc_zip("callfinix.com")
            digest = hashlib.sha256(zip_bytes).hexdigest()
            imp = http.post("/api/measurement/import", {
                "kind": "gsc", "domain": "callfinix.com", "property": "https://callfinix.com/",
                "filename": "search.zip", "data": base64.b64encode(zip_bytes).decode("ascii"),
            })
            self.assertEqual(imp.status, 200, imp.body)

            # Authorized raw evidence download succeeds
            dl_ok = http.get(f"/api/measurement/evidence/{digest}")
            self.assertEqual(dl_ok.status, 200)
            self.assertEqual(dl_ok.body, zip_bytes)

            # Without evidence:read grant on pod, download returns 403 (never leaks bytes)
            self.pod_state.allow_evidence_read = False
            dl_denied = http.get(f"/api/measurement/evidence/{digest}")
            self.assertEqual(dl_denied.status, 403)
            self.pod_state.allow_evidence_read = True

            # Pod outage surfaces explicit 503 unavailable (never empty 200)
            self.pod_state.force_500 = True
            err = http.get("/api/measurement")
            self.assertEqual(err.status, 503)
            self.assertEqual(err.json["status"], "unavailable")
            self.assertNotIn("scoped-orrery-token", err.body.decode("utf-8"))
            self.assertNotIn("PRIVATE_UPSTREAM_500_DETAIL", err.body.decode("utf-8"))
        finally:
            for k, v in backup.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
