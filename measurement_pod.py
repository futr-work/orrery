"""Server-side client and translation layer for the shared Measurement Pod HTTP contract.

Browser code never receives the pod token or raw private evidence locator.
All tenant/resource mappings, API version pinning, timeouts, and response-size
bounds are enforced fail-closed on the server side.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import hashlib
import http.client
import json
import os
import re
import socket
from typing import Any
import urllib.error
import urllib.parse
import urllib.request


PINNED_MEASUREMENT_API_VERSION = "2026-07-28"
ORRERY_DEFINITION_VERSION = "1.0.0"
ORRERY_INTERPRETATION_VERSION = "orrery-v1"
ORRERY_ADAPTER_NAME = "orrery-measurement-adapter"
ORRERY_ADAPTER_VERSION = "1.0.0"

DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
DEFAULT_BATCH_SIZE = 100
DEFAULT_PAGE_LIMIT = 500
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SHA256_PREFIX_RE = re.compile(r"^sha256:([0-9a-f]{64})$")


class MeasurementUnavailableError(RuntimeError):
    """Raised when the shared measurement pod is unreachable, misconfigured, or frozen."""


class MeasurementPodVersionMismatchError(MeasurementUnavailableError):
    """Raised when the measurement pod reports an incompatible API/schema version."""


class MeasurementPodAuthError(MeasurementUnavailableError):
    """Raised when the measurement pod rejects credentials or tenant/resource grants."""


class MeasurementWritesFrozenError(MeasurementUnavailableError):
    """Raised when measurement writes are explicitly frozen for cutover/checkpoint."""


_COMMON_DIMS_SCHEMA: dict[str, dict[str, Any]] = {
    "scope": {"type": "string", "required": True},
    "method": {"type": "string", "required": True},
    "run_id": {"type": "string", "required": True},
    "legacy_context": {"type": "string", "required": False},
    "evidence_ref": {"type": "string", "required": True},
}

# Explicit versioned shared-core definitions for every Orrery measurement metric.
ORRERY_METRIC_DEFINITIONS: dict[str, dict[str, Any]] = {
    "gsc_clicks": {
        "metricId": "gsc_clicks",
        "version": ORRERY_DEFINITION_VERSION,
        "family": "seo",
        "unit": "count",
        "valueType": "integer",
        "grain": "window",
        "windowTz": "UTC",
        "dimensionsSchema": _COMMON_DIMS_SCHEMA,
        "numeratorRule": "gsc_clicks_count",
        "denominatorRule": None,
        "exclusionsRule": None,
        "aggregationRule": "sum",
        "comparabilityKey": "orrery:gsc_clicks:v1:count:UTC:window",
    },
    "gsc_impressions": {
        "metricId": "gsc_impressions",
        "version": ORRERY_DEFINITION_VERSION,
        "family": "seo",
        "unit": "count",
        "valueType": "integer",
        "grain": "window",
        "windowTz": "UTC",
        "dimensionsSchema": _COMMON_DIMS_SCHEMA,
        "numeratorRule": "gsc_impressions_count",
        "denominatorRule": None,
        "exclusionsRule": None,
        "aggregationRule": "sum",
        "comparabilityKey": "orrery:gsc_impressions:v1:count:UTC:window",
    },
    "gsc_ctr": {
        "metricId": "gsc_ctr",
        "version": ORRERY_DEFINITION_VERSION,
        "family": "seo",
        "unit": "fraction",
        "valueType": "decimal_string",
        "grain": "window",
        "windowTz": "UTC",
        "dimensionsSchema": _COMMON_DIMS_SCHEMA,
        "numeratorRule": "gsc_clicks",
        "denominatorRule": "gsc_impressions",
        "exclusionsRule": "denominator_zero_yields_unknown_rate",
        "aggregationRule": "ratio",
        "comparabilityKey": "orrery:gsc_ctr:v1:fraction:UTC:window",
    },
    "gsc_position": {
        "metricId": "gsc_position",
        "version": ORRERY_DEFINITION_VERSION,
        "family": "seo",
        "unit": "position",
        "valueType": "decimal_string",
        "grain": "window",
        "windowTz": "UTC",
        "dimensionsSchema": _COMMON_DIMS_SCHEMA,
        "numeratorRule": "impression_weighted_position_sum",
        "denominatorRule": "gsc_impressions",
        "exclusionsRule": "denominator_zero_yields_unknown_position",
        "aggregationRule": "weighted_mean",
        "comparabilityKey": "orrery:gsc_position:v1:position:UTC:window",
    },
    "gsc_indexed": {
        "metricId": "gsc_indexed",
        "version": ORRERY_DEFINITION_VERSION,
        "family": "seo",
        "unit": "fraction",
        "valueType": "decimal_string",
        "grain": "window",
        "windowTz": "UTC",
        "dimensionsSchema": _COMMON_DIMS_SCHEMA,
        "numeratorRule": "url_indexed_indicator_0_or_1",
        "denominatorRule": "inspected_url_count_equals_1",
        "exclusionsRule": "requires_denominator_1",
        "aggregationRule": "ratio",
        "comparabilityKey": "orrery:gsc_indexed:v1:fraction:UTC:window",
    },
    "aeo_retrieval": {
        "metricId": "aeo_retrieval",
        "version": ORRERY_DEFINITION_VERSION,
        "family": "seo",
        "unit": "fraction",
        "valueType": "decimal_string",
        "grain": "window",
        "windowTz": "UTC",
        "dimensionsSchema": _COMMON_DIMS_SCHEMA,
        "numeratorRule": "retrieved_answer_count",
        "denominatorRule": "tested_question_count",
        "exclusionsRule": "denominator_zero_yields_unknown_rate",
        "aggregationRule": "ratio",
        "comparabilityKey": "orrery:aeo_retrieval:v1:fraction:UTC:window",
    },
    "aeo_mention": {
        "metricId": "aeo_mention",
        "version": ORRERY_DEFINITION_VERSION,
        "family": "seo",
        "unit": "fraction",
        "valueType": "decimal_string",
        "grain": "window",
        "windowTz": "UTC",
        "dimensionsSchema": _COMMON_DIMS_SCHEMA,
        "numeratorRule": "brand_mentioned_answer_count",
        "denominatorRule": "tested_question_count",
        "exclusionsRule": "denominator_zero_yields_unknown_rate",
        "aggregationRule": "ratio",
        "comparabilityKey": "orrery:aeo_mention:v1:fraction:UTC:window",
    },
    "aeo_citation": {
        "metricId": "aeo_citation",
        "version": ORRERY_DEFINITION_VERSION,
        "family": "seo",
        "unit": "fraction",
        "valueType": "decimal_string",
        "grain": "window",
        "windowTz": "UTC",
        "dimensionsSchema": _COMMON_DIMS_SCHEMA,
        "numeratorRule": "domain_cited_answer_count",
        "denominatorRule": "tested_question_count",
        "exclusionsRule": "denominator_zero_yields_unknown_rate",
        "aggregationRule": "ratio",
        "comparabilityKey": "orrery:aeo_citation:v1:fraction:UTC:window",
    },
    "signup_click_rate": {
        "metricId": "signup_click_rate",
        "version": ORRERY_DEFINITION_VERSION,
        "family": "analytics",
        "unit": "fraction",
        "valueType": "decimal_string",
        "grain": "window",
        "windowTz": "UTC",
        "dimensionsSchema": _COMMON_DIMS_SCHEMA,
        "numeratorRule": "verified_signup_clicks",
        "denominatorRule": "eligible_views",
        "exclusionsRule": "denominator_zero_yields_unknown_rate",
        "aggregationRule": "ratio",
        "comparabilityKey": "orrery:signup_click_rate:v1:fraction:UTC:window",
    },
}


def validate_pod_base_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("ORRERY_MEASUREMENT_POD_URL must be an http or https origin")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("ORRERY_MEASUREMENT_POD_URL must not contain credentials, query, or fragment")
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError("ORRERY_MEASUREMENT_POD_URL has an invalid port") from exc
    path = parsed.path.rstrip("/")
    return f"{parsed.scheme}://{parsed.netloc}{path}"


@dataclass(frozen=True)
class ResourceMapping:
    tenant_id: str
    resource_id: str
    resource_type: str = "site"
    source_resource_id: str = ""
    display_name: str | None = None

    def __post_init__(self) -> None:
        if not self.tenant_id.strip():
            raise ValueError("tenant_id is required")
        if not self.resource_id.strip():
            raise ValueError("resource_id is required")


@dataclass(frozen=True)
class MeasurementPodConfig:
    base_url: str
    bearer_token: str
    tenant_id: str = "orrery"
    expected_api_version: str = PINNED_MEASUREMENT_API_VERSION
    timeout_s: float = DEFAULT_TIMEOUT_SECONDS
    max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES
    batch_size: int = DEFAULT_BATCH_SIZE
    resource_map: dict[str, ResourceMapping] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "base_url", validate_pod_base_url(self.base_url))
        if not self.bearer_token or not self.bearer_token.strip():
            raise ValueError("ORRERY_MEASUREMENT_POD_TOKEN is required when pod authority is enabled")
        if not self.tenant_id or not self.tenant_id.strip():
            raise ValueError("ORRERY_MEASUREMENT_TENANT_ID must be non-empty")
        if self.timeout_s <= 0 or self.timeout_s > 60:
            raise ValueError("timeout_s must be in (0, 60]")
        if self.max_response_bytes < 1024 or self.max_response_bytes > 64 * 1024 * 1024:
            raise ValueError("max_response_bytes out of bounds")
        if not 1 <= self.batch_size <= 500:
            raise ValueError("batch_size must be in [1, 500]")

    def resolve_resource(self, domain: str) -> ResourceMapping:
        norm = domain.strip().lower().rstrip(".")
        mapped = self.resource_map.get(norm)
        if mapped is not None:
            return mapped
        return ResourceMapping(
            tenant_id=self.tenant_id,
            resource_id=norm,
            resource_type="site",
            source_resource_id=f"orrery:site:{norm}",
            display_name=norm,
        )

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "MeasurementPodConfig":
        source = os.environ if env is None else env
        base_url = source.get("ORRERY_MEASUREMENT_POD_URL", "").strip()
        token = source.get("ORRERY_MEASUREMENT_POD_TOKEN", "").strip()
        tenant_id = source.get("ORRERY_MEASUREMENT_TENANT_ID", "orrery").strip()
        expected_version = source.get("ORRERY_MEASUREMENT_POD_VERSION", PINNED_MEASUREMENT_API_VERSION).strip()
        timeout_raw = source.get("ORRERY_MEASUREMENT_POD_TIMEOUT_S", str(DEFAULT_TIMEOUT_SECONDS)).strip()
        max_bytes_raw = source.get("ORRERY_MEASUREMENT_POD_MAX_BYTES", str(DEFAULT_MAX_RESPONSE_BYTES)).strip()
        raw_map = source.get("ORRERY_MEASUREMENT_RESOURCE_MAP", "").strip()

        try:
            timeout_s = float(timeout_raw)
        except ValueError as exc:
            raise ValueError("ORRERY_MEASUREMENT_POD_TIMEOUT_S must be numeric") from exc
        try:
            max_response_bytes = int(max_bytes_raw)
        except ValueError as exc:
            raise ValueError("ORRERY_MEASUREMENT_POD_MAX_BYTES must be an integer") from exc

        resource_map: dict[str, ResourceMapping] = {}
        if raw_map:
            try:
                parsed = json.loads(raw_map)
            except json.JSONDecodeError as exc:
                raise ValueError("ORRERY_MEASUREMENT_RESOURCE_MAP must be valid JSON") from exc
            if not isinstance(parsed, dict):
                raise ValueError("ORRERY_MEASUREMENT_RESOURCE_MAP must be a JSON object")
            for dom, entry in parsed.items():
                if not isinstance(dom, str) or not isinstance(entry, dict):
                    raise ValueError("ORRERY_MEASUREMENT_RESOURCE_MAP entries must be objects")
                key = dom.strip().lower().rstrip(".")
                resource_map[key] = ResourceMapping(
                    tenant_id=str(entry.get("tenantId") or tenant_id).strip(),
                    resource_id=str(entry.get("resourceId") or key).strip(),
                    resource_type=str(entry.get("resourceType") or "site").strip(),
                    source_resource_id=str(entry.get("sourceResourceId") or f"orrery:site:{key}").strip(),
                    display_name=str(entry.get("displayName") or key).strip(),
                )

        return cls(
            base_url=base_url,
            bearer_token=token,
            tenant_id=tenant_id,
            expected_api_version=expected_version,
            timeout_s=timeout_s,
            max_response_bytes=max_response_bytes,
            resource_map=resource_map,
        )


def _format_decimal_ratio(numerator: int | float, denominator: int) -> str:
    if denominator == 0:
        return "0"
    try:
        ratio = Decimal(str(numerator)) / Decimal(str(denominator))
    except (InvalidOperation, ZeroDivisionError):
        return "0"
    # Produce a canonical non-scientific decimal string accepted by /^-?\d+(?:\.\d+)?$/
    text = format(ratio.quantize(Decimal("0.000000000001")), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _infer_source_name(metric: str, run_id: str, method: str) -> str:
    lower_run = run_id.lower()
    lower_method = method.lower()
    if metric.startswith("gsc_") or lower_run.startswith("gsc") or "gsc" in lower_method:
        return "orrery_gsc"
    if metric.startswith("aeo_") or lower_run.startswith("governor") or "governor" in lower_method:
        return "orrery_answer_panel"
    if metric == "signup_click_rate":
        return "orrery_analytics"
    return "orrery_manual"


def _evidence_handle(evidence_ref: str, *, byte_size: int = 0, extension: str | None = None) -> dict[str, Any]:
    """Build an immutable opaque evidence metadata handle without leaking raw private paths."""
    match = _SHA256_PREFIX_RE.fullmatch(evidence_ref.strip())
    if match:
        digest = match.group(1)
        uri_pointer = f"evidence://orrery/sha256/{digest}"
        media_type = "application/zip" if extension == "zip" else (
            "application/json" if extension == "json" else "application/octet-stream"
        )
    else:
        digest = hashlib.sha256(evidence_ref.encode("utf-8")).hexdigest()
        uri_pointer = f"evidence://orrery/ref/{digest}"
        media_type = "text/plain"
    return {
        "evidenceId": f"ev_{digest[:32]}",
        "uriPointer": uri_pointer,
        "sha256": digest,
        "byteSize": max(0, int(byte_size)),
        "mediaType": media_type,
        "privacyClass": "internal",
        "retentionClass": "standard_365d",
        "adapterName": ORRERY_ADAPTER_NAME,
        "adapterVersion": ORRERY_ADAPTER_VERSION,
    }


def receipt_identity_key(receipt: tuple[Any, ...]) -> str:
    """Deterministic idempotency key from Orrery's exact 7-field receipt identity."""
    domain, metric, scope, method, start_date, end_date, run_id = receipt[:7]
    canonical = json.dumps(
        [domain, metric, scope, method, start_date, end_date, run_id],
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return "orrery:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def receipt_to_observation(
    receipt: tuple[Any, ...],
    *,
    legacy_context: str = "unknown",
    source_as_of: str | None = None,
) -> dict[str, Any]:
    """Translate a validated 10-tuple Orrery receipt into a shared-core ObservationInput."""
    domain, metric, scope, method, start_date, end_date, run_id, numerator, denominator, evidence = receipt
    defn = ORRERY_METRIC_DEFINITIONS.get(metric)
    if defn is None:
        raise ValueError(f"unsupported measurement metric: {metric}")

    as_of = source_as_of or f"{end_date}T00:00:00Z"
    dimensions = {
        "scope": scope,
        "method": method,
        "run_id": run_id,
        "legacy_context": legacy_context,
        "evidence_ref": evidence,
    }
    obs: dict[str, Any] = {
        "metricId": metric,
        "definitionVersion": defn["version"],
        "windowStart": start_date,
        "windowEnd": end_date,
        "windowTz": defn["windowTz"],
        "grain": defn["grain"],
        "dimensions": dimensions,
        "interpretationVersion": ORRERY_INTERPRETATION_VERSION,
        "sourceRevision": 1,
        "sourceAsOf": as_of,
        "idempotencyKey": receipt_identity_key(receipt),
    }
    if defn["valueType"] == "integer":
        obs["valueNum"] = int(numerator)
        obs["numerator"] = int(numerator)
        obs["denominator"] = None
    else:
        den_int = int(denominator)
        obs["valueText"] = _format_decimal_ratio(numerator, den_int)
        obs["numerator"] = numerator
        obs["denominator"] = den_int
        if den_int == 0:
            obs["exclusions"] = {"eligible_denominator_zero": True}
    return obs


