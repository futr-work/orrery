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
import stat
import subprocess
import sys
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
    ResourceMapping,
    build_explicit_resource_map,
    evidence_id_for_ref,
    parse_resource_map,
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
    """In-process simulator faithful to pods/measurement (including global evidence/run PKs & scoped grants)."""

    def __init__(self, *, token: str = "scoped-orrery-token",
                 raw_token: str = "scoped-raw-evidence-token",
                 allowed_tenants: set[str] | None = None,
                 allowed_resources: set[str] | None = None,
                 version: str = PINNED_MEASUREMENT_API_VERSION, role: str = "measurement"):
        self.token = token
        self.raw_token = raw_token
        self.allowed_tenants = set(allowed_tenants or {"orrery"})
        # None means wildcard "*"; a set means strictly resource-scoped (wildcard queries -> 403)
        self.allowed_resources = allowed_resources
        self.version = version
        self.role = role
        self.force_500 = False
        self.fail_on_ingest_call: int | None = None
        self.fail_on_run_call: int | None = None
        self.fail_on_stage_call: int | None = None
        self.fail_run_status: int = 500
        self.commit_then_drop_response = False
        self.ingest_call_count = 0
        self.run_call_count = 0
        self.stage_call_count = 0
        self.total_http_requests = 0
        self.observed_user_agents: set[str] = set()
        self.next_record_seq = 0
        self.force_oversized = False
        self.malformed_publish_response = False
        self.raw_publish_body: bytes | None = None
        self.stage_payload_sizes: list[int] = []
        self.redirect_to: str | None = None
        self.resources: dict[tuple[str, str], dict] = {}
        self.definitions: dict[tuple[str, str, str], dict] = {}
        self.runs_by_id: dict[str, dict] = {}
        self.runs_by_idem: dict[tuple[str, str], dict] = {}
        # Global PRIMARY KEY on evidence_id (mirrors real pods/measurement schema.sql!)
        self.evidence_by_id: dict[str, dict] = {}
        self.observations: dict[tuple[str, str], dict] = {}
        self.staged_imports: dict[tuple[str, str], dict[int, list[dict]]] = {}
        self.coverage: dict[tuple[str, str, str, str, str], dict] = {}
        self.collector_schedules: list[dict] = []
        self.bypass_collector_status_filtering = False
        self.events: list[dict] = []
        self._lock = threading.RLock()

    def _auth_ok(self, auth_header: str | None, tenant_id: str, *, resource_id: str | None = None) -> tuple[int, str | None]:
        if not auth_header or not auth_header.startswith("Bearer "):
            return 401, "unauthorized"
        presented = auth_header.split(" ", 1)[1]
        if presented not in (self.token, self.raw_token):
            return 401, "unauthorized"
        if tenant_id not in self.allowed_tenants:
            return 403, "forbidden"
        if self.allowed_resources is not None:
            if resource_id is None or resource_id not in self.allowed_resources:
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
            with state._lock:
                state.total_http_requests += 1
                state.observed_user_agents.add(self.headers.get("User-Agent") or "")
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
            rid = (qs.get("resourceId") or [None])[0]
            with state._lock:
                if path.startswith("/api/measurement/evidence/") and path.endswith("/authorize"):
                    ev_id = urllib.parse.unquote(
                        path.split("/api/measurement/evidence/", 1)[1].rsplit("/authorize", 1)[0]
                    )
                    auth_header = self.headers.get("Authorization")
                    if not auth_header or not auth_header.startswith("Bearer "):
                        self._send(401, {"error": "unauthorized"})
                        return
                    presented = auth_header.split(" ", 1)[1]
                    if presented not in (state.token, state.raw_token):
                        self._send(401, {"error": "unauthorized"})
                        return
                    # Strictly require dedicated evidence:read token (aggregate read/write token MUST fail closed with 403!)
                    if presented != state.raw_token or tenant_id not in state.allowed_tenants:
                        self._send(403, {"error": "forbidden"})
                        return
                    ev = state.evidence_by_id.get(ev_id)
                    if not ev or ev["tenantId"] != tenant_id:
                        if state.allowed_resources is not None:
                            self._send(403, {"error": "forbidden"})
                            return
                        self._send(404, {"error": "not found"})
                        return
                    if state.allowed_resources is not None and ev["resourceId"] not in state.allowed_resources:
                        self._send(403, {"error": "forbidden"})
                        return
                    self._send(200, ev)
                    return

                if path.startswith("/api/measurement/evidence/"):
                    ev_id = urllib.parse.unquote(path.split("/api/measurement/evidence/", 1)[1])
                    ev = state.evidence_by_id.get(ev_id)
                    target_rid = ev["resourceId"] if (ev and ev["tenantId"] == tenant_id) else None
                    code, err = state._auth_ok(self.headers.get("Authorization"), tenant_id, resource_id=target_rid)
                    if err:
                        self._send(code, {"error": err})
                        return
                    if not ev or ev["tenantId"] != tenant_id:
                        self._send(404, {"error": "not found"})
                        return
                    self._send(200, ev)
                    return

                code, err = state._auth_ok(self.headers.get("Authorization"), tenant_id, resource_id=rid)
                if err:
                    self._send(code, {"error": err})
                    return
                if path == "/api/measurement/coverage":
                    items = [
                        v for (t, r, *_), v in state.coverage.items()
                        if t == tenant_id and (rid is None or r == rid)
                    ]
                    self._send(200, {"items": items, "limit": 500, "offset": 0})
                    return
                if path == "/api/measurement/collectors/status":
                    if state.bypass_collector_status_filtering:
                        items = [dict(item) for item in state.collector_schedules]
                    else:
                        items = [
                            dict(item) for item in state.collector_schedules
                            if item.get("tenantId") == tenant_id and (rid is None or item.get("resourceId") == rid)
                        ]
                    self._send(200, {"items": items})
                    return
                if path == "/api/measurement/events":
                    since = int((qs.get("sinceCursor") or ["0"])[0])
                    evs = [e for e in state.events if e["tenantId"] == tenant_id and e["cursor"] > since]
                    next_cur = evs[-1]["cursor"] if evs else since
                    self._send(200, {"tenantId": tenant_id, "sinceCursor": since, "nextCursor": next_cur, "events": evs})
                    return
                if path == "/api/measurement/series":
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
            self._send(404, {"error": "not found"})

        def do_POST(self):
            with state._lock:
                state.total_http_requests += 1
                state.observed_user_agents.add(self.headers.get("User-Agent") or "")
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
            path = urllib.parse.urlsplit(self.path).path
            if path in ("/api/measurement/ingest-atomic", "/api/measurement/imports/stage"):
                groups = payload.get("groups")
                if not isinstance(groups, list) or not 1 <= len(groups) <= 1000:
                    self._send(400, {"error": "invalid groups"})
                    return
                for g in groups:
                    code, err = state._auth_ok(
                        self.headers.get("Authorization"), tenant_id, resource_id=g.get("resourceId")
                    )
                    if err:
                        self._send(code, {"error": err})
                        return
            elif path.startswith("/api/measurement/imports/") and (path.endswith("/commit") or path.endswith("/abort")):
                code, err = state._auth_ok(self.headers.get("Authorization"), tenant_id, resource_id=None)
                if err and state.allowed_resources is None:
                    self._send(code, {"error": err})
                    return
            else:
                rid = payload.get("resourceId")
                code, err = state._auth_ok(self.headers.get("Authorization"), tenant_id, resource_id=rid)
                if err:
                    self._send(code, {"error": err})
                    return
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
                    state.run_call_count += 1
                    if state.fail_on_run_call is not None and state.run_call_count == state.fail_on_run_call:
                        self._send(state.fail_run_status, {"error": "simulated run setup failure"})
                        return
                    idem_key = (tenant_id, payload["idempotencyKey"])
                    if idem_key in state.runs_by_idem:
                        self._send(200, {**state.runs_by_idem[idem_key], "existing": True})
                        return
                    run_id = payload["runId"]
                    if run_id in state.runs_by_id:
                        # Mirror real SQLite PRIMARY KEY collision -> HTTP 500
                        self._send(500, {"error": f"UNIQUE constraint failed: ms_runs.run_id ({run_id})"})
                        return
                    state.runs_by_id[run_id] = payload
                    state.runs_by_idem[idem_key] = payload
                    self._send(201, {**payload, "existing": False})
                    return
                if path.endswith("/attempts"):
                    self._send(201, {"attemptId": "att_1", **payload})
                    return
                if path == "/api/measurement/imports/stage":
                    state.stage_call_count += 1
                    state.stage_payload_sizes.append(length)
                    if state.fail_on_stage_call is not None and state.stage_call_count == state.fail_on_stage_call:
                        self._send(500, {"error": "simulated stage failure"})
                        return
                    imp_id = str(payload["importId"])
                    c_idx = int(payload["chunkIndex"])
                    if c_idx < 0 or c_idx >= 50:
                        self._send(400, {"error": "chunkIndex out of bounds"})
                        return
                    chunks = state.staged_imports.setdefault((tenant_id, imp_id), {})
                    chunks[c_idx] = payload["groups"]
                    self._send(201, {"importId": imp_id, "chunkIndex": c_idx, "existing": False})
                    return
                if path.startswith("/api/measurement/imports/") and path.endswith("/abort"):
                    imp_id = urllib.parse.unquote(path.split("/api/measurement/imports/", 1)[1].rsplit("/abort", 1)[0])
                    discarded = len(state.staged_imports.pop((tenant_id, imp_id), {}))
                    self._send(200, {"aborted": True, "discardedChunks": discarded})
                    return
                if path == "/api/measurement/ingest-atomic" or (path.startswith("/api/measurement/imports/") and path.endswith("/commit")):
                    is_staged_commit = path.endswith("/commit")
                    if is_staged_commit:
                        imp_id = urllib.parse.unquote(path.split("/api/measurement/imports/", 1)[1].rsplit("/commit", 1)[0])
                        chunks = state.staged_imports.get((tenant_id, imp_id))
                        if not chunks or len(chunks) != int(payload.get("expectedChunks") or 0):
                            self._send(400, {"error": "incomplete staged import"})
                            return
                        groups = []
                        for idx in range(len(chunks)):
                            groups.extend(chunks[idx])
                        max_obs = 20000
                    else:
                        imp_id = None
                        groups = payload["groups"]
                        max_obs = 1000
                    total_obs = sum(len(g.get("observations") or []) for g in groups)
                    if total_obs > max_obs:
                        self._send(400, {"error": "exceeds atomic batch size"})
                        return
                    staged_ev: dict[str, dict] = {}
                    staged_obs: list[tuple[tuple[str, str], dict]] = []
                    staged_cov: list[tuple[tuple, dict]] = []
                    staged_runs: dict[str, dict] = {}
                    seen_batch_digests: dict[str, str] = {}
                    replayed = 0
                    for g in groups:
                        g_rid = g["resourceId"]
                        g_src = g["source"]
                        g_run_id = g["runId"]
                        g_cov = g.get("coverage")
                        if (
                            g_cov
                            and g_cov.get("status") in {"failed", "blocked", "not-collected", "stale"}
                            and len(g.get("observations") or []) > 0
                        ):
                            self._send(400, {"error": f"Cannot ingest observations under coverage status '{g_cov.get('status')}'"})
                            return
                        ev = g["evidence"]
                        existing_ev = staged_ev.get(ev["evidenceId"]) or state.evidence_by_id.get(ev["evidenceId"])
                        if existing_ev is not None:
                            if (
                                existing_ev["tenantId"] != tenant_id
                                or existing_ev["resourceId"] != g_rid
                                or existing_ev["sha256"] != ev["sha256"]
                                or existing_ev["uriPointer"] != ev["uriPointer"]
                                or existing_ev["byteSize"] != ev["byteSize"]
                            ):
                                self._send(409, {"error": "UPSTREAM_EVIDENCE_COLLISION"})
                                return
                        else:
                            staged_ev[ev["evidenceId"]] = {**ev, "tenantId": tenant_id, "resourceId": g_rid}
                        if g_run_id not in state.runs_by_id and g_run_id not in staged_runs:
                            staged_runs[g_run_id] = {
                                "runId": g_run_id, "tenantId": tenant_id, "resourceId": g_rid,
                                "source": g_src, "idempotencyKey": g.get("runIdempotencyKey") or g_run_id,
                            }
                        for o in g["observations"]:
                            defn = state.definitions.get((tenant_id, o["metricId"], o["definitionVersion"]))
                            if not defn:
                                self._send(400, {"error": "UPSTREAM_SECRET_LEAK_400"})
                                return
                            digest = hashlib.sha256(
                                json.dumps(
                                    {
                                        "source": g_src,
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
                            prior_in_batch = seen_batch_digests.get(o["idempotencyKey"])
                            if prior_in_batch is not None:
                                if prior_in_batch != digest:
                                    self._send(409, {"error": "UPSTREAM_SECRET_LEAK_409"})
                                    return
                                replayed += 1
                                continue
                            seen_batch_digests[o["idempotencyKey"]] = digest
                            existing = state.observations.get(ikey)
                            if existing is not None:
                                if existing["_digest"] != digest:
                                    self._send(409, {"error": "UPSTREAM_SECRET_LEAK_409"})
                                    return
                                replayed += 1
                                continue
                            staged_obs.append((ikey, {
                                "obsId": f"obs_{len(state.observations) + len(staged_obs) + 1}",
                                "tenantId": tenant_id,
                                "resourceId": g_rid,
                                "source": g_src,
                                "runId": g_run_id,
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
                        if g.get("coverage"):
                            staged_cov.append((
                                (tenant_id, g_rid, g_src, g["windowStart"], g["windowEnd"]),
                                {
                                    "tenantId": tenant_id, "resourceId": g_rid, "source": g_src,
                                    "windowStart": g["windowStart"], "windowEnd": g["windowEnd"],
                                    **g["coverage"],
                                },
                            ))
                    # Atomic commit across ALL groups
                    state.runs_by_id.update(staged_runs)
                    for r in staged_runs.values():
                        state.runs_by_idem[(tenant_id, r["idempotencyKey"])] = r
                    state.evidence_by_id.update(staged_ev)
                    for ikey, rec in staged_obs:
                        state.next_record_seq += 1
                        rec["recordSeq"] = state.next_record_seq
                        state.observations[ikey] = rec
                    for ckey, cval in staged_cov:
                        state.coverage[ckey] = cval
                    if is_staged_commit and imp_id is not None:
                        state.staged_imports.pop((tenant_id, imp_id), None)
                    if staged_obs:
                        state.events.append({
                            "cursor": len(state.events) + 1,
                            "tenantId": tenant_id,
                            "resourceId": groups[0]["resourceId"],
                            "eventType": "observation.recorded",
                        })
                    if state.raw_publish_body is not None:
                        raw_body = state.raw_publish_body
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(raw_body)))
                        self.end_headers()
                        self.wfile.write(raw_body)
                        return
                    self._send(200, {
                        **({"importId": imp_id} if is_staged_commit else {}),
                        "inserted": "bad-counter" if state.malformed_publish_response else len(staged_obs),
                        "replayedNoop": replayed,
                        "groups": [{"runId": g["runId"], "evidenceId": g["evidence"]["evidenceId"]} for g in groups],
                    })
                    return
                if path == "/api/measurement/ingest":
                    state.ingest_call_count += 1
                    if state.fail_on_ingest_call is not None and state.ingest_call_count == state.fail_on_ingest_call:
                        self._send(500, {"error": "simulated chunk failure"})
                        return
                    cov_in = payload.get("coverage")
                    if (
                        cov_in
                        and cov_in.get("status") in {"failed", "blocked", "not-collected", "stale"}
                        and len(payload.get("observations") or []) > 0
                    ):
                        self._send(400, {"error": f"Cannot ingest observations under coverage status '{cov_in.get('status')}'"})
                        return
                    ev = payload["evidence"]
                    existing_ev = state.evidence_by_id.get(ev["evidenceId"])
                    if existing_ev is not None:
                        if (
                            existing_ev["tenantId"] != tenant_id
                            or existing_ev["resourceId"] != payload["resourceId"]
                            or existing_ev["sha256"] != ev["sha256"]
                            or existing_ev["uriPointer"] != ev["uriPointer"]
                            or existing_ev["byteSize"] != ev["byteSize"]
                        ):
                            self._send(409, {"error": "UPSTREAM_EVIDENCE_COLLISION"})
                            return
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
                                    "source": payload["source"],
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
                    state.evidence_by_id[ev["evidenceId"]] = {
                        **ev,
                        "tenantId": tenant_id,
                        "resourceId": payload["resourceId"],
                    }
                    for ikey, rec in staged:
                        state.next_record_seq += 1
                        rec["recordSeq"] = state.next_record_seq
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
                    if state.commit_then_drop_response:
                        state.commit_then_drop_response = False
                        self.close_connection = True
                        self.wfile.close()
                        return
                    if state.raw_publish_body is not None:
                        raw_body = state.raw_publish_body
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(raw_body)))
                        self.end_headers()
                        self.wfile.write(raw_body)
                        return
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
            raw_evidence_allowed=True,
        )
        self.pod_config = MeasurementPodConfig(
            base_url=self.pod_url,
            bearer_token="scoped-orrery-token",
            raw_evidence_token="scoped-raw-evidence-token",
            resource_map=self.resource_map,
            tenant_id="orrery",
            allow_loopback_http=True,
        )
        self.pod_client = MeasurementPodClient(self.pod_config)

    def test_config_validation_tls_and_explicit_mapping_fail_closed(self):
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
        with self.assertRaises(ValueError):
            MeasurementPodConfig(base_url=self.pod_url, bearer_token="tok", resource_map={}, allow_loopback_http=True)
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
        self.assertEqual(captured_headers, [])
        self.pod_state.redirect_to = None

    def test_all_nine_metrics_batch_invariant_source_and_collision_free_ids(self):
        svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        shared_ev = "sha256:" + "a" * 64
        gsc_batch = [
            {"domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property", "method": "gsc:web",
             "start_date": "2026-11-01", "end_date": "2026-11-07", "run_id": "r1", "numerator": 5, "evidence": shared_ev},
            {"domain": "callfinix.com", "metric": "gsc_impressions", "scope": "Property", "method": "gsc:web",
             "start_date": "2026-11-01", "end_date": "2026-11-07", "run_id": "r1", "numerator": 10, "evidence": shared_ev},
            {"domain": "callfinix.com", "metric": "gsc_ctr", "scope": "Property", "method": "gsc:web",
             "start_date": "2026-11-01", "end_date": "2026-11-07", "run_id": "r1", "numerator": 5, "denominator": 10, "evidence": shared_ev},
            {"domain": "callfinix.com", "metric": "gsc_position", "scope": "Property", "method": "gsc:web",
             "start_date": "2026-11-01", "end_date": "2026-11-07", "run_id": "r1", "numerator": 22.5, "denominator": 5, "evidence": shared_ev},
            {"domain": "callfinix.com", "metric": "gsc_indexed", "scope": "https://callfinix.com/", "method": "url_inspection",
             "start_date": "2026-11-01", "end_date": "2026-11-01", "run_id": "r2", "numerator": 1, "denominator": 1, "evidence": shared_ev},
        ]
        aeo_batch = [
            {"domain": "callfinix.com", "metric": "aeo_retrieval", "scope": "Q1", "method": "model-a",
             "start_date": "2026-11-01", "end_date": "2026-11-01", "run_id": "r3", "numerator": 1, "denominator": 1, "evidence": shared_ev},
            {"domain": "callfinix.com", "metric": "aeo_mention", "scope": "Q1", "method": "model-a",
             "start_date": "2026-11-01", "end_date": "2026-11-01", "run_id": "r3", "numerator": 1, "denominator": 1, "evidence": shared_ev},
            {"domain": "callfinix.com", "metric": "aeo_citation", "scope": "Q1", "method": "model-a",
             "start_date": "2026-11-01", "end_date": "2026-11-01", "run_id": "r3", "numerator": 0, "denominator": 1, "evidence": shared_ev},
        ]
        analytics_batch = [
            {"domain": "callfinix.com", "metric": "signup_click_rate", "scope": "cta:hero", "method": "posthog",
             "start_date": "2026-11-01", "end_date": "2026-11-07", "run_id": "r4", "numerator": 0, "denominator": 0, "evidence": shared_ev},
        ]
        self.assertEqual(svc.record_many(gsc_batch), {"inserted": 5, "duplicates": 0})
        self.assertEqual(svc.record_many(aeo_batch), {"inserted": 3, "duplicates": 0})
        self.assertEqual(svc.record_many(analytics_batch), {"inserted": 1, "duplicates": 0})

        # Mixed-source migration batch preserves invariant source so standalone replay is a clean no-op
        mixed_res = self.pod_client.record_receipts(
            [
                ("quoteotter.com", "gsc_clicks", "Property", "gsc:web", "2026-11-01", "2026-11-07", "mix-1", 4, None, shared_ev),
                ("quoteotter.com", "aeo_citation", "Q2", "model-a", "2026-11-01", "2026-11-01", "mix-1", 1, 1, shared_ev),
            ],
            allow_multi_group=True,
        )
        self.assertEqual(mixed_res, {"inserted": 2, "duplicates": 0})
        # Replaying AEO receipt alone must NOT collide with a different source
        self.assertEqual(
            svc.record({
                "domain": "quoteotter.com", "metric": "aeo_citation", "scope": "Q2", "method": "model-a",
                "start_date": "2026-11-01", "end_date": "2026-11-01", "run_id": "mix-1",
                "numerator": 1, "denominator": 1, "evidence": shared_ev,
            }),
            {"inserted": 0, "duplicates": 1},
        )

        # P1 #6: Same audit evidence ref across two different properties must NOT collide on global evidenceId
        svc.record({
            "domain": "callfinix.com", "metric": "gsc_indexed", "scope": "https://callfinix.com/a",
            "method": "url_inspection", "start_date": "2026-11-05", "end_date": "2026-11-05",
            "run_id": "shared-audit", "numerator": 1, "denominator": 1, "evidence": "shared-audit-ref",
        })
        svc.record({
            "domain": "mediwells.com", "metric": "gsc_indexed", "scope": "https://mediwells.com/a",
            "method": "url_inspection", "start_date": "2026-11-05", "end_date": "2026-11-05",
            "run_id": "shared-audit", "numerator": 1, "denominator": 1, "evidence": "shared-audit-ref",
        })

        # P1 #7: Reusing legacy run_id across distinct windows (Nov 1 vs Nov 2) must NOT collide on ms_runs.run_id
        svc.record({
            "domain": "mediwells.com", "metric": "gsc_clicks", "scope": "Property",
            "method": "gsc:web", "start_date": "2026-11-01", "end_date": "2026-11-01",
            "run_id": "legacy-daily", "numerator": 3, "evidence": shared_ev,
        })
        svc.record({
            "domain": "mediwells.com", "metric": "gsc_clicks", "scope": "Property",
            "method": "gsc:web", "start_date": "2026-11-02", "end_date": "2026-11-02",
            "run_id": "legacy-daily", "numerator": 4, "evidence": shared_ev,
        })

        # P2 #4: Historical Nov positive observations must NOT inherit Dec zero coverage/freshness
        svc.record({
            "domain": "mediwells.com", "metric": "gsc_clicks", "scope": "Property",
            "method": "gsc:web", "start_date": "2026-12-01", "end_date": "2026-12-01",
            "run_id": "dec-zero", "numerator": 0, "evidence": shared_ev,
        })
        ov = svc.overview()
        mw = next(p for p in ov["properties"] if p["domain"] == "mediwells.com")
        clicks_series = next(s for s in mw["series"] if s["metric"] == "gsc_clicks")
        nov1 = next(h for h in clicks_series["history"] if h["start_date"] == "2026-11-01")
        dec1 = next(h for h in clicks_series["history"] if h["start_date"] == "2026-12-01")
        self.assertEqual(nov1["coverage_status"], "successful")
        self.assertEqual(nov1["freshness_at"], "2026-11-01T00:00:00Z")
        self.assertEqual(dec1["coverage_status"], "zero")
        self.assertEqual(dec1["freshness_at"], "2026-12-01T00:00:00Z")

        # Private filesystem path is sanitized and never appears in pod or browser output
        svc.record({
            "domain": "mediwells.com", "metric": "signup_click_rate", "scope": "cta:priv",
            "method": "posthog", "start_date": "2026-11-01", "end_date": "2026-11-07",
            "run_id": "r-priv", "numerator": 0, "denominator": 0,
            "evidence": "/Users/admin/private/secret.csv",
        })
        self.assertNotIn("/Users/admin/private/secret.csv", json.dumps(svc.overview()))
        self.assertNotIn("/Users/admin/private/secret.csv", json.dumps(list(self.pod_state.observations.values())))

    def test_narrower_raw_evidence_auth_and_ambiguous_crash_recovery(self):
        # 1. Aggregate read-only token WITHOUT raw_evidence_token or rawEvidenceAllowed MUST fail closed (403)
        read_only_map = build_explicit_resource_map(["callfinix.com"], tenant_id="orrery", raw_evidence_allowed=False)
        agg_only_client = MeasurementPodClient(MeasurementPodConfig(
            base_url=self.pod_url, bearer_token="scoped-orrery-token",
            raw_evidence_token=None, resource_map=read_only_map,
            tenant_id="orrery", allow_loopback_http=True,
        ))
        agg_svc = MeasurementService(self.store, authority="pod", pod_client=agg_only_client)
        zip_bytes = _sample_gsc_zip("callfinix.com")
        digest = hashlib.sha256(zip_bytes).hexdigest()
        import_receipt(agg_svc, zip_bytes, "gsc", "callfinix.com", "https://callfinix.com/")
        # Aggregate reads work, raw download MUST fail closed
        self.assertTrue(len(agg_svc.overview()["properties"]) > 0)
        with self.assertRaises(MeasurementPodAuthError):
            agg_svc.source(digest)

        # Even with rawEvidenceAllowed=True, missing dedicated raw_evidence_token MUST still fail closed
        no_raw_tok_client = MeasurementPodClient(MeasurementPodConfig(
            base_url=self.pod_url, bearer_token="scoped-orrery-token",
            raw_evidence_token=None, resource_map=self.resource_map,
            tenant_id="orrery", allow_loopback_http=True,
        ))
        no_raw_tok_svc = MeasurementService(self.store, authority="pod", pod_client=no_raw_tok_client)
        with self.assertRaises(MeasurementPodAuthError):
            no_raw_tok_svc.source(digest)

        # With BOTH rawEvidenceAllowed=True AND dedicated raw_evidence_token, download succeeds
        full_svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        self.assertEqual(full_svc.source(digest), (zip_bytes, "zip"))

        # 2. P1 #2: Lost success response MUST NOT delete staged local evidence bytes; read-repair recovers!
        fresh_dir = self.data_dir / "ambiguous-store"
        fresh_dir.mkdir()
        ambig_svc = MeasurementService(MissionStore(fresh_dir), authority="pod", pod_client=self.pod_client)
        self.pod_state.observations.clear()
        self.pod_state.evidence_by_id.clear()
        self.pod_state.commit_then_drop_response = True
        with self.assertRaises(MeasurementUnavailableError):
            import_receipt(ambig_svc, zip_bytes, "gsc", "callfinix.com", "https://callfinix.com/")
        # Pod committed observations AND local evidence bytes were preserved (NOT deleted!)
        self.assertGreater(len(self.pod_state.observations), 0)
        self.assertEqual(ambig_svc.source(digest), (zip_bytes, "zip"))

        # 3. P1 #2 (chunk 2 failure) & P1 #3 (crash recovery with existing committed=0 row):
        chunk_dir = self.data_dir / "chunk-recovery"
        chunk_dir.mkdir()
        small_client = MeasurementPodClient(MeasurementPodConfig(
            base_url=self.pod_url, bearer_token="scoped-orrery-token",
            raw_evidence_token="scoped-raw-evidence-token",
            resource_map=self.resource_map, tenant_id="orrery",
            batch_size=10, max_atomic_observations=0, allow_loopback_http=True,
        ))
        chunk_svc = MeasurementService(MissionStore(chunk_dir), authority="pod", pod_client=small_client)
        self.pod_state.observations.clear()
        self.pod_state.evidence_by_id.clear()
        self.pod_state.ingest_call_count = 0
        self.pod_state.fail_on_ingest_call = 2
        with self.assertRaises(MeasurementUnavailableError):
            import_receipt(chunk_svc, zip_bytes, "gsc", "callfinix.com", "https://callfinix.com/")
        self.pod_state.fail_on_ingest_call = None
        # Chunk 1 committed on pod, local source remained staged (committed=0), NOT deleted!
        with closing(chunk_svc.store._connect()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM measurement_sources").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT committed FROM measurement_evidence_index WHERE digest=?", (digest,)).fetchone()[0], 0)
        # Retry after simulated restart MUST commit the existing pending committed=0 row to committed=1!
        restarted_svc = MeasurementService(MissionStore(chunk_dir), authority="pod", pod_client=small_client)
        import_receipt(restarted_svc, zip_bytes, "gsc", "callfinix.com", "https://callfinix.com/")
        with closing(restarted_svc.store._connect()) as conn:
            self.assertEqual(conn.execute("SELECT committed FROM measurement_evidence_index WHERE digest=?", (digest,)).fetchone()[0], 1)
        self.assertEqual(restarted_svc.source(digest), (zip_bytes, "zip"))

    def test_resource_scoped_reader_loads_portfolio_without_wildcard_grant(self):
        # Write data using full client, then read using a strictly resource-scoped pod token (wildcard -> 403)
        svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        svc.record({
            "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property",
            "method": "gsc:web", "start_date": "2026-11-01", "end_date": "2026-11-07",
            "run_id": "rs-1", "numerator": 9, "evidence": "sha256:" + "b" * 64,
        })
        self.pod_state.allowed_resources = {"site:callfinix.com"}
        scoped_map = build_explicit_resource_map(["callfinix.com"], tenant_id="orrery")
        scoped_client = MeasurementPodClient(MeasurementPodConfig(
            base_url=self.pod_url, bearer_token="scoped-orrery-token",
            resource_map=scoped_map, tenant_id="orrery", allow_loopback_http=True,
        ))
        scoped_svc = MeasurementService(self.store, authority="pod", pod_client=scoped_client)
        ov = scoped_svc.overview()
        cf = next(p for p in ov["properties"] if p["domain"] == "callfinix.com")
        self.assertEqual(cf["series"][0]["value"], 9)
        self.pod_state.allowed_resources = None

    def test_multi_group_evidence_conflict_commits_zero_partial_rows(self):
        # Seed existing evidence on mediwells.com with byteSize=50
        ev_ref = "sha256:" + "f" * 64
        self.pod_client.record_receipts(
            [("mediwells.com", "gsc_clicks", "Property", "gsc:web", "2026-11-01", "2026-11-07", "mw-1", 1, None, ev_ref)],
            source_meta={"f" * 64: (50, "zip")},
            allow_multi_group=True,
        )
        before_count = len(self.pod_state.observations)
        # Multi-group batch: group 1 (callfinix.com) is valid, group 2 (mediwells.com) has conflicting byteSize=999
        with self.assertRaisesRegex(ValueError, "conflicting replay"):
            self.pod_client.record_receipts(
                [
                    ("callfinix.com", "gsc_clicks", "Property", "gsc:web", "2026-11-01", "2026-11-07", "cf-1", 2, None, ev_ref),
                    ("mediwells.com", "gsc_clicks", "Property", "gsc:web", "2026-11-08", "2026-11-14", "mw-2", 3, None, ev_ref),
                ],
                source_meta={"f" * 64: (999, "zip")},
                allow_multi_group=True,
            )
        # Group 1 MUST NOT have committed!
        self.assertEqual(len(self.pod_state.observations), before_count)

    def test_migration_cli_rejects_missing_resource_map_and_reconciliation_checks_resource_ownership(self):
        local_svc = MeasurementService(self.store, authority="local")
        zip_bytes = _sample_gsc_zip("callfinix.com")
        import_receipt(local_svc, zip_bytes, "gsc", "callfinix.com", "https://callfinix.com/")
        snap_path = self.data_dir / "snap.sqlite3"
        manifest_path = self.data_dir / "snap.manifest.json"
        create_protected_snapshot(self.data_dir / "orrery.sqlite3", snap_path, manifest_path)

        # P1 #5: CLI MUST fail closed when no explicit resource map is supplied (never invent ownership)
        clean_env = {
            k: v for k, v in os.environ.items()
            if k not in ("ORRERY_MEASUREMENT_RESOURCE_MAP", "ORRERY_MEASUREMENT_RESOURCE_MAP_FILE")
        }
        clean_env["ORRERY_MEASUREMENT_POD_TOKEN"] = "scoped-orrery-token"
        proc = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve().parents[1] / "scripts" / "migrate_measurement_pod.py"),
                "migrate",
                "--snapshot", str(snap_path),
                "--manifest", str(manifest_path),
                "--pod-url", self.pod_url,
                "--allow-loopback-http",
            ],
            env=clean_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Explicit resource map is required", proc.stderr)

        # Migrate with explicit map and verify reconciliation catches moved resourceId on evidence metadata
        mig = migrate_snapshot_to_pod(snap_path, manifest_path, self.pod_client, verify_replay=True)
        self.assertTrue(mig["reconciliation"]["reconciled"], mig)

        digest = hashlib.sha256(zip_bytes).hexdigest()
        ev_id, _ = evidence_id_for_ref(f"sha256:{digest}", tenant_id="orrery", resource_id="site:callfinix.com")
        orig_rid = self.pod_state.evidence_by_id[ev_id]["resourceId"]
        self.pod_state.evidence_by_id[ev_id]["resourceId"] = "site:mediwells.com"
        moved = reconcile_snapshot_with_pod(snap_path, manifest_path, self.pod_client)
        self.assertFalse(moved["reconciled"])
        self.assertEqual(moved["missing_evidence_handles"], 1)
        self.pod_state.evidence_by_id[ev_id]["resourceId"] = orig_rid

        # Real immutable snapshot rollback preserves snapshot intact
        rollback_dir = self.data_dir / "rollback-copy"
        rollback_dir.mkdir()
        shutil.copy2(snap_path, rollback_dir / "orrery.sqlite3")
        rollback_svc = MeasurementService(MissionStore(rollback_dir), authority="local", freeze_writes=True)
        self.assertEqual(rollback_svc.overview()["weekly_search"], local_svc.overview()["weekly_search"])
        self.assertEqual(admit_protected_snapshot(snap_path, manifest_path)["quick_check"], "ok")

    def test_version_revalidation_and_http_api_503_403_isolation(self):
        env_keys = (
            "ORRERY_MEASUREMENT_AUTHORITY", "ORRERY_MEASUREMENT_POD_URL",
            "ORRERY_MEASUREMENT_POD_TOKEN", "ORRERY_MEASUREMENT_RAW_EVIDENCE_TOKEN",
            "ORRERY_MEASUREMENT_RESOURCE_MAP", "ORRERY_MEASUREMENT_ALLOW_LOOPBACK_HTTP",
        )
        backup = {k: os.environ.get(k) for k in env_keys}
        os.environ["ORRERY_MEASUREMENT_AUTHORITY"] = "pod"
        os.environ["ORRERY_MEASUREMENT_POD_URL"] = self.pod_url
        os.environ["ORRERY_MEASUREMENT_POD_TOKEN"] = "scoped-orrery-token"
        os.environ["ORRERY_MEASUREMENT_RAW_EVIDENCE_TOKEN"] = "scoped-raw-evidence-token"
        os.environ["ORRERY_MEASUREMENT_ALLOW_LOOPBACK_HTTP"] = "1"
        os.environ["ORRERY_MEASUREMENT_RESOURCE_MAP"] = json.dumps({
            "callfinix.com": {"tenantId": "orrery", "resourceId": "site:callfinix.com", "rawEvidenceAllowed": True},
            "mediwells.com": {"tenantId": "orrery", "resourceId": "site:mediwells.com", "rawEvidenceAllowed": False},
            "quoteotter.com": {"tenantId": "orrery", "resourceId": "site:quoteotter.com", "rawEvidenceAllowed": False},
        })
        try:
            http = InProcessOrreryServer(self)
            http.start()
            self.addCleanup(http.cleanup)
            self.addCleanup(http.stop)

            zip_bytes = _sample_gsc_zip("callfinix.com")
            digest = hashlib.sha256(zip_bytes).hexdigest()
            imp = http.post("/api/measurement/import", {
                "kind": "gsc", "domain": "callfinix.com", "property": "https://callfinix.com/",
                "filename": "search.zip", "data": base64.b64encode(zip_bytes).decode("ascii"),
            })
            self.assertEqual(imp.status, 200, imp.body)
            self.assertEqual(http.get(f"/api/measurement/evidence/{digest}").status, 200)

            # Resource without rawEvidenceAllowed=True gets 403 on raw download even though aggregate read works!
            mw_zip = _sample_gsc_zip("mediwells.com")
            mw_digest = hashlib.sha256(mw_zip).hexdigest()
            self.assertEqual(http.post("/api/measurement/import", {
                "kind": "gsc", "domain": "mediwells.com", "property": "https://mediwells.com/",
                "filename": "mw.zip", "data": base64.b64encode(mw_zip).decode("ascii"),
            }).status, 200)
            self.assertEqual(http.get(f"/api/measurement/evidence/{mw_digest}").status, 403)

            # Mid-session incompatible version immediately returns 503
            self.pod_state.version = "2099-01-01"
            err = http.get("/api/measurement")
            self.assertEqual(err.status, 503)
            self.assertNotIn("scoped-orrery-token", err.body.decode("utf-8"))
            self.assertNotIn("scoped-raw-evidence-token", err.body.decode("utf-8"))
            self.pod_state.version = PINNED_MEASUREMENT_API_VERSION
        finally:
            for k, v in backup.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_partial_publish_preserves_staged_source_when_second_group_run_fails(self):
        # Group 1 (gsc_clicks -> gsc_export) commits, then group 2 (aeo_citation -> aeo_audit)
        # fails during POST /api/measurement/runs (both 500 transport and 400 ValueError cases).
        for status_code, expected_exc, label in (
            (500, MeasurementUnavailableError, "run-500"),
            (400, ValueError, "run-400"),
        ):
            with self.subTest(label=label):
                case_dir = self.data_dir / f"partial-{label}"
                case_dir.mkdir()
                chunked_client = MeasurementPodClient(MeasurementPodConfig(
                    base_url=self.pod_url,
                    bearer_token="scoped-orrery-token",
                    raw_evidence_token="scoped-raw-evidence-token",
                    resource_map=self.resource_map,
                    tenant_id="orrery",
                    max_atomic_observations=0,
                    allow_loopback_http=True,
                ))
                svc = MeasurementService(MissionStore(case_dir), authority="pod", pod_client=chunked_client)
                raw_bytes = f"multi-group-evidence-{label}".encode("utf-8")
                digest = hashlib.sha256(raw_bytes).hexdigest()
                ev_ref = f"sha256:{digest}"
                self.pod_state.observations.clear()
                self.pod_state.evidence_by_id.clear()
                self.pod_state.runs_by_id.clear()
                self.pod_state.runs_by_idem.clear()
                self.pod_state.run_call_count = 0
                self.pod_state.fail_on_run_call = 2
                self.pod_state.fail_run_status = status_code
                try:
                    with self.assertRaises(expected_exc) as ctx:
                        svc.record_many(
                            [
                                {
                                    "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property",
                                    "method": "gsc:web", "start_date": "2026-11-01", "end_date": "2026-11-07",
                                    "run_id": f"mg-{label}", "numerator": 5, "evidence": ev_ref,
                                },
                                {
                                    "domain": "callfinix.com", "metric": "aeo_citation", "scope": "Q1",
                                    "method": "model-a", "start_date": "2026-11-01", "end_date": "2026-11-01",
                                    "run_id": f"mg-{label}", "numerator": 1, "denominator": 1, "evidence": ev_ref,
                                },
                            ],
                            source=(digest, raw_bytes, "json"),
                        )
                finally:
                    self.pod_state.fail_on_run_call = None
                    self.pod_state.fail_run_status = 500

                # Group 1 committed on pod, exception was flagged, and staged local bytes were NOT deleted
                self.assertEqual(len(self.pod_state.observations), 1)
                self.assertTrue(
                    getattr(ctx.exception, "_orrery_ambiguous_publish", False)
                    or getattr(ctx.exception, "_orrery_partial_publish", False)
                )
                with closing(svc.store._connect()) as conn:
                    self.assertEqual(
                        conn.execute("SELECT COUNT(*) FROM measurement_sources WHERE digest=?", (digest,)).fetchone()[0],
                        1,
                    )
                    self.assertEqual(
                        conn.execute(
                            "SELECT committed FROM measurement_evidence_index WHERE digest=?", (digest,)
                        ).fetchone()[0],
                        0,
                    )
                # Read-repair serves the preserved local bytes because group 1's evidence handle exists on pod
                self.assertEqual(svc.source(digest), (raw_bytes, "json"))

    def test_preflight_exact_canonical_equality_rejects_near_float_before_first_chunk(self):
        ev_ref = "sha256:" + "d" * 64
        small_client = MeasurementPodClient(MeasurementPodConfig(
            base_url=self.pod_url,
            bearer_token="scoped-orrery-token",
            raw_evidence_token="scoped-raw-evidence-token",
            resource_map=self.resource_map,
            tenant_id="orrery",
            batch_size=1,
            max_atomic_observations=0,
            allow_loopback_http=True,
        ))
        # Seed existing gsc_position observation with exact numerator 10
        small_client.record_receipts(
            [("callfinix.com", "gsc_position", "Property", "gsc:web", "2026-11-01", "2026-11-07", "pos-1", 10, 5, ev_ref)],
            allow_multi_group=True,
        )
        before_count = len(self.pod_state.observations)
        # Chunk 1 is a brand-new observation; chunk 2 replays pos-1 with numerator 10.000000001 (within 1e-9!)
        with self.assertRaisesRegex(ValueError, "conflicting replay"):
            small_client.record_receipts(
                [
                    ("callfinix.com", "gsc_clicks", "Property", "gsc:web", "2026-11-01", "2026-11-07", "pos-new", 7, None, ev_ref),
                    ("callfinix.com", "gsc_position", "Property", "gsc:web", "2026-11-01", "2026-11-07", "pos-1", 10.000000001, 5, ev_ref),
                ],
                allow_multi_group=True,
            )
        # Preflight MUST reject before chunk 1 commits -> 0 new observations in pod!
        self.assertEqual(len(self.pod_state.observations), before_count)

    def test_parse_resource_map_and_dataclass_reject_non_boolean_raw_evidence_allowed(self):
        for bad_val in ("false", "true", 1, 0, None):
            with self.subTest(bad_val=bad_val):
                with self.assertRaisesRegex(ValueError, "boolean"):
                    parse_resource_map(
                        {"callfinix.com": {"tenantId": "orrery", "resourceId": "site:callfinix.com", "rawEvidenceAllowed": bad_val}},
                        default_tenant_id="orrery",
                    )
                with self.assertRaisesRegex(ValueError, "boolean"):
                    ResourceMapping(
                        tenant_id="orrery",
                        resource_id="site:callfinix.com",
                        raw_evidence_allowed=bad_val,  # type: ignore[arg-type]
                    )
        # Valid booleans succeed
        parsed = parse_resource_map(
            {
                "callfinix.com": {"tenantId": "orrery", "resourceId": "site:callfinix.com", "rawEvidenceAllowed": False},
                "mediwells.com": {"tenantId": "orrery", "resourceId": "site:mediwells.com", "rawEvidenceAllowed": True},
            },
            default_tenant_id="orrery",
        )
        self.assertFalse(parsed["callfinix.com"].raw_evidence_allowed)
        self.assertTrue(parsed["mediwells.com"].raw_evidence_allowed)

    def test_evidence_id_for_ref_unambiguous_delimiter_encoding(self):
        ev1, dig1 = evidence_id_for_ref("same-ref", tenant_id="a|b", resource_id="c")
        ev2, dig2 = evidence_id_for_ref("same-ref", tenant_id="a", resource_id="b|c")
        self.assertEqual(dig1, dig2)
        self.assertNotEqual(ev1, ev2)
        # Both ingest cleanly into the shared pod without colliding on ms_evidence.evidence_id
        self.pod_state.allowed_tenants.update({"a|b", "a"})
        delim_map = {
            "first.example": ResourceMapping(tenant_id="a|b", resource_id="c"),
            "second.example": ResourceMapping(tenant_id="a", resource_id="b|c"),
        }
        delim_client = MeasurementPodClient(MeasurementPodConfig(
            base_url=self.pod_url,
            bearer_token="scoped-orrery-token",
            resource_map=delim_map,
            tenant_id="a",
            allow_loopback_http=True,
        ))
        # Combined multi-tenant call MUST fail closed rather than downgrading to sequential writes!
        with self.assertRaisesRegex(ValueError, "single tenant"):
            delim_client.record_receipts(
                [
                    ("first.example", "gsc_clicks", "Property", "gsc:web", "2026-11-01", "2026-11-07", "d1", 1, None, "same-ref"),
                    ("second.example", "gsc_clicks", "Property", "gsc:web", "2026-11-01", "2026-11-07", "d2", 2, None, "same-ref"),
                ],
                allow_multi_group=True,
            )
        # Publishing each tenant in its own single-tenant atomic call succeeds without evidence_id collision!
        res1 = delim_client.record_receipts(
            [("first.example", "gsc_clicks", "Property", "gsc:web", "2026-11-01", "2026-11-07", "d1", 1, None, "same-ref")],
        )
        res2 = delim_client.record_receipts(
            [("second.example", "gsc_clicks", "Property", "gsc:web", "2026-11-01", "2026-11-07", "d2", 2, None, "same-ref")],
        )
        self.assertEqual(res1, {"inserted": 1, "duplicates": 0})
        self.assertEqual(res2, {"inserted": 1, "duplicates": 0})
        self.assertIn(ev1, self.pod_state.evidence_by_id)
        self.assertIn(ev2, self.pod_state.evidence_by_id)

    def test_replay_and_append_receipt_referencing_already_imported_zip_evidence(self):
        svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        zip_bytes = _sample_gsc_zip("callfinix.com")
        digest = hashlib.sha256(zip_bytes).hexdigest()
        import_receipt(svc, zip_bytes, "gsc", "callfinix.com", "https://callfinix.com/")

        # Find an actual imported receipt from overview and replay it unchanged via record() (no source bytes)
        ov = svc.overview()
        cf = next(p for p in ov["properties"] if p["domain"] == "callfinix.com")
        clicks = next(s for s in cf["series"] if s["metric"] == "gsc_clicks" and s["scope"] == "Property")
        h0 = clicks["history"][0]
        unchanged = {
            "domain": "callfinix.com",
            "metric": "gsc_clicks",
            "scope": clicks["scope"],
            "method": clicks["method"],
            "start_date": h0["start_date"],
            "end_date": h0["end_date"],
            "run_id": h0["run_id"],
            "numerator": h0["numerator"],
            "evidence": h0["evidence"],
        }
        # 1. Replay via same store (local measurement_sources present) -> clean no-op
        self.assertEqual(svc.record(unchanged), {"inserted": 0, "duplicates": 1})

        # 2. Replay via fresh store WITHOUT local measurement_sources (pod metadata fallback) -> clean no-op
        remote_dir = self.data_dir / "remote-only-replay"
        remote_dir.mkdir()
        remote_svc = MeasurementService(MissionStore(remote_dir), authority="pod", pod_client=self.pod_client)
        self.assertEqual(remote_svc.record(unchanged), {"inserted": 0, "duplicates": 1})

        # 3. Adding a new receipt referencing the same already-imported digest succeeds without evidence collision
        self.assertEqual(
            remote_svc.record({
                "domain": "callfinix.com",
                "metric": "gsc_indexed",
                "scope": "https://callfinix.com/new-page",
                "method": "url_inspection",
                "start_date": "2026-11-15",
                "end_date": "2026-11-15",
                "run_id": "idx-same-zip",
                "numerator": 1,
                "denominator": 1,
                "evidence": f"sha256:{digest}",
            }),
            {"inserted": 1, "duplicates": 0},
        )

    def test_interactive_mixed_source_and_501_to_1000_batches_commit_atomically(self):
        svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        ev_a = "sha256:" + "1" * 64
        ev_b = "sha256:" + "2" * 64

        # 1. Mixed source families & evidence handles without raw source bytes -> commits atomically
        mixed = [
            {
                "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property", "method": "gsc:web",
                "start_date": "2026-11-01", "end_date": "2026-11-07", "run_id": "mix-api-1",
                "numerator": 11, "evidence": ev_a,
            },
            {
                "domain": "mediwells.com", "metric": "signup_click_rate", "scope": "cta:hero", "method": "posthog",
                "start_date": "2026-11-01", "end_date": "2026-11-07", "run_id": "mix-api-2",
                "numerator": 2, "denominator": 10, "evidence": ev_b,
            },
        ]
        self.assertEqual(svc.record_many(mixed), {"inserted": 2, "duplicates": 0})
        self.assertEqual(svc.record_many(mixed), {"inserted": 0, "duplicates": 2})

        # 2. Mixed batch where group 2 conflicts -> rolls back ALL groups (0 new observations committed!)
        before = len(self.pod_state.observations)
        with self.assertRaisesRegex(ValueError, "conflicting replay"):
            svc.record_many([
                {
                    "domain": "quoteotter.com", "metric": "gsc_clicks", "scope": "Property", "method": "gsc:web",
                    "start_date": "2026-11-01", "end_date": "2026-11-07", "run_id": "should-abort",
                    "numerator": 99, "evidence": ev_a,
                },
                {
                    **mixed[1],
                    "numerator": 9,
                },
            ])
        self.assertEqual(len(self.pod_state.observations), before)

        # 3. Homogeneous 501-observation batch via public record_many() -> commits atomically in one call!
        batch_501 = [
            {
                "domain": "callfinix.com", "metric": "gsc_clicks", "scope": f"page:/p/{i}", "method": "gsc:web",
                "start_date": "2026-11-08", "end_date": "2026-11-14", "run_id": "bulk-501",
                "numerator": i, "evidence": ev_a,
            }
            for i in range(501)
        ]
        self.assertEqual(svc.record_many(batch_501), {"inserted": 501, "duplicates": 0})

    def test_reconciliation_rejects_near_float_numerator_mismatch_even_when_rounded_ratio_matches(self):
        local_svc = MeasurementService(self.store, authority="local")
        ev_ref = "sha256:" + "9" * 64
        local_svc.record({
            "domain": "callfinix.com",
            "metric": "gsc_position",
            "scope": "Property",
            "method": "gsc:web",
            "start_date": "2026-11-01",
            "end_date": "2026-11-07",
            "run_id": "exact-pos",
            "numerator": 1000000000,
            "denominator": 1000000000,
            "evidence": ev_ref,
        })
        snap_path = self.data_dir / "exact-snap.sqlite3"
        manifest_path = self.data_dir / "exact-snap.manifest.json"
        create_protected_snapshot(self.data_dir / "orrery.sqlite3", snap_path, manifest_path)
        mig = migrate_snapshot_to_pod(snap_path, manifest_path, self.pod_client, verify_replay=True)
        self.assertTrue(mig["reconciliation"]["reconciled"])

        # Mutate pod numerator by 1e-7 (format_decimal_ratio rounds 1.0000000000000001 to "1",
        # matching expected_text, while exact canonical numerator differs!)
        for obs in self.pod_state.observations.values():
            obs["numerator"] = 1000000000.0000001
        rec = reconcile_snapshot_with_pod(snap_path, manifest_path, self.pod_client)
        self.assertFalse(rec["reconciled"])
        self.assertEqual(rec["value_mismatches"], 1)

    def test_large_manual_gsc_zip_import_over_1000_rows_is_atomic_on_stage_failure(self):
        # Build a valid GSC ZIP producing > 1,000 receipts (260 pages -> 1,072+ observations)
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("Chart.csv", "Date,Clicks,Impressions,CTR,Position\n2026-11-02,10,100,10%,4\n")
            pages = ["Top pages,Clicks,Impressions,CTR,Position"]
            for i in range(260):
                pages.append(f"https://callfinix.com/p/{i},1,10,10%,4")
            archive.writestr("Pages.csv", "\n".join(pages) + "\n")
            archive.writestr("Queries.csv", "Top queries,Clicks,Impressions,CTR,Position\ncallfinix,10,100,10%,4\n")
            archive.writestr("Filters.csv", "Filter,Value\nSearch type,Web\n")
        big_zip = stream.getvalue()
        digest = hashlib.sha256(big_zip).hexdigest()

        svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        self.pod_state.observations.clear()
        self.pod_state.stage_call_count = 0
        self.pod_state.fail_on_stage_call = 2
        with self.assertRaises(MeasurementUnavailableError):
            import_receipt(svc, big_zip, "gsc", "callfinix.com", "https://callfinix.com/")
        self.pod_state.fail_on_stage_call = None

        # ZERO rows committed in pod, ZERO visible in overview, staged import discarded, local source rolled back!
        self.assertEqual(len(self.pod_state.observations), 0)
        self.assertEqual(len(self.pod_state.staged_imports), 0)
        cf = next(p for p in svc.overview()["properties"] if p["domain"] == "callfinix.com")
        self.assertEqual(cf["series"], [])
        with closing(svc.store._connect()) as conn:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM measurement_sources WHERE digest=?", (digest,)).fetchone()[0], 0
            )

        # Clean retry commits all 1,048+ observations atomically in ONE commit transaction!
        res = import_receipt(svc, big_zip, "gsc", "callfinix.com", "https://callfinix.com/")
        self.assertGreater(res["inserted"], 1000)
        self.assertEqual(len(self.pod_state.observations), res["inserted"])

    def test_same_window_tie_break_preserves_insertion_order_across_migration_and_post_cutover(self):
        local_svc = MeasurementService(self.store, authority="local")
        ev = "sha256:" + "c" * 64
        # Insert z-first=1, then a-second=0 for the exact same window
        local_svc.record({
            "domain": "callfinix.com", "metric": "gsc_indexed", "scope": "https://callfinix.com/tie",
            "method": "url_inspection", "start_date": "2026-11-10", "end_date": "2026-11-10",
            "run_id": "z-first", "numerator": 1, "denominator": 1, "evidence": ev,
        })
        local_svc.record({
            "domain": "callfinix.com", "metric": "gsc_indexed", "scope": "https://callfinix.com/tie",
            "method": "url_inspection", "start_date": "2026-11-10", "end_date": "2026-11-10",
            "run_id": "a-second", "numerator": 0, "denominator": 1, "evidence": ev,
        })
        local_series = next(
            s for p in local_svc.overview()["properties"] if p["domain"] == "callfinix.com"
            for s in p["series"] if s["scope"] == "https://callfinix.com/tie"
        )
        self.assertEqual((local_series["run_id"], local_series["value"]), ("a-second", 0.0))

        snap_path = self.data_dir / "tie-snap.sqlite3"
        manifest_path = self.data_dir / "tie-snap.manifest.json"
        create_protected_snapshot(self.data_dir / "orrery.sqlite3", snap_path, manifest_path)
        mig = migrate_snapshot_to_pod(snap_path, manifest_path, self.pod_client, verify_replay=True)
        self.assertTrue(mig["reconciliation"]["reconciled"], mig)
        self.assertTrue(mig["reconciliation"]["series_projection_match"])

        pod_svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        pod_series = next(
            s for p in pod_svc.overview()["properties"] if p["domain"] == "callfinix.com"
            for s in p["series"] if s["scope"] == "https://callfinix.com/tie"
        )
        self.assertEqual((pod_series["run_id"], pod_series["value"]), ("a-second", 0.0))

        # Post-cutover writes also preserve insertion order: z-post=1 then a-post=0 -> displays 0 (a-post)
        pod_svc.record({
            "domain": "mediwells.com", "metric": "gsc_indexed", "scope": "https://mediwells.com/tie",
            "method": "url_inspection", "start_date": "2026-11-11", "end_date": "2026-11-11",
            "run_id": "z-post", "numerator": 1, "denominator": 1, "evidence": ev,
        })
        pod_svc.record({
            "domain": "mediwells.com", "metric": "gsc_indexed", "scope": "https://mediwells.com/tie",
            "method": "url_inspection", "start_date": "2026-11-11", "end_date": "2026-11-11",
            "run_id": "a-post", "numerator": 0, "denominator": 1, "evidence": ev,
        })
        mw_series = next(
            s for p in pod_svc.overview()["properties"] if p["domain"] == "mediwells.com"
            for s in p["series"] if s["scope"] == "https://mediwells.com/tie"
        )
        self.assertEqual((mw_series["run_id"], mw_series["value"]), ("a-post", 0.0))

    def test_101_distinct_evidence_group_batch_commits_atomically(self):
        svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        batch_101 = [
            {
                "domain": "callfinix.com", "metric": "gsc_clicks", "scope": f"page:/g101/{i}",
                "method": "gsc:web", "start_date": "2026-11-12", "end_date": "2026-11-12",
                "run_id": f"g101-{i}", "numerator": i, "evidence": f"distinct-report-{i}",
            }
            for i in range(101)
        ]
        self.assertEqual(svc.record_many(batch_101), {"inserted": 101, "duplicates": 0})
        self.assertEqual(svc.record_many(batch_101), {"inserted": 0, "duplicates": 101})

    def test_returned_opaque_evidence_ref_replays_unchanged(self):
        svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        private_ref = "/Users/admin/private/url-inspection-report-42.json"
        self.assertEqual(
            svc.record({
                "domain": "callfinix.com", "metric": "gsc_indexed", "scope": "https://callfinix.com/opaque",
                "method": "url_inspection", "start_date": "2026-11-13", "end_date": "2026-11-13",
                "run_id": "opaque-1", "numerator": 1, "denominator": 1, "evidence": private_ref,
            }),
            {"inserted": 1, "duplicates": 0},
        )
        ov = svc.overview()
        self.assertNotIn(private_ref, json.dumps(ov))
        series = next(
            s for p in ov["properties"] if p["domain"] == "callfinix.com"
            for s in p["series"] if s["scope"] == "https://callfinix.com/opaque"
        )
        self.assertTrue(series["evidence"].startswith("evidence:ev_"))
        # Replaying the exact returned fields from overview() MUST succeed as an idempotent no-op!
        self.assertEqual(
            svc.record({
                "domain": "callfinix.com", "metric": series["metric"], "scope": series["scope"],
                "method": series["method"], "start_date": series["start_date"], "end_date": series["end_date"],
                "run_id": series["run_id"], "numerator": series["numerator"],
                "denominator": series["denominator"], "evidence": series["evidence"],
            }),
            {"inserted": 0, "duplicates": 1},
        )

    def test_all_unknown_zero_denominator_rate_group_succeeds_without_not_collected_error(self):
        svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        res = svc.record({
            "domain": "callfinix.com",
            "metric": "signup_click_rate",
            "scope": "cta:zero-denom",
            "method": "posthog",
            "start_date": "2026-11-14",
            "end_date": "2026-11-14",
            "run_id": "zero-den-1",
            "numerator": 0,
            "denominator": 0,
            "evidence": "sha256:" + "a" * 64,
        })
        self.assertEqual(res, {"inserted": 1, "duplicates": 0})
        ov = svc.overview()
        cf = next(p for p in ov["properties"] if p["domain"] == "callfinix.com")
        s = next(x for x in cf["series"] if x["scope"] == "cta:zero-denom")
        self.assertIsNone(s["value"])
        self.assertEqual(s["value_status"], "unknown")
        self.assertEqual(s["coverage_status"], "partial")

    def test_malformed_publish_response_marks_ambiguous_and_preserves_staged_source(self):
        svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        raw_bytes = b"malformed-response-source-bytes"
        digest = hashlib.sha256(raw_bytes).hexdigest()
        ev_ref = f"sha256:{digest}"
        self.pod_state.malformed_publish_response = True
        try:
            with self.assertRaises(MeasurementUnavailableError) as ctx:
                svc.record_many(
                    [
                        {
                            "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property",
                            "method": "gsc:web", "start_date": "2026-11-15", "end_date": "2026-11-15",
                            "run_id": "mal-1", "numerator": 5, "evidence": ev_ref,
                        },
                        {
                            "domain": "callfinix.com", "metric": "aeo_citation", "scope": "Q-mal",
                            "method": "model-a", "start_date": "2026-11-15", "end_date": "2026-11-15",
                            "run_id": "mal-1", "numerator": 1, "denominator": 1, "evidence": ev_ref,
                        },
                    ],
                    source=(digest, raw_bytes, "json"),
                )
        finally:
            self.pod_state.malformed_publish_response = False
        self.assertTrue(getattr(ctx.exception, "_orrery_ambiguous_publish", False))
        # Staged local source bytes MUST be preserved and read-repaired!
        self.assertEqual(svc.source(digest), (raw_bytes, "json"))

    def test_raw_evidence_rejects_token_reuse_and_requires_evidence_read_capability(self):
        with self.assertRaisesRegex(ValueError, "distinct"):
            MeasurementPodConfig(
                base_url=self.pod_url,
                bearer_token="scoped-orrery-token",
                raw_evidence_token="scoped-orrery-token",
                resource_map=self.resource_map,
                tenant_id="orrery",
                allow_loopback_http=True,
            )
        # Even a distinct token lacking evidence:read capability MUST be rejected by /evidence/:id/authorize!
        non_raw_client = MeasurementPodClient(MeasurementPodConfig(
            base_url=self.pod_url,
            bearer_token="scoped-orrery-token",
            raw_evidence_token="other-invalid-raw-token",
            resource_map=self.resource_map,
            tenant_id="orrery",
            allow_loopback_http=True,
        ))
        svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        raw_bytes = b"cap-check-bytes"
        digest = hashlib.sha256(raw_bytes).hexdigest()
        svc.record_many(
            [{
                "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property",
                "method": "gsc:web", "start_date": "2026-11-16", "end_date": "2026-11-16",
                "run_id": "cap-1", "numerator": 1, "evidence": f"sha256:{digest}",
            }],
            source=(digest, raw_bytes, "json"),
        )
        svc_bad_raw = MeasurementService(self.store, authority="pod", pod_client=non_raw_client)
        with self.assertRaises(MeasurementPodAuthError):
            svc_bad_raw.source(digest)

    def test_staged_import_rejects_over_50_chunks_instead_of_downgrading_and_enforces_exact_1mb_byte_bound(self):
        # 1. Even with batch_size=200 (migrate CLI default), 10,001 rows pack into <= 50 staged chunks using 1,000-obs chunks!
        small_bs_client = MeasurementPodClient(MeasurementPodConfig(
            base_url=self.pod_url,
            bearer_token="scoped-orrery-token",
            raw_evidence_token="scoped-raw-evidence-token",
            resource_map=self.resource_map,
            tenant_id="orrery",
            batch_size=200,
            max_atomic_observations=1000,
            allow_loopback_http=True,
        ))
        ev_ref = "sha256:" + "b" * 64
        # 2. Uneven observation sizes: 1,001 observations with large scopes MUST keep every staged request <= 1,000,000 bytes!
        self.pod_state.stage_payload_sizes.clear()
        self.pod_state.ingest_call_count = 0
        uneven_receipts = [
            (
                "callfinix.com", "gsc_clicks",
                f"https://callfinix.com/u/{i}/" + ("x" * (1600 if i % 2 == 0 else 10)),
                "gsc:web", "2026-11-17", "2026-11-17", "uneven-run", i, None, ev_ref,
            )
            for i in range(1001)
        ]
        out = small_bs_client.record_receipts(uneven_receipts, allow_multi_group=True)
        self.assertEqual(out, {"inserted": 1001, "duplicates": 0})
        self.assertEqual(self.pod_state.ingest_call_count, 0)
        self.assertGreaterEqual(len(self.pod_state.stage_payload_sizes), 2)
        for sz in self.pod_state.stage_payload_sizes:
            self.assertLessEqual(sz, 1_000_000, f"Stage request exceeded 1,000,000 bytes: {sz}")

        # 3. Exceeding 50 chunks fails closed BEFORE sending any stage/ingest requests (NEVER downgrades to sequential writes!)
        tiny_atomic_client = MeasurementPodClient(MeasurementPodConfig(
            base_url=self.pod_url,
            bearer_token="scoped-orrery-token",
            raw_evidence_token="scoped-raw-evidence-token",
            resource_map=self.resource_map,
            tenant_id="orrery",
            batch_size=20,
            max_atomic_observations=20,
            allow_loopback_http=True,
        ))
        before_stage = self.pod_state.stage_call_count
        before_ingest = self.pod_state.ingest_call_count
        with self.assertRaisesRegex(ValueError, "50 chunks"):
            tiny_atomic_client.record_receipts(uneven_receipts, allow_multi_group=True)
        self.assertEqual(self.pod_state.stage_call_count, before_stage)
        self.assertEqual(self.pod_state.ingest_call_count, before_ingest)

    def test_nested_dimensions_evidence_ref_is_sanitized_in_overview(self):
        svc = MeasurementService(self.store, authority="pod", pod_client=self.pod_client)
        svc.record({
            "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property",
            "method": "gsc:web", "start_date": "2026-11-18", "end_date": "2026-11-18",
            "run_id": "dim-leak-1", "numerator": 3, "evidence": "sha256:" + "e" * 64,
        })
        secret_locator = "/Users/admin/private/secret-token-xyz-999.zip"
        for obs in self.pod_state.observations.values():
            if obs["dimensions"].get("run_id") == "dim-leak-1":
                obs["dimensions"]["evidence_ref"] = secret_locator
        ov = svc.overview()
        self.assertNotIn(secret_locator, json.dumps(ov))

    def test_reconciliation_detects_source_provenance_and_comparability_divergence(self):
        local_svc = MeasurementService(self.store, authority="local")
        ev = "sha256:" + "f" * 64
        for idx, day in enumerate(("2026-11-02", "2026-11-09"), start=1):
            local_svc.record({
                "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property",
                "method": "gsc:web", "start_date": day, "end_date": day,
                "run_id": f"prov-{idx}", "numerator": idx * 10, "evidence": ev,
            })
        snap_path = self.data_dir / "prov-snap.sqlite3"
        manifest_path = self.data_dir / "prov-snap.manifest.json"
        create_protected_snapshot(self.data_dir / "orrery.sqlite3", snap_path, manifest_path)
        mig = migrate_snapshot_to_pod(snap_path, manifest_path, self.pod_client, verify_replay=True)
        self.assertTrue(mig["reconciliation"]["reconciled"], mig)

        # Mutate one migrated observation's source in pod so runtime overview marks series comparable=False!
        for obs in self.pod_state.observations.values():
            if obs["dimensions"].get("run_id") == "prov-2":
                obs["source"] = "different_source"
        rec = reconcile_snapshot_with_pod(snap_path, manifest_path, self.pod_client)
        self.assertFalse(rec["reconciled"])
        self.assertGreater(rec["provenance_mismatches"], 0)
        self.assertGreater(rec["incompatible_series"], 0)
        self.assertFalse(rec["series_projection_match"])

    def test_huge_int_and_incomplete_publish_responses_preserve_staged_evidence(self):
        # 1. HTTP 200 with 5,000-digit integer triggers ValueError in Python json.loads(); MUST be ambiguous & keep staged blob!
        for case_label, raw_body in (
            ("huge-int", (b'{"inserted":' + b"9" * 5000 + b',"replayedNoop":0}')),
            ("missing-replayed-noop", b'{"inserted":0}'),
        ):
            with self.subTest(case=case_label):
                case_dir = self.data_dir / f"malformed-{case_label}"
                case_dir.mkdir()
                svc = MeasurementService(MissionStore(case_dir), authority="pod", pod_client=self.pod_client)
                raw_bytes = f"evidence-{case_label}".encode("utf-8")
                digest = hashlib.sha256(raw_bytes).hexdigest()
                self.pod_state.observations.clear()
                self.pod_state.evidence_by_id.clear()
                self.pod_state.raw_publish_body = raw_body
                try:
                    with self.assertRaises(MeasurementUnavailableError) as ctx:
                        svc.record_many(
                            [{
                                "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property",
                                "method": "gsc:web", "start_date": "2026-11-19", "end_date": "2026-11-19",
                                "run_id": f"bad-{case_label}", "numerator": 4, "evidence": f"sha256:{digest}",
                            }],
                            source=(digest, raw_bytes, "json"),
                        )
                finally:
                    self.pod_state.raw_publish_body = None
                self.assertTrue(getattr(ctx.exception, "_orrery_ambiguous_publish", False))
                self.assertTrue(getattr(ctx.exception, "_orrery_state_dirty", False))
                self.assertEqual(len(self.pod_state.observations), 1)
                with closing(svc.store._connect()) as conn:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM measurement_sources WHERE digest=?", (digest,)).fetchone()[0], 1)
                    self.assertEqual(conn.execute("SELECT committed FROM measurement_evidence_index WHERE digest=?", (digest,)).fetchone()[0], 0)
                # Read-repair serves bytes and promotes committed=1
                self.assertEqual(svc.source(digest), (raw_bytes, "json"))

    def test_concurrent_importers_rollback_cannot_delete_other_importers_evidence(self):
        # Two separate MeasurementService instances sharing one SQLite DB (e.g. server + CLI importer)
        svc_a = MeasurementService(MissionStore(self.data_dir), authority="pod", pod_client=self.pod_client)
        svc_b = MeasurementService(MissionStore(self.data_dir), authority="pod", pod_client=self.pod_client)
        raw_bytes = b"shared-concurrent-evidence-payload"
        digest = hashlib.sha256(raw_bytes).hexdigest()
        mappings = [self.pod_client.config.resolve_resource("callfinix.com")]

        # A stages, then B stages the same source before A rolls back definitively
        staged_a = svc_a._stage_source((digest, raw_bytes, "json"), mappings)
        staged_b = svc_b._stage_source((digest, raw_bytes, "json"), mappings)
        svc_a._rollback_staged_source(staged_a)

        # B's lease MUST have protected both the source blob and pending ownership row!
        with closing(svc_b.store._connect()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM measurement_sources WHERE digest=?", (digest,)).fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM measurement_evidence_index WHERE digest=?", (digest,)).fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM measurement_evidence_staging WHERE digest=?", (digest,)).fetchone()[0], 1)

        # B publishes and commits cleanly using its pre-staged lease
        res = svc_b.record_many(
            [{
                "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property",
                "method": "gsc:web", "start_date": "2026-11-20", "end_date": "2026-11-20",
                "run_id": "conc-b-1", "numerator": 11, "evidence": f"sha256:{digest}",
            }],
            source=(digest, raw_bytes, "json"),
            pre_staged_token=staged_b["stage_token"],
        )
        self.assertEqual(res, {"inserted": 1, "duplicates": 0})
        with closing(svc_b.store._connect()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM measurement_sources WHERE digest=?", (digest,)).fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT committed FROM measurement_evidence_index WHERE digest=?", (digest,)).fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM measurement_evidence_staging WHERE digest=?", (digest,)).fetchone()[0], 0)
        self.assertEqual(svc_b.source(digest), (raw_bytes, "json"))

    def test_multi_tenant_and_oversized_multi_tenant_imports_fail_closed_without_sequential_downgrade(self):
        self.pod_state.allowed_tenants.update({"tenant-a", "tenant-b"})
        mt_map = {
            "a.example": ResourceMapping(tenant_id="tenant-a", resource_id="site:a.example"),
            "b.example": ResourceMapping(tenant_id="tenant-b", resource_id="site:b.example"),
        }
        mt_client = MeasurementPodClient(MeasurementPodConfig(
            base_url=self.pod_url,
            bearer_token="scoped-orrery-token",
            raw_evidence_token="scoped-raw-evidence-token",
            resource_map=mt_map,
            tenant_id="tenant-a",
            allow_loopback_http=True,
        ))
        ev_ref = "sha256:" + "a" * 64
        oversized_mt = [
            ("a.example" if i < 10_001 else "b.example", "gsc_clicks", f"https://s/{i}", "gsc:web",
             "2026-11-20", "2026-11-20", "mt-over", i, None, ev_ref)
            for i in range(20_001)
        ]
        before_runs = self.pod_state.run_call_count
        before_ingest = self.pod_state.ingest_call_count
        before_stage = self.pod_state.stage_call_count
        with self.assertRaisesRegex(ValueError, "20000"):
            mt_client.record_receipts(oversized_mt, allow_multi_group=True)
        with self.assertRaisesRegex(ValueError, "single tenant"):
            mt_client.record_receipts([oversized_mt[0], oversized_mt[-1]], allow_multi_group=True)
        self.assertEqual(self.pod_state.run_call_count, before_runs)
        self.assertEqual(self.pod_state.ingest_call_count, before_ingest)
        self.assertEqual(self.pod_state.stage_call_count, before_stage)

    def test_cloudflare_controller_env_allowlist_matches_python_from_env_1_to_1(self):
        import re
        controller_src = (Path(__file__).resolve().parent.parent / "cloudflare" / "controller.mjs").read_text(encoding="utf-8")
        forwarded = re.findall(r"'(ORRERY_MEASUREMENT_[A-Z0-9_]+)'", controller_src)
        self.assertEqual(len(forwarded), 13, forwarded)
        self.assertNotIn("ORRERY_MEASUREMENT_TIMEOUT_SECONDS", forwarded)
        self.assertNotIn("ORRERY_MEASUREMENT_BATCH_SIZE", forwarded)
        self.assertNotIn("ORRERY_MEASUREMENT_MAX_ATOMIC_OBSERVATIONS", forwarded)
        # Supply non-default values for every forwarded env var and assert from_env() consumes every single one
        map_file = self.data_dir / "rmap.json"
        map_json = json.dumps({"callfinix.com": {"tenantId": "custom-tenant", "resourceId": "site:callfinix.com", "rawEvidenceAllowed": True}})
        map_file.write_text(map_json, encoding="utf-8")
        env = {
            "ORRERY_MEASUREMENT_AUTHORITY": "pod",
            "ORRERY_MEASUREMENT_FREEZE_WRITES": "1",
            "ORRERY_MEASUREMENT_POD_URL": self.pod_url,
            "ORRERY_MEASUREMENT_POD_TOKEN": "scoped-orrery-token",
            "ORRERY_MEASUREMENT_RAW_EVIDENCE_TOKEN": "scoped-raw-evidence-token",
            "ORRERY_MEASUREMENT_TENANT_ID": "custom-tenant",
            "ORRERY_MEASUREMENT_RESOURCE_MAP": map_json,
            "ORRERY_MEASUREMENT_RESOURCE_MAP_FILE": str(map_file),
            "ORRERY_MEASUREMENT_POD_VERSION": "2026-07-28",
            "ORRERY_MEASUREMENT_POD_TIMEOUT_S": "45",
            "ORRERY_MEASUREMENT_POD_MAX_BYTES": "2097152",
            "ORRERY_MEASUREMENT_POD_BATCH_SIZE": "125",
            "ORRERY_MEASUREMENT_ALLOW_LOOPBACK_HTTP": "1",
        }
        self.assertEqual(set(forwarded), set(env.keys()))
        svc = MeasurementService.from_env(self.store, env)
        self.assertEqual(svc.authority, "pod")
        self.assertTrue(svc.freeze_writes)
        cfg = svc.pod_client.config
        self.assertEqual(cfg.timeout_s, 45.0)
        self.assertEqual(cfg.max_response_bytes, 2097152)
        self.assertEqual(cfg.batch_size, 125)
        self.assertEqual(cfg.tenant_id, "custom-tenant")
        self.assertTrue(cfg.allow_loopback_http)
        self.assertEqual(cfg.raw_evidence_token, "scoped-raw-evidence-token")
        self.assertEqual(cfg.expected_api_version, "2026-07-28")

    def test_reference_only_writer_rejects_uncommitted_local_source_so_rollback_cannot_orphan_observations(self):
        svc_a = MeasurementService(MissionStore(self.data_dir), authority="pod", pod_client=self.pod_client)
        svc_b = MeasurementService(MissionStore(self.data_dir), authority="pod", pod_client=self.pod_client)
        raw_bytes = b"pending-source-cannot-be-referenced-early"
        digest = hashlib.sha256(raw_bytes).hexdigest()
        mappings = [self.pod_client.config.resolve_resource("callfinix.com")]

        # 1. Importer A stages source (committed=0, lease active)
        staged_a = svc_a._stage_source((digest, raw_bytes, "json"), mappings)
        before_obs = len(self.pod_state.observations)
        before_http = self.pod_state.total_http_requests

        # 2. Reference-only writer B (source=None) MUST fail closed before any pod write!
        with self.assertRaisesRegex(ValueError, "not committed yet"):
            svc_b.record_many([{
                "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property",
                "method": "gsc:web", "start_date": "2026-11-21", "end_date": "2026-11-21",
                "run_id": "ref-early-1", "numerator": 7, "evidence": f"sha256:{digest}",
            }])
        self.assertEqual(len(self.pod_state.observations), before_obs)
        self.assertEqual(self.pod_state.total_http_requests, before_http)

        # 3. Importer A rolls back cleanly (zero orphaned observations!)
        svc_a._rollback_staged_source(staged_a)
        with closing(svc_a.store._connect()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM measurement_sources WHERE digest=?", (digest,)).fetchone()[0], 0)

        # 4. Once A actually imports & commits the source (committed=1), reference-only writer B succeeds cleanly!
        svc_a.record_many(
            [{
                "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property",
                "method": "gsc:web", "start_date": "2026-11-21", "end_date": "2026-11-21",
                "run_id": "ref-commit-1", "numerator": 7, "evidence": f"sha256:{digest}",
            }],
            source=(digest, raw_bytes, "json"),
        )
        res_b = svc_b.record_many([{
            "domain": "callfinix.com", "metric": "gsc_impressions", "scope": "Property",
            "method": "gsc:web", "start_date": "2026-11-21", "end_date": "2026-11-21",
            "run_id": "ref-commit-2", "numerator": 70, "evidence": f"sha256:{digest}",
        }])
        self.assertEqual(res_b, {"inserted": 1, "duplicates": 0})
        self.assertEqual(svc_b.source(digest), (raw_bytes, "json"))

    def test_migrate_snapshot_rejects_multi_tenant_and_oversized_before_any_network_call(self):
        # 1. Two-tenant snapshot MUST fail closed with ZERO HTTP requests to pod (no /health, /definitions, /resources!)
        mt_dir = self.data_dir / "mt-mig"
        mt_dir.mkdir()
        mt_store = MissionStore(mt_dir)
        local_svc = MeasurementService(mt_store, authority="local")
        ev = "sha256:" + "c" * 64
        local_svc.record({
            "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "Property",
            "method": "gsc:web", "start_date": "2026-11-21", "end_date": "2026-11-21",
            "run_id": "mt-1", "numerator": 3, "evidence": ev,
        })
        local_svc.record({
            "domain": "mediwells.com", "metric": "gsc_clicks", "scope": "Property",
            "method": "gsc:web", "start_date": "2026-11-21", "end_date": "2026-11-21",
            "run_id": "mt-2", "numerator": 4, "evidence": ev,
        })
        snap_path = mt_dir / "mt-snap.sqlite3"
        manifest_path = mt_dir / "mt-snap.manifest.json"
        create_protected_snapshot(mt_dir / "orrery.sqlite3", snap_path, manifest_path)

        mt_map = {
            "callfinix.com": ResourceMapping(tenant_id="tenant-a", resource_id="site:callfinix.com"),
            "mediwells.com": ResourceMapping(tenant_id="tenant-b", resource_id="site:mediwells.com"),
            "quoteotter.com": ResourceMapping(tenant_id="tenant-a", resource_id="site:quoteotter.com"),
        }
        mt_client = MeasurementPodClient(MeasurementPodConfig(
            base_url=self.pod_url,
            bearer_token="scoped-orrery-token",
            raw_evidence_token="scoped-raw-evidence-token",
            resource_map=mt_map,
            tenant_id="tenant-a",
            allow_loopback_http=True,
        ))
        before_http = self.pod_state.total_http_requests
        with self.assertRaisesRegex(ValueError, "single tenant"):
            migrate_snapshot_to_pod(snap_path, manifest_path, mt_client)
        self.assertEqual(self.pod_state.total_http_requests, before_http)

        # 2. Oversized (>20,000 rows) single-tenant snapshot MUST ALSO fail with ZERO HTTP requests!
        over_dir = self.data_dir / "over-mig"
        over_dir.mkdir()
        over_store = MissionStore(over_dir)
        MeasurementService(over_store, authority="local")
        with closing(over_store._connect()) as conn, conn:
            conn.executemany(
                "INSERT INTO measurement_receipts (domain, metric, scope, method, start_date, end_date, run_id, numerator, denominator, evidence) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    ("callfinix.com", "gsc_clicks", f"https://callfinix.com/p/{i}", "gsc:web",
                     "2026-11-21", "2026-11-21", "over-run", i, None, ev)
                    for i in range(20_001)
                ],
            )
        over_snap = over_dir / "over-snap.sqlite3"
        over_manifest = over_dir / "over-snap.manifest.json"
        create_protected_snapshot(over_dir / "orrery.sqlite3", over_snap, over_manifest)
        before_http_2 = self.pod_state.total_http_requests
        with self.assertRaisesRegex(ValueError, "20000"):
            migrate_snapshot_to_pod(over_snap, over_manifest, self.pod_client)
        self.assertEqual(self.pod_state.total_http_requests, before_http_2)

    def test_client_sends_explicit_user_agent_header_for_cloudflare_edge_compatibility(self):
        self.pod_state.observed_user_agents.clear()
        self.pod_client.verify_version()
        self.assertEqual(self.pod_state.observed_user_agents, {"Orrery-MeasurementClient/1.0"})

    def test_collector_matrix_reads_multi_account_schedules_and_strips_unexpected_fields(self):
        self.pod_state.collector_schedules = [
            {
                "scheduleId": "sched_cf_gsc",
                "tenantId": "orrery",
                "resourceId": "site:callfinix.com",
                "connector": "gsc",
                "sourceResourceId": "sc-domain:callfinix.com",
                "credentialRef": "gsc:huw-quoteotter",
                "dailyRequestBudget": 250,
                "requestsUsedToday": 4,
                "zeroSpendConfirmed": True,
                "enabled": True,
                "cursorDate": "2026-11-24",
                "backlogDays": 0,
                "credentialConfigured": True,
                "credentialScopeAuthorized": True,
                "freshnessState": "fresh",
                "unexpectedCredentialLeak": "MUST_NEVER_PASS_THROUGH",
            },
            {
                "scheduleId": "sched_cf_bing",
                "tenantId": "orrery",
                "resourceId": "site:callfinix.com",
                "connector": "bing_webmaster",
                "sourceResourceId": "https://callfinix.com/",
                "credentialRef": "bing:huw-quoteotter",
                "dailyRequestBudget": 100,
                "requestsUsedToday": 1,
                "zeroSpendConfirmed": True,
                "enabled": True,
                "cursorDate": "2026-11-20",
                "backlogDays": 4,
                "credentialConfigured": True,
                "credentialScopeAuthorized": True,
                "freshnessState": "stale",
            },
            {
                "scheduleId": "sched_mw_gsc",
                "tenantId": "orrery",
                "resourceId": "site:mediwells.com",
                "connector": "gsc",
                "sourceResourceId": "sc-domain:mediwells.com",
                "credentialRef": "gsc:huw-mediwells",
                "dailyRequestBudget": 250,
                "requestsUsedToday": 0,
                "zeroSpendConfirmed": True,
                "enabled": True,
                "credentialConfigured": False,
                "credentialScopeAuthorized": False,
                "freshnessState": "blocked",
                "lastErrorClass": "credential_missing",
            },
            {
                "scheduleId": "sched_foreign_tenant",
                "tenantId": "other-tenant",
                "resourceId": "site:quoteotter.com",
                "connector": "gsc",
                "sourceResourceId": "sc-domain:quoteotter.com",
                "credentialRef": "gsc:foreign",
                "freshnessState": "fresh",
            },
        ]

        matrix = self.pod_client.read_collector_matrix({"callfinix.com", "mediwells.com", "quoteotter.com"})
        self.assertTrue(matrix["available"])
        self.assertEqual(matrix["authority"], "pod")
        self.assertEqual(matrix["summary"], {
            "total_sites": 3,
            "total_schedules": 3,
            "gsc_schedules": 2,
            "bing_schedules": 1,
            "fresh": 1,
            "stale": 1,
            "failing": 0,
            "blocked": 1,
            "never_collected": 0,
            "disabled": 0,
            "unscheduled_sites": 1,
        })
        by_domain = {row["domain"]: row for row in matrix["sites"]}
        self.assertEqual(by_domain["callfinix.com"]["gsc"]["credentialRef"], "gsc:huw-quoteotter")
        self.assertNotIn("unexpectedCredentialLeak", by_domain["callfinix.com"]["gsc"])
        self.assertEqual(by_domain["callfinix.com"]["bing"]["freshnessState"], "stale")
        self.assertEqual(by_domain["mediwells.com"]["gsc"]["freshnessState"], "blocked")
        self.assertIsNone(by_domain["mediwells.com"]["bing"])
        self.assertIsNone(by_domain["quoteotter.com"]["gsc"])
        self.assertIsNone(by_domain["quoteotter.com"]["bing"])

        accounts = {(a["credential_ref"], a["connector"]): a for a in matrix["accounts"]}
        self.assertEqual(accounts[("gsc:huw-quoteotter", "gsc")]["fresh_count"], 1)
        self.assertTrue(accounts[("gsc:huw-quoteotter", "gsc")]["authorized"])
        self.assertEqual(accounts[("bing:huw-quoteotter", "bing_webmaster")]["stale_count"], 1)
        self.assertFalse(accounts[("gsc:huw-mediwells", "gsc")]["configured"])
        self.assertFalse(accounts[("gsc:huw-mediwells", "gsc")]["authorized"])
        self.assertEqual(accounts[("gsc:huw-mediwells", "gsc")]["blocked_count"], 1)

    def test_collector_matrix_falls_back_to_resource_scoped_queries_and_fails_closed_when_unauthorized(self):
        scoped_state = _FakeMeasurementPodState(allowed_resources={"site:callfinix.com"})
        scoped_state.collector_schedules = [
            {
                "scheduleId": "sched_scoped_gsc",
                "tenantId": "orrery",
                "resourceId": "site:callfinix.com",
                "connector": "gsc",
                "sourceResourceId": "sc-domain:callfinix.com",
                "credentialRef": "gsc:huw-quoteotter",
                "credentialConfigured": True,
                "credentialScopeAuthorized": True,
                "freshnessState": "fresh",
            },
            {
                "scheduleId": "sched_unauth_gsc",
                "tenantId": "orrery",
                "resourceId": "site:mediwells.com",
                "connector": "gsc",
                "sourceResourceId": "sc-domain:mediwells.com",
                "credentialRef": "gsc:huw-mediwells",
                "credentialConfigured": True,
                "credentialScopeAuthorized": True,
                "freshnessState": "fresh",
            },
        ]
        server, url = _start_fake_pod(scoped_state)
        try:
            client = MeasurementPodClient(MeasurementPodConfig(
                base_url=url,
                bearer_token="scoped-orrery-token",
                raw_evidence_token="scoped-raw-evidence-token",
                resource_map=self.resource_map,
                tenant_id="orrery",
                allow_loopback_http=True,
            ))
            matrix = client.read_collector_matrix({"callfinix.com", "mediwells.com"})
            by_domain = {row["domain"]: row for row in matrix["sites"]}
            self.assertIsNotNone(by_domain["callfinix.com"]["gsc"])
            self.assertIsNone(by_domain["mediwells.com"]["gsc"])
            self.assertEqual(matrix["summary"]["total_schedules"], 1)

            # When zero mapped resources are authorized for the caller token, fail closed with MeasurementPodAuthError
            unauth_client = MeasurementPodClient(MeasurementPodConfig(
                base_url=url,
                bearer_token="scoped-orrery-token",
                raw_evidence_token="scoped-raw-evidence-token",
                resource_map={"mediwells.com": ResourceMapping(tenant_id="orrery", resource_id="site:mediwells.com")},
                tenant_id="orrery",
                allow_loopback_http=True,
            ))
            with self.assertRaises(MeasurementPodAuthError):
                unauth_client.read_collector_matrix({"mediwells.com"})
        finally:
            server.shutdown()
            server.server_close()

    def test_http_api_collector_matrix_in_local_and_pod_modes(self):
        local_svc = MeasurementService(self.store, authority="local")
        local_matrix = local_svc.collector_matrix()
        self.assertEqual(local_matrix["authority"], "local")
        self.assertFalse(local_matrix["available"])
        self.assertEqual(local_matrix["summary"]["total_schedules"], 0)
        self.assertGreater(local_matrix["summary"]["total_sites"], 0)

        self.pod_state.collector_schedules = [
            {
                "scheduleId": "sched_http_1",
                "tenantId": "orrery",
                "resourceId": "site:callfinix.com",
                "connector": "bing_webmaster",
                "sourceResourceId": "https://callfinix.com/",
                "credentialRef": "bing:walterhudson462",
                "dailyRequestBudget": 100,
                "requestsUsedToday": 2,
                "credentialConfigured": True,
                "credentialScopeAuthorized": True,
                "freshnessState": "fresh",
                "secretField": "DO_NOT_EXPOSURE",
            }
        ]
        env_keys = (
            "ORRERY_MEASUREMENT_AUTHORITY",
            "ORRERY_MEASUREMENT_POD_URL",
            "ORRERY_MEASUREMENT_POD_TOKEN",
            "ORRERY_MEASUREMENT_RAW_EVIDENCE_TOKEN",
            "ORRERY_MEASUREMENT_ALLOW_LOOPBACK_HTTP",
            "ORRERY_MEASUREMENT_RESOURCE_MAP",
        )
        backup = {k: os.environ.get(k) for k in env_keys}
        os.environ["ORRERY_MEASUREMENT_AUTHORITY"] = "pod"
        os.environ["ORRERY_MEASUREMENT_POD_URL"] = self.pod_url
        os.environ["ORRERY_MEASUREMENT_POD_TOKEN"] = "scoped-orrery-token"
        os.environ["ORRERY_MEASUREMENT_RAW_EVIDENCE_TOKEN"] = "scoped-raw-evidence-token"
        os.environ["ORRERY_MEASUREMENT_ALLOW_LOOPBACK_HTTP"] = "1"
        os.environ["ORRERY_MEASUREMENT_RESOURCE_MAP"] = json.dumps({
            "callfinix.com": {"tenantId": "orrery", "resourceId": "site:callfinix.com", "rawEvidenceAllowed": True},
            "mediwells.com": {"tenantId": "orrery", "resourceId": "site:mediwells.com", "rawEvidenceAllowed": False},
            "quoteotter.com": {"tenantId": "orrery", "resourceId": "site:quoteotter.com", "rawEvidenceAllowed": False},
        })
        try:
            http = InProcessOrreryServer(self)
            http.start()
            self.addCleanup(http.cleanup)
            self.addCleanup(http.stop)

            resp = http.get("/api/measurement/collectors")
            self.assertEqual(resp.status, 200, resp.body)
            payload = json.loads(resp.body.decode("utf-8"))
            self.assertTrue(payload["available"])
            self.assertEqual(payload["authority"], "pod")
            self.assertEqual(payload["summary"]["bing_schedules"], 1)
            self.assertEqual(payload["accounts"][0]["credential_ref"], "bing:walterhudson462")
            self.assertNotIn("DO_NOT_EXPOSURE", resp.body.decode("utf-8"))

            self.pod_state.force_500 = True
            err_resp = http.get("/api/measurement/collectors")
            self.assertEqual(err_resp.status, 503)
            self.assertNotIn("PRIVATE_UPSTREAM_500_DETAIL", err_resp.body.decode("utf-8"))
        finally:
            self.pod_state.force_500 = False
            for k, v in backup.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_collector_matrix_rejects_nested_secrets_raw_errors_malformed_types_missing_tenant_and_scoped_leakage(self):
        # Bypass fake-pod filtering so the client itself MUST defend against hostile/misbehaving upstream responses
        self.pod_state.bypass_collector_status_filtering = True
        try:
            self.pod_state.collector_schedules = [
                # Valid row with raw lastErrorMessage (must be stripped) + valid lastErrorClass
                {
                    "scheduleId": "sched_valid",
                    "tenantId": "orrery",
                    "resourceId": "site:callfinix.com",
                    "connector": "gsc",
                    "sourceResourceId": "sc-domain:callfinix.com",
                    "credentialRef": "gsc:huw-quoteotter",
                    "dailyRequestBudget": 20,
                    "requestsUsedToday": 1,
                    "credentialConfigured": True,
                    "credentialScopeAuthorized": True,
                    "freshnessState": "failing",
                    "lastErrorClass": "provider_rate_limited",
                    "lastErrorMessage": "RAW_APIKEY_CANARY_MUST_NOT_PASS",
                },
                # Nested secret inside allowlisted sourceResourceId -> entire row rejected
                {
                    "scheduleId": "sched_nested_secret",
                    "tenantId": "orrery",
                    "resourceId": "site:callfinix.com",
                    "connector": "bing_webmaster",
                    "sourceResourceId": {"access_token": "NESTED_SECRET_CANARY"},
                    "credentialRef": "bing:huw-quoteotter",
                    "freshnessState": "fresh",
                },
                # Object-valued freshnessState -> entire row rejected (cannot crash UI .replace())
                {
                    "scheduleId": "sched_bad_state",
                    "tenantId": "orrery",
                    "resourceId": "site:mediwells.com",
                    "connector": "gsc",
                    "sourceResourceId": "sc-domain:mediwells.com",
                    "credentialRef": "gsc:huw-mediwells",
                    "freshnessState": {"not": "a-string"},
                },
                # Missing / null / empty / foreign tenantId -> all rejected fail-closed
                {
                    "scheduleId": "sched_missing_tid",
                    "resourceId": "site:quoteotter.com",
                    "connector": "gsc",
                    "sourceResourceId": "sc-domain:quoteotter.com",
                    "credentialRef": "gsc:huw-quoteotter",
                    "freshnessState": "fresh",
                },
                {
                    "scheduleId": "sched_null_tid",
                    "tenantId": None,
                    "resourceId": "site:quoteotter.com",
                    "connector": "bing_webmaster",
                    "sourceResourceId": "https://quoteotter.com/",
                    "credentialRef": "bing:huw-quoteotter",
                    "freshnessState": "fresh",
                },
                {
                    "scheduleId": "sched_empty_tid",
                    "tenantId": "   ",
                    "resourceId": "site:mediwells.com",
                    "connector": "bing_webmaster",
                    "sourceResourceId": "https://mediwells.com/",
                    "credentialRef": "bing:huw-mediwells",
                    "freshnessState": "fresh",
                },
                {
                    "scheduleId": "sched_foreign_tid",
                    "tenantId": "tenant-other",
                    "resourceId": "site:quoteotter.com",
                    "connector": "gsc",
                    "sourceResourceId": "sc-domain:quoteotter.com",
                    "credentialRef": "gsc:foreign",
                    "freshnessState": "fresh",
                },
                # Noncanonical whitespace-padded tenantId / resourceId MUST be rejected fail-closed
                {
                    "scheduleId": "sched_padded_tid",
                    "tenantId": " orrery ",
                    "resourceId": "site:quoteotter.com",
                    "connector": "gsc",
                    "sourceResourceId": "sc-domain:quoteotter.com",
                    "credentialRef": "gsc:padded-tid-canary",
                    "freshnessState": "fresh",
                },
                {
                    "scheduleId": "sched_padded_rid",
                    "tenantId": "orrery",
                    "resourceId": " site:quoteotter.com ",
                    "connector": "bing_webmaster",
                    "sourceResourceId": "https://quoteotter.com/",
                    "credentialRef": "bing:padded-rid-canary",
                    "freshnessState": "fresh",
                },
            ]

            matrix = self.pod_client.read_collector_matrix({"callfinix.com", "mediwells.com", "quoteotter.com"})
            serialized = json.dumps(matrix)
            self.assertNotIn("RAW_APIKEY_CANARY_MUST_NOT_PASS", serialized)
            self.assertNotIn("NESTED_SECRET_CANARY", serialized)
            self.assertNotIn("gsc:foreign", serialized)
            self.assertNotIn("gsc:padded-tid-canary", serialized)
            self.assertNotIn("bing:padded-rid-canary", serialized)

            by_domain = {row["domain"]: row for row in matrix["sites"]}
            self.assertIsNotNone(by_domain["callfinix.com"]["gsc"])
            self.assertNotIn("lastErrorMessage", by_domain["callfinix.com"]["gsc"])
            self.assertEqual(by_domain["callfinix.com"]["gsc"]["lastErrorClass"], "provider_rate_limited")
            self.assertIsNone(by_domain["callfinix.com"]["bing"])
            self.assertIsNone(by_domain["mediwells.com"]["gsc"])
            self.assertIsNone(by_domain["mediwells.com"]["bing"])
            self.assertIsNone(by_domain["quoteotter.com"]["gsc"])
            self.assertIsNone(by_domain["quoteotter.com"]["bing"])
        finally:
            self.pod_state.bypass_collector_status_filtering = False

        # Scoped fallback: wildcard 403, resource A returns 200 containing BOTH A and B rows, resource B returns 403.
        # A's response MUST NEVER authorize or expose B!
        scoped_state = _FakeMeasurementPodState(allowed_resources={"site:callfinix.com"})
        scoped_state.bypass_collector_status_filtering = True
        scoped_state.collector_schedules = [
            {
                "scheduleId": "sched_a",
                "tenantId": "orrery",
                "resourceId": "site:callfinix.com",
                "connector": "gsc",
                "sourceResourceId": "sc-domain:callfinix.com",
                "credentialRef": "gsc:huw-quoteotter",
                "credentialConfigured": True,
                "credentialScopeAuthorized": True,
                "freshnessState": "fresh",
            },
            {
                "scheduleId": "sched_b_leaked_in_a",
                "tenantId": "orrery",
                "resourceId": "site:mediwells.com",
                "connector": "gsc",
                "sourceResourceId": "sc-domain:mediwells.com",
                "credentialRef": "gsc:huw-mediwells",
                "credentialConfigured": True,
                "credentialScopeAuthorized": True,
                "freshnessState": "fresh",
            },
        ]
        server, url = _start_fake_pod(scoped_state)
        try:
            client = MeasurementPodClient(MeasurementPodConfig(
                base_url=url,
                bearer_token="scoped-orrery-token",
                raw_evidence_token="scoped-raw-evidence-token",
                resource_map=self.resource_map,
                tenant_id="orrery",
                allow_loopback_http=True,
            ))
            matrix = client.read_collector_matrix({"callfinix.com", "mediwells.com"})
            by_domain = {row["domain"]: row for row in matrix["sites"]}
            self.assertIsNotNone(by_domain["callfinix.com"]["gsc"])
            self.assertIsNone(by_domain["mediwells.com"]["gsc"])
            self.assertEqual(matrix["summary"]["total_schedules"], 1)
            self.assertNotIn("gsc:huw-mediwells", json.dumps(matrix))
        finally:
            server.shutdown()
            server.server_close()

        # Identical resourceId across two tenants: tenant-a must never accept tenant-b or tenant-less rows
        mt_state = _FakeMeasurementPodState(allowed_tenants={"tenant-a", "tenant-b"})
        mt_state.bypass_collector_status_filtering = True
        mt_state.collector_schedules = [
            {
                "scheduleId": "sched_tb",
                "tenantId": "tenant-b",
                "resourceId": "site:shared.example",
                "connector": "gsc",
                "sourceResourceId": "sc-domain:shared.example",
                "credentialRef": "gsc:tenant-b-only",
                "freshnessState": "fresh",
            },
            {
                "scheduleId": "sched_notenant",
                "resourceId": "site:shared.example",
                "connector": "bing_webmaster",
                "sourceResourceId": "https://shared.example/",
                "credentialRef": "bing:no-tenant",
                "freshnessState": "fresh",
            },
        ]
        mt_server, mt_url = _start_fake_pod(mt_state)
        try:
            mt_client = MeasurementPodClient(MeasurementPodConfig(
                base_url=mt_url,
                bearer_token="scoped-orrery-token",
                raw_evidence_token="scoped-raw-evidence-token",
                resource_map={
                    "a.example": ResourceMapping(tenant_id="tenant-a", resource_id="site:shared.example"),
                    "b.example": ResourceMapping(tenant_id="tenant-b", resource_id="site:shared.example"),
                },
                tenant_id="tenant-a",
                allow_loopback_http=True,
            ))
            matrix = mt_client.read_collector_matrix({"a.example", "b.example"})
            by_domain = {row["domain"]: row for row in matrix["sites"]}
            self.assertIsNone(by_domain["a.example"]["gsc"])
            self.assertIsNone(by_domain["a.example"]["bing"])
            self.assertIsNotNone(by_domain["b.example"]["gsc"])
            self.assertEqual(by_domain["b.example"]["gsc"]["credentialRef"], "gsc:tenant-b-only")
            self.assertIsNone(by_domain["b.example"]["bing"])
        finally:
            mt_server.shutdown()
            mt_server.server_close()


if __name__ == "__main__":
    unittest.main()
