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
    ORRERY_METRIC_DEFINITIONS,
    PINNED_MEASUREMENT_API_VERSION,
)
from orrery import MissionStore
from scripts.migrate_measurement_pod import (
    create_protected_snapshot,
    migrate_snapshot_to_pod,
    reconcile_snapshot_with_pod,
)
from tests.test_scan_api import InProcessOrreryServer


class _FakeMeasurementPodState:
    """In-process reference simulator of pods/measurement HTTP contract for deterministic unit tests."""

    def __init__(self, *, token: str = "scoped-orrery-token", tenant: str = "orrery",
                 version: str = PINNED_MEASUREMENT_API_VERSION, role: str = "measurement"):
        self.token = token
        self.tenant = tenant
        self.version = version
        self.role = role
        self.force_500 = False
        self.force_oversized = False
        self.resources: dict[tuple[str, str], dict] = {}
        self.definitions: dict[tuple[str, str, str], dict] = {}
        self.runs: dict[tuple[str, str], dict] = {}
        self.evidence: dict[tuple[str, str], dict] = {}
        self.observations: dict[tuple[str, str], dict] = {}
        self.coverage: dict[tuple[str, str, str, str, str], dict] = {}
        self.events: list[dict] = []
        self._lock = threading.RLock()

    def _auth_ok(self, auth_header: str | None, tenant_id: str) -> tuple[int, str | None]:
        if not auth_header or not auth_header.startswith("Bearer "):
            return 401, "unauthorized"
        presented = auth_header.split(" ", 1)[1]
        if presented != self.token:
            return 401, "unauthorized"
        if tenant_id != self.tenant:
            return 403, "forbidden"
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
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)
            if state.force_500:
                self._send(500, {"error": "simulated pod outage"})
                return
            if state.force_oversized:
                self._send(200, b"{" + b" " * 20480 + b"}")
                return
            if path == "/health":
                self._send(200, {"status": "healthy", "mcpVersion": state.version, "role": state.role, "codeMode": True})
                return
            tenant_id = (qs.get("tenantId") or [""])[0]
            code, err = state._auth_ok(self.headers.get("Authorization"), tenant_id)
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
            if state.force_500:
                self._send(500, {"error": "simulated pod outage"})
                return
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            tenant_id = str(payload.get("tenantId") or "")
            code, err = state._auth_ok(self.headers.get("Authorization"), tenant_id)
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
                if path == "/api/measurement/ingest":
                    ev = payload["evidence"]
                    obs_list = payload["observations"]
                    # Check all observations atomically before mutating state
                    staged = []
                    replayed = 0
                    for o in obs_list:
                        defn = state.definitions.get((tenant_id, o["metricId"], o["definitionVersion"]))
                        if not defn:
                            self._send(400, {"error": f"Unknown definition {o['metricId']}@{o['definitionVersion']}"})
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
                                self._send(409, {"error": "Observation idempotencyKey conflicts with existing digest"})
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
                    state.evidence[(tenant_id, ev["evidenceId"])] = ev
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
        self.pod_config = MeasurementPodConfig(
            base_url=self.pod_url,
            bearer_token="scoped-orrery-token",
            tenant_id="orrery",
        )
        self.pod_client = MeasurementPodClient(self.pod_config)

    def test_config_validation_fails_closed(self):
        with self.assertRaises(ValueError):
            MeasurementPodConfig(base_url="ftp://bad.local", bearer_token="tok")
        with self.assertRaises(ValueError):
            MeasurementPodConfig(base_url="https://user:pass@pod.example", bearer_token="tok")
        with self.assertRaises(ValueError):
            MeasurementPodConfig(base_url=self.pod_url, bearer_token="")
        with self.assertRaises(ValueError):
            MeasurementService.from_env(self.store, {"ORRERY_MEASUREMENT_AUTHORITY": "bogus"})
        with self.assertRaises(ValueError):
            MeasurementService.from_env(self.store, {"ORRERY_MEASUREMENT_AUTHORITY": "pod"})

    def test_all_nine_metrics_including_indexed_and_signup_click_rate_round_trip(self):
        svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        batch = [
            {"domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property", "method": "gsc:web",
             "start_date": "2026-11-01", "end_date": "2026-11-07", "run_id": "r1", "numerator": 0, "evidence": "sha256:" + "a" * 64},
            {"domain": "callfinix.com", "metric": "gsc_impressions", "scope": "Property", "method": "gsc:web",
             "start_date": "2026-11-01", "end_date": "2026-11-07", "run_id": "r1", "numerator": 10, "evidence": "sha256:" + "a" * 64},
            {"domain": "callfinix.com", "metric": "gsc_ctr", "scope": "Property", "method": "gsc:web",
             "start_date": "2026-11-01", "end_date": "2026-11-07", "run_id": "r1", "numerator": 0, "denominator": 10, "evidence": "sha256:" + "a" * 64},
            {"domain": "callfinix.com", "metric": "gsc_position", "scope": "Property", "method": "gsc:web",
             "start_date": "2026-11-01", "end_date": "2026-11-07", "run_id": "r1", "numerator": 22.5, "denominator": 5, "evidence": "sha256:" + "a" * 64},
            {"domain": "callfinix.com", "metric": "gsc_indexed", "scope": "https://callfinix.com/", "method": "url_inspection",
             "start_date": "2026-11-01", "end_date": "2026-11-01", "run_id": "r2", "numerator": 1, "denominator": 1, "evidence": "inspect-1"},
            {"domain": "callfinix.com", "metric": "aeo_retrieval", "scope": "Q1", "method": "model-a",
             "start_date": "2026-11-01", "end_date": "2026-11-01", "run_id": "r3", "numerator": 1, "denominator": 1, "evidence": "sha256:" + "b" * 64},
            {"domain": "callfinix.com", "metric": "aeo_mention", "scope": "Q1", "method": "model-a",
             "start_date": "2026-11-01", "end_date": "2026-11-01", "run_id": "r3", "numerator": 1, "denominator": 1, "evidence": "sha256:" + "b" * 64},
            {"domain": "callfinix.com", "metric": "aeo_citation", "scope": "Q1", "method": "model-a",
             "start_date": "2026-11-01", "end_date": "2026-11-01", "run_id": "r3", "numerator": 0, "denominator": 1, "evidence": "sha256:" + "b" * 64},
            # Zero denominator -> unknown rate (value=None), never zero!
            {"domain": "callfinix.com", "metric": "signup_click_rate", "scope": "cta:hero", "method": "posthog",
             "start_date": "2026-11-01", "end_date": "2026-11-07", "run_id": "r4", "numerator": 0, "denominator": 0, "evidence": "analytics-1"},
        ]
        res = svc.record_many(batch)
        self.assertEqual(res, {"inserted": 9, "duplicates": 0})

        # Replay is an idempotent no-op
        replay = svc.record_many(batch)
        self.assertEqual(replay, {"inserted": 0, "duplicates": 9})

        # Conflicting replay fails atomically
        with self.assertRaisesRegex(ValueError, "conflicting replay"):
            svc.record_many([
                {**batch[4], "scope": "https://callfinix.com/new"},
                {**batch[4], "numerator": 0},
            ])

        # Verify strict one-writer invariant: local SQLite measurement_receipts has ZERO rows
        with closing(self.store._connect()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM measurement_receipts").fetchone()[0], 0)

        overview = svc.overview()
        self.assertEqual(overview["authority"], "pod")
        self.assertEqual(overview["api_version"], PINNED_MEASUREMENT_API_VERSION)
        prop = next(p for p in overview["properties"] if p["domain"] == "callfinix.com")
        self.assertEqual(prop["missing_metrics"], [])
        by_metric = {s["metric"]: s for s in prop["series"]}
        self.assertEqual(by_metric["gsc_clicks"]["value"], 0)
        self.assertEqual(by_metric["gsc_position"]["value"], 4.5)
        self.assertEqual(by_metric["gsc_indexed"]["value"], 1.0)
        self.assertEqual(by_metric["gsc_indexed"]["denominator"], 1)
        self.assertIsNone(by_metric["signup_click_rate"]["value"])
        self.assertEqual((by_metric["signup_click_rate"]["numerator"], by_metric["signup_click_rate"]["denominator"]), (0, 0))
        self.assertEqual(by_metric["gsc_indexed"]["legacy_context"], "unknown")
        self.assertEqual(by_metric["gsc_indexed"]["definition_version"], "1.0.0")

        # Invalid gsc_indexed denominator != 1 still rejected
        with self.assertRaisesRegex(ValueError, "denominator 1"):
            svc.record({**batch[4], "run_id": "r-bad", "denominator": 2})

    def test_protected_snapshot_migration_cutover_and_rollback(self):
        # 1. Populate pre-cutover local SQLite with GSC ZIP + URL inspection + signup_click_rate
        local_svc = MeasurementService(self.store, authority="local")
        zip_bytes = _sample_gsc_zip("callfinix.com")
        import_receipt(local_svc, zip_bytes, "gsc", "callfinix.com", "https://callfinix.com/")
        local_svc.record({
            "domain": "callfinix.com", "metric": "gsc_indexed", "scope": "https://callfinix.com/",
            "method": "url_inspection", "start_date": "2026-11-15", "end_date": "2026-11-15",
            "run_id": "idx-1", "numerator": 1, "denominator": 1, "evidence": "inspect-receipt",
        })
        local_svc.record({
            "domain": "callfinix.com", "metric": "signup_click_rate", "scope": "cta",
            "method": "analytics", "start_date": "2026-11-09", "end_date": "2026-11-15",
            "run_id": "sig-1", "numerator": 0, "denominator": 0, "evidence": "analytics-receipt",
        })
        pre_cutover_overview = local_svc.overview()

        # 2. Freeze writes during checkpoint
        frozen_svc = MeasurementService(self.store, authority="local", freeze_writes=True)
        with self.assertRaises(MeasurementWritesFrozenError):
            frozen_svc.record({
                "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property",
                "method": "gsc:web", "start_date": "2026-11-16", "end_date": "2026-11-16",
                "run_id": "blocked-freeze", "numerator": 1, "evidence": "ev",
            })

        # 3. Create mode-0600 Online Backup snapshot & migrate read-only
        snap_path = self.data_dir / "protected-snapshot.sqlite3"
        manifest_path = self.data_dir / "snapshot-manifest.json"
        source_sha_before = hashlib.sha256((self.data_dir / "orrery.sqlite3").read_bytes()).hexdigest()
        manifest = create_protected_snapshot(self.data_dir / "orrery.sqlite3", snap_path, manifest_path)
        self.assertEqual(manifest["quick_check"], "ok")
        self.assertEqual(stat.S_IMODE(snap_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(manifest_path.stat().st_mode), 0o600)

        mig = migrate_snapshot_to_pod(snap_path, self.pod_client, verify_replay=True)
        self.assertTrue(mig["reconciliation"]["reconciled"], mig)
        self.assertTrue(mig["reconciliation"]["weekly_search_match"])
        self.assertEqual(mig["reconciliation"]["missing_in_pod"], 0)
        self.assertEqual(mig["reconciliation"]["value_mismatches"], 0)
        self.assertEqual(mig["reconciliation"]["verified_evidence_handles"], 1)
        # Source DB was never mutated
        self.assertEqual(hashlib.sha256((self.data_dir / "orrery.sqlite3").read_bytes()).hexdigest(), source_sha_before)

        # 4. Flip one configuration value to shared-core authority
        pod_svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        post_cutover_overview = pod_svc.overview()
        self.assertEqual(post_cutover_overview["weekly_search"], pre_cutover_overview["weekly_search"])

        # Post-cutover writes land ONLY in pod (local measurement_receipts stays frozen)
        with closing(self.store._connect()) as conn:
            local_count_before = conn.execute("SELECT COUNT(*) FROM measurement_receipts").fetchone()[0]
        pod_svc.record({
            "domain": "callfinix.com", "metric": "gsc_indexed", "scope": "https://callfinix.com/pricing",
            "method": "url_inspection", "start_date": "2026-11-16", "end_date": "2026-11-16",
            "run_id": "idx-2", "numerator": 1, "denominator": 1, "evidence": "inspect-receipt-2",
        })
        with closing(self.store._connect()) as conn:
            local_count_after = conn.execute("SELECT COUNT(*) FROM measurement_receipts").fetchone()[0]
        self.assertEqual(local_count_after, local_count_before)

        # Raw evidence download remains server-authorized from Orrery's protected store
        digest = hashlib.sha256(zip_bytes).hexdigest()
        self.assertEqual(pod_svc.source(digest), (zip_bytes, "zip"))

        # 5. Post-flip rollback: read-only fallback to frozen local snapshot remains intact without dual writes
        rollback_svc = MeasurementService(self.store, authority="local", freeze_writes=True)
        self.assertEqual(rollback_svc.overview()["weekly_search"], pre_cutover_overview["weekly_search"])
        self.assertEqual(reconcile_snapshot_with_pod(snap_path, self.pod_client)["extra_in_pod"], 1)

    def test_outage_version_mismatch_oversized_and_tenant_isolation_fail_closed(self):
        svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)

        # Version mismatch fails closed
        self.pod_state.version = "1999-01-01"
        with self.assertRaises(MeasurementPodVersionMismatchError):
            svc.overview()
        self.pod_state.version = PINNED_MEASUREMENT_API_VERSION

        # Pod outage -> MeasurementUnavailableError (never empty portfolio or silent local write)
        self.pod_state.force_500 = True
        with self.assertRaises(MeasurementUnavailableError):
            svc.overview()
        with self.assertRaises(MeasurementUnavailableError):
            svc.record({
                "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property",
                "method": "gsc:web", "start_date": "2026-11-01", "end_date": "2026-11-07",
                "run_id": "outage-1", "numerator": 1, "evidence": "ev",
            })
        with closing(self.store._connect()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM measurement_receipts").fetchone()[0], 0)
        self.pod_state.force_500 = False

        # Oversized response fails closed
        small_client = MeasurementPodClient(
            MeasurementPodConfig(base_url=self.pod_url, bearer_token="scoped-orrery-token", max_response_bytes=1024)
        )
        self.pod_state.force_oversized = True
        with self.assertRaisesRegex(MeasurementUnavailableError, "byte limit"):
            small_client.verify_version()
        self.pod_state.force_oversized = False

        # Wrong tenant or wrong token -> fail-closed MeasurementPodAuthError (no credential leak)
        wrong_tenant_client = MeasurementPodClient(
            MeasurementPodConfig(base_url=self.pod_url, bearer_token="scoped-orrery-token", tenant_id="foreign-tenant")
        )
        with self.assertRaises(MeasurementPodAuthError) as ctx:
            wrong_tenant_client.query_coverage()
        self.assertNotIn("scoped-orrery-token", str(ctx.exception))

        bad_token_client = MeasurementPodClient(
            MeasurementPodConfig(base_url=self.pod_url, bearer_token="ungranted-shared-hub-token", tenant_id="orrery")
        )
        with self.assertRaises(MeasurementPodAuthError) as ctx2:
            bad_token_client.query_coverage()
        self.assertNotIn("ungranted-shared-hub-token", str(ctx2.exception))

    def test_incompatible_series_receives_no_delta_and_explains_mismatch(self):
        # Seed two incompatible sources for the same metric on callfinix.com
        svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        svc.record({
            "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property",
            "method": "gsc:web", "start_date": "2026-11-01", "end_date": "2026-11-07",
            "run_id": "gsc-1", "numerator": 5, "evidence": "ev-1",
        })
        # Inject a second observation with a different comparabilityKey directly in fake pod state
        self.pod_state.observations[("orrery", "synthetic-incompat")] = {
            "obsId": "obs_incompat",
            "tenantId": "orrery",
            "resourceId": "callfinix.com",
            "source": "bing_webmaster",
            "runId": "orrery:callfinix.com:bing-1",
            "evidenceId": "ev_bing",
            "metricId": "gsc_clicks",
            "definitionVersion": "2.0.0",
            "comparabilityKey": "orrery:gsc_clicks:v2:bing",
            "windowStart": "2026-11-08",
            "windowEnd": "2026-11-14",
            "windowTz": "UTC",
            "grain": "window",
            "dimensions": {"scope": "Property", "method": "gsc:web", "run_id": "bing-1", "legacy_context": "unknown", "evidence_ref": "ev-2"},
            "valueNum": 9,
            "valueText": None,
            "numerator": 9,
            "denominator": None,
            "exclusions": None,
            "interpretationVersion": "v2",
            "sourceRevision": 1,
            "sourceAsOf": "2026-11-14T00:00:00Z",
            "_digest": "x",
        }
        overview = svc.overview()
        prop = next(p for p in overview["properties"] if p["domain"] == "callfinix.com")
        series = next(s for s in prop["series"] if s["metric"] == "gsc_clicks")
        self.assertFalse(series["comparable"])
        self.assertIsNone(series["delta"])
        self.assertIsNone(series["previous"])
        self.assertTrue(series["incompatibility_reason"])

    def test_http_api_returns_503_on_pod_outage_and_hides_credentials(self):
        env_backup = {k: os.environ.get(k) for k in ("ORRERY_MEASUREMENT_AUTHORITY", "ORRERY_MEASUREMENT_POD_URL", "ORRERY_MEASUREMENT_POD_TOKEN")}
        os.environ["ORRERY_MEASUREMENT_AUTHORITY"] = "pod"
        os.environ["ORRERY_MEASUREMENT_POD_URL"] = self.pod_url
        os.environ["ORRERY_MEASUREMENT_POD_TOKEN"] = "scoped-orrery-token"
        try:
            http = InProcessOrreryServer(self)
            http.start()
            self.addCleanup(http.cleanup)
            self.addCleanup(http.stop)

            boot = http.get("/api/bootstrap")
            self.assertEqual(boot.status, 200)
            self.assertEqual(boot.json["capabilities"]["measurement_authority"], "pod")
            self.assertNotIn("scoped-orrery-token", boot.body.decode("utf-8"))

            # Healthy import + download over HTTP API with pod authority
            zip_bytes = _sample_gsc_zip("callfinix.com")
            imp = http.post("/api/measurement/import", {
                "kind": "gsc", "domain": "callfinix.com", "property": "https://callfinix.com/",
                "filename": "search.zip", "data": base64.b64encode(zip_bytes).decode("ascii"),
            })
            self.assertEqual(imp.status, 200, imp.body)
            self.assertGreater(imp.json["inserted"], 0)
            ov = http.get("/api/measurement")
            self.assertEqual(ov.status, 200)
            self.assertEqual(ov.json["authority"], "pod")
            self.assertNotIn("scoped-orrery-token", ov.body.decode("utf-8"))

            # Pod outage surfaces explicit 503 unavailable (never empty 200)
            self.pod_state.force_500 = True
            err = http.get("/api/measurement")
            self.assertEqual(err.status, 503)
            self.assertEqual(err.json["status"], "unavailable")
            self.assertNotIn("scoped-orrery-token", err.body.decode("utf-8"))
        finally:
            for k, v in env_backup.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