def observation_to_receipt_row(
    point: dict[str, Any],
    *,
    domain: str,
    run_id_lookup: dict[str, str] | None = None,
    comparable: bool = True,
    incompatibility_reason: str | None = None,
    coverage_by_source: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Translate a shared-core querySeries point back to an Orrery observation row + provenance metadata."""
    dims = point.get("dimensions") or {}
    metric = str(point["metricId"])
    scope = str(dims.get("scope") or "")
    method = str(dims.get("method") or "")
    evidence_ref = str(dims.get("evidence_ref") or f"evidence:{point.get('evidenceId', '')}")
    legacy_context = dims.get("legacy_context", "unknown")

    numerator = point.get("numerator")
    denominator = point.get("denominator")
    if numerator is None and point.get("valueNum") is not None:
        numerator = point["valueNum"]

    exclusions = point.get("exclusions") or {}
    if denominator is not None:
        value = None if (denominator == 0 or exclusions.get("eligible_denominator_zero")) else numerator / denominator
    else:
        value = numerator

    pod_run_id = str(point.get("runId") or "")
    display_run_id = str(dims.get("run_id") or (run_id_lookup or {}).get(pod_run_id, pod_run_id))

    source_name = str(point.get("source") or "")
    cov = (coverage_by_source or {}).get(source_name) or {}

    return {
        "domain": domain,
        "metric": metric,
        "scope": scope,
        "method": method,
        "start_date": str(point["windowStart"]),
        "end_date": str(point["windowEnd"]),
        "run_id": display_run_id,
        "numerator": numerator,
        "denominator": denominator,
        "evidence": evidence_ref,
        "value": value,
        "unit": (ORRERY_METRIC_DEFINITIONS.get(metric) or {}).get("unit", "unknown"),
        "window": {"start_date": str(point["windowStart"]), "end_date": str(point["windowEnd"])},
        # Enriched shared-core provenance & comparability fields (#11)
        "definition_version": point.get("definitionVersion"),
        "dimensions": dims,
        "grain": point.get("grain"),
        "window_tz": point.get("windowTz"),
        "legacy_context": legacy_context,
        "exclusions": exclusions or None,
        "source": source_name,
        "pod_run_id": pod_run_id,
        "evidence_id": point.get("evidenceId"),
        "interpretation_version": point.get("interpretationVersion"),
        "source_revision": point.get("sourceRevision"),
        "source_as_of": point.get("sourceAsOf"),
        "comparable": comparable,
        "incompatibility_reason": incompatibility_reason,
        "coverage_status": cov.get("status"),
        "reconciliation_status": cov.get("reconciliationStatus"),
        "freshness_at": cov.get("freshnessAt"),
    }


def _pod_run_id(domain: str, run_id: str) -> str:
    candidate = f"orrery:{domain}:{run_id}"
    if len(candidate) <= 128:
        return candidate
    digest = hashlib.sha256(candidate.encode("utf-8")).hexdigest()[:32]
    return f"orrery:{digest}"


class MeasurementPodClient:
    """Bounded, version-pinned, fail-closed HTTP client for the shared Measurement Pod."""

    def __init__(self, config: MeasurementPodConfig) -> None:
        self.config = config
        self._verified_version: str | None = None
        self._defined_tenants: set[str] = set()
        self._registered_resources: set[tuple[str, str]] = set()

    @property
    def api_version(self) -> str:
        return self._verified_version or self.config.expected_api_version

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
        authenticated: bool = True,
    ) -> tuple[int, Any]:
        url = self.config.base_url + path
        if query:
            filtered = {k: str(v) for k, v in query.items() if v is not None}
            if filtered:
                url += "?" + urllib.parse.urlencode(filtered)

        headers = {"Accept": "application/json"}
        data: bytes | None = None
        if authenticated:
            headers["Authorization"] = f"Bearer {self.config.bearer_token}"
        if payload is not None:
            data = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.config.timeout_s) as resp:
                raw = self._read_bounded(resp)
                return resp.status, self._parse_json(raw)
        except urllib.error.HTTPError as exc:
            try:
                raw = self._read_bounded(exc)
            finally:
                exc.close()
            body = self._parse_json_or_text(raw)
            if exc.code in (401, 403):
                raise MeasurementPodAuthError(
                    f"Measurement pod rejected scoped authorization (HTTP {exc.code})"
                ) from None
            if exc.code == 409:
                msg = body.get("error") if isinstance(body, dict) else "conflicting replay"
                raise ValueError(f"conflicting replay: {msg}") from None
            if exc.code == 400:
                msg = body.get("error") if isinstance(body, dict) else "invalid measurement payload"
                raise ValueError(str(msg)) from None
            if exc.code == 404:
                return 404, body
            raise MeasurementUnavailableError(
                f"Measurement pod returned HTTP {exc.code}"
            ) from None
        except (urllib.error.URLError, TimeoutError, socket.timeout, http.client.HTTPException, OSError):
            raise MeasurementUnavailableError(
                "Measurement pod is unavailable or timed out"
            ) from None

    def _read_bounded(self, response: Any) -> bytes:
        chunks: list[bytes] = []
        total = 0
        limit = self.config.max_response_bytes
        while True:
            chunk = response.read(min(65536, limit - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise MeasurementUnavailableError(
                    f"Measurement pod response exceeded {limit} byte limit"
                )
            chunks.append(chunk)
        return b"".join(chunks)

    @staticmethod
    def _parse_json(raw: bytes) -> Any:
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise MeasurementUnavailableError("Measurement pod returned malformed JSON") from None

    @staticmethod
    def _parse_json_or_text(raw: bytes) -> Any:
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return raw.decode("utf-8", errors="replace")[:500]

    def verify_version(self, *, force: bool = False) -> dict[str, Any]:
        if self._verified_version is not None and not force:
            return {"mcpVersion": self._verified_version, "pinned": self.config.expected_api_version}
        status, body = self._request_json("GET", "/health", authenticated=False)
        if status != 200 or not isinstance(body, dict):
            raise MeasurementUnavailableError("Measurement pod health check failed")
        reported = body.get("mcpVersion")
        role = body.get("role")
        if reported != self.config.expected_api_version or role != "measurement":
            raise MeasurementPodVersionMismatchError(
                f"Incompatible measurement pod version or role: expected {self.config.expected_api_version}/measurement, "
                f"got {reported!r}/{role!r}"
            )
        self._verified_version = str(reported)
        return body

    def ensure_definitions(self, tenant_id: str | None = None) -> None:
        self.verify_version()
        tid = (tenant_id or self.config.tenant_id).strip()
        if tid in self._defined_tenants:
            return
        for defn in ORRERY_METRIC_DEFINITIONS.values():
            status, _ = self._request_json("POST", "/api/measurement/definitions", payload={"tenantId": tid, **defn})
            if status not in (200, 201):
                raise MeasurementUnavailableError(f"Failed to register definition {defn['metricId']} (HTTP {status})")
        self._defined_tenants.add(tid)

    def ensure_resource(self, domain: str, *, active_from: str = "2020-01-01T00:00:00Z") -> ResourceMapping:
        self.verify_version()
        mapping = self.config.resolve_resource(domain)
        key = (mapping.tenant_id, mapping.resource_id)
        if key in self._registered_resources:
            return mapping
        status, _ = self._request_json(
            "POST",
            "/api/measurement/resources",
            payload={
                "tenantId": mapping.tenant_id,
                "resourceId": mapping.resource_id,
                "resourceType": mapping.resource_type,
                "sourceResourceId": mapping.source_resource_id,
                "displayName": mapping.display_name or mapping.resource_id,
                "activeFrom": active_from,
            },
        )
        if status not in (200, 201):
            raise MeasurementUnavailableError(f"Failed to register resource {mapping.resource_id} (HTTP {status})")
        self._registered_resources.add(key)
        return mapping

    def record_receipts(
        self,
        receipts: list[tuple[Any, ...]],
        *,
        source_meta: dict[str, tuple[int, str]] | None = None,
        legacy_context: str = "unknown",
    ) -> dict[str, int]:
        """Translate and ingest validated Orrery receipts idempotently into the measurement pod."""
        if not receipts:
            raise ValueError("a batch must contain at least 1 receipt")

        # Fail fast on in-batch conflicting duplicates before touching the network.
        seen: dict[tuple[Any, ...], tuple[Any, ...]] = {}
        for rec in receipts:
            identity = rec[:7]
            tail = rec[7:]
            if identity in seen and seen[identity] != tail:
                raise ValueError("conflicting replay: the run already recorded different evidence or values")
            seen[identity] = tail

        self.verify_version()

        # Group by (domain, run_id, evidence) so every ingest batch has one coherent run & evidence handle.
        groups: dict[tuple[str, str, str], list[tuple[Any, ...]]] = {}
        for rec in receipts:
            key = (rec[0], rec[6], rec[9])
            groups.setdefault(key, []).append(rec)

        total_inserted = 0
        total_duplicates = 0

        for (domain, run_id, evidence_ref), items in groups.items():
            mapping = self.ensure_resource(domain)
            self.ensure_definitions(mapping.tenant_id)

            min_start = min(r[4] for r in items)
            max_end = max(r[5] for r in items)
            source_name = _infer_source_name(items[0][1], run_id, items[0][3])
            pod_rid = _pod_run_id(domain, run_id)
            run_idem = "orrery-run:" + hashlib.sha256(
                f"{mapping.tenant_id}|{mapping.resource_id}|{run_id}".encode("utf-8")
            ).hexdigest()

            run_status, _ = self._request_json(
                "POST",
                "/api/measurement/runs",
                payload={
                    "runId": pod_rid,
                    "tenantId": mapping.tenant_id,
                    "resourceId": mapping.resource_id,
                    "source": source_name,
                    "sourceResourceId": mapping.source_resource_id,
                    "idempotencyKey": run_idem,
                    "windowStart": min_start,
                    "windowEnd": max_end,
                    "status": "running",
                },
            )
            if run_status not in (200, 201):
                raise MeasurementUnavailableError(f"Failed to create run {pod_rid} (HTTP {run_status})")

            digest_match = _SHA256_PREFIX_RE.fullmatch(evidence_ref.strip())
            byte_size, ext = (0, None)
            if digest_match and source_meta and digest_match.group(1) in source_meta:
                byte_size, ext = source_meta[digest_match.group(1)]

            ev_base = _evidence_handle(evidence_ref, byte_size=byte_size, extension=ext)
            ev_payload = {
                **ev_base,
                "collectedAt": f"{max_end}T00:00:00Z",
                "sourceAsOf": f"{max_end}T00:00:00Z",
            }

            observations = [
                receipt_to_observation(r, legacy_context=legacy_context)
                for r in items
            ]

            batch_size = self.config.batch_size
            num_chunks = (len(observations) + batch_size - 1) // batch_size
            for chunk_idx in range(num_chunks):
                chunk = observations[chunk_idx * batch_size : (chunk_idx + 1) * batch_size]
                is_last = chunk_idx == num_chunks - 1
                all_zero = all(
                    (o.get("valueNum") == 0 if "valueNum" in o else o.get("numerator") == 0)
                    for o in chunk
                )
                cov_status = ("zero" if all_zero else "successful") if is_last else "partial"
                status, body = self._request_json(
                    "POST",
                    "/api/measurement/ingest",
                    payload={
                        "tenantId": mapping.tenant_id,
                        "resourceId": mapping.resource_id,
                        "source": source_name,
                        "runId": pod_rid,
                        "windowStart": min_start,
                        "windowEnd": max_end,
                        "cursor": f"chunk-{chunk_idx + 1}-of-{num_chunks}",
                        "runStatus": "succeeded" if is_last else "partial",
                        "evidence": ev_payload,
                        "observations": chunk,
                        "coverage": {
                            "status": cov_status,
                            "reconciliationStatus": "matched",
                            "freshnessAt": f"{max_end}T00:00:00Z",
                        },
                    },
                )
                if status != 200 or not isinstance(body, dict):
                    raise MeasurementUnavailableError(f"Ingest failed with HTTP {status}")
                total_inserted += int(body.get("inserted", 0))
                total_duplicates += int(body.get("replayedNoop", 0))

        return {"inserted": total_inserted, "duplicates": total_duplicates}

    def query_coverage(self, tenant_id: str | None = None, resource_id: str | None = None) -> list[dict[str, Any]]:
        self.verify_version()
        tid = (tenant_id or self.config.tenant_id).strip()
        items: list[dict[str, Any]] = []
        offset = 0
        while True:
            status, body = self._request_json(
                "GET",
                "/api/measurement/coverage",
                query={"tenantId": tid, "resourceId": resource_id, "limit": DEFAULT_PAGE_LIMIT, "offset": offset},
            )
            if status != 200 or not isinstance(body, dict):
                raise MeasurementUnavailableError(f"Coverage query failed (HTTP {status})")
            batch = body.get("items") or []
            items.extend(batch)
            if len(batch) < DEFAULT_PAGE_LIMIT:
                break
            offset += DEFAULT_PAGE_LIMIT
        return items

    def query_events_resources(self, tenant_id: str | None = None) -> set[str]:
        self.verify_version()
        tid = (tenant_id or self.config.tenant_id).strip()
        resources: set[str] = set()
        cursor = 0
        while True:
            status, body = self._request_json(
                "GET",
                "/api/measurement/events",
                query={"tenantId": tid, "sinceCursor": cursor, "limit": DEFAULT_PAGE_LIMIT},
            )
            if status != 200 or not isinstance(body, dict):
                raise MeasurementUnavailableError(f"Events query failed (HTTP {status})")
            events = body.get("events") or []
            for ev in events:
                if ev.get("eventType") == "observation.recorded" and ev.get("resourceId"):
                    resources.add(str(ev["resourceId"]))
            next_cursor = int(body.get("nextCursor", cursor))
            if len(events) < DEFAULT_PAGE_LIMIT or next_cursor <= cursor:
                break
            cursor = next_cursor
        return resources

    def query_series(
        self,
        domain: str,
        metric_id: str,
        *,
        definition_version: str | None = None,
    ) -> dict[str, Any]:
        self.verify_version()
        mapping = self.config.resolve_resource(domain)
        all_points: list[dict[str, Any]] = []
        offset = 0
        comparable = True
        comparability_keys: list[str] = []
        incompatibility_reason: str | None = None
        while True:
            status, body = self._request_json(
                "GET",
                "/api/measurement/series",
                query={
                    "tenantId": mapping.tenant_id,
                    "resourceId": mapping.resource_id,
                    "metricId": metric_id,
                    "definitionVersion": definition_version,
                    "limit": DEFAULT_PAGE_LIMIT,
                    "offset": offset,
                },
            )
            if status != 200 or not isinstance(body, dict):
                raise MeasurementUnavailableError(f"Series query failed for {domain}/{metric_id} (HTTP {status})")
            comparable = bool(body.get("comparable", True))
            comparability_keys = list(body.get("comparabilityKeys") or [])
            incompatibility_reason = body.get("incompatibilityReason")
            pts = body.get("points") or []
            all_points.extend(pts)
            total = int(body.get("total", len(all_points)))
            if len(all_points) >= total or len(pts) < DEFAULT_PAGE_LIMIT:
                break
            offset += DEFAULT_PAGE_LIMIT
        return {
            "comparable": comparable,
            "comparabilityKeys": comparability_keys,
            "incompatibilityReason": incompatibility_reason,
            "points": all_points,
        }

    def query_evidence_metadata(self, evidence_id: str, tenant_id: str | None = None) -> dict[str, Any] | None:
        self.verify_version()
        tid = (tenant_id or self.config.tenant_id).strip()
        status, body = self._request_json(
            "GET",
            f"/api/measurement/evidence/{urllib.parse.quote(evidence_id, safe='')}",
            query={"tenantId": tid},
        )
        if status == 404:
            return None
        if status != 200 or not isinstance(body, dict):
            raise MeasurementUnavailableError(f"Evidence metadata query failed (HTTP {status})")
        return body

    def read_observations(
        self,
        declared_domains: set[str],
    ) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]], set[str]]:
        """Fetch all observations + coverage from the pod for the configured tenant."""
        self.verify_version()
        coverage_items = self.query_coverage(self.config.tenant_id)
        coverage_by_domain: dict[str, list[dict[str, Any]]] = {}
        measured_resources: set[str] = set()
        for item in coverage_items:
            rid = str(item.get("resourceId") or "")
            if rid:
                measured_resources.add(rid)
                coverage_by_domain.setdefault(rid, []).append(item)

        # Also check event cursor in case any observations were ingested without a coverage object
        measured_resources.update(self.query_events_resources(self.config.tenant_id))

        # Reverse-map configured resourceId -> Orrery domain
        reverse_map = {m.resource_id: dom for dom, m in self.config.resource_map.items()}
        domains_to_query = {reverse_map.get(rid, rid) for rid in measured_resources}
        all_rows: list[dict[str, Any]] = []

        for domain in sorted(domains_to_query):
            mapping = self.config.resolve_resource(domain)
            cov_list = coverage_by_domain.get(mapping.resource_id, [])
            cov_by_source = {str(c.get("source") or ""): c for c in cov_list}
            for metric_id in sorted(ORRERY_METRIC_DEFINITIONS):
                res = self.query_series(domain, metric_id)
                for pt in res["points"]:
                    all_rows.append(
                        observation_to_receipt_row(
                            pt,
                            domain=domain,
                            comparable=res["comparable"],
                            incompatibility_reason=res["incompatibilityReason"],
                            coverage_by_source=cov_by_source,
                        )
                    )

        # Order newest window first (matching SQLite ORDER BY end_date DESC, start_date DESC)
        all_rows.sort(
            key=lambda r: (r["end_date"], r["start_date"], r["run_id"], r["scope"], r["method"]),
            reverse=True,
        )
        all_domains = set(declared_domains) | domains_to_query
        return all_rows, coverage_by_domain, all_domains
