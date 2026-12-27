"""Server-side client and translation layer for the shared Measurement Pod HTTP contract.

Browser code never receives pod credentials or raw private evidence locators.
All tenant/resource mappings, raw-evidence authorization separation, API version
revalidation, redirect blocking, TLS enforcement, timeouts, and response-size
bounds are enforced fail-closed on the server side.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import http.client
import json
import math
import os
from pathlib import Path
import re
import socket
import time
import threading
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
import uuid


PINNED_MEASUREMENT_API_VERSION = "2026-07-28"
ORRERY_DEFINITION_VERSION = "1.0.0"
ORRERY_INTERPRETATION_VERSION = "orrery-v1"
ORRERY_ADAPTER_NAME = "orrery-measurement-adapter"
ORRERY_ADAPTER_VERSION = "1.0.0"

DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_POD_BATCH_OBSERVATIONS = 500
MAX_POD_ATOMIC_OBSERVATIONS = 1000
MAX_POD_ATOMIC_GROUPS = 1000
MAX_POD_STAGED_OBSERVATIONS = 20_000
MAX_POD_STAGED_CHUNKS = 50
DEFAULT_PAGE_LIMIT = 500
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_SHA256_PREFIX_RE = re.compile(r"^sha256:([0-9a-f]{64})$")
_OPAQUE_EVIDENCE_RE = re.compile(r"^evidence:ev_([0-9a-f]{64})$")
_COLLECTOR_VALID_CONNECTORS = frozenset({"gsc", "bing_webmaster"})
_COLLECTOR_VALID_FRESHNESS_STATES = frozenset({
    "fresh",
    "stale",
    "failing",
    "blocked",
    "never_collected",
    "disabled",
})
_COLLECTOR_ERROR_CLASS_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_COLLECTOR_STRING_FIELDS = (
    "scheduleId",
    "sourceResourceId",
    "credentialRef",
    "cursorDate",
    "pendingWindowDate",
    "lastStatus",
    "requestsUsedDate",
    "latestEligibleDate",
)
_COLLECTOR_BOOL_FIELDS = (
    "zeroSpendConfirmed",
    "enabled",
    "credentialConfigured",
    "credentialScopeAuthorized",
)
_COLLECTOR_INT_FIELDS = (
    "cadenceSec",
    "expectedLagSec",
    "dailyRequestBudget",
    "maxRowsPerWindow",
    "nextRunAt",
    "lastAttemptAt",
    "lastSuccessAt",
    "consecutiveFailures",
    "maxRetries",
    "cooldownUntil",
    "requestsUsedToday",
    "ageSec",
    "backlogDays",
)


COLLECTOR_SOURCES = frozenset({"gsc_api", "bing_webmaster"})
SEARCH_SITE_KEEP_SECONDS = 30 * 60  # The collector adds data once a day.
# Illustrative click rate by whole search position, for ranking pages to review. Not measured for these sites.
EXPECTED_CTR_CURVE = (0.28, 0.16, 0.11, 0.08, 0.06, 0.045, 0.035, 0.028, 0.023, 0.02)


def _search_totals(raw: Any) -> dict[str, Any] | None:
    """Accept only finite, consistent totals. An absent or malformed value stays unknown, never zero."""
    if not isinstance(raw, dict):
        return None
    clicks, impressions, position = raw.get("clicks"), raw.get("impressions"), raw.get("position")
    for value in (clicks, impressions):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or not float(value).is_integer():
            return None
    if clicks > impressions:
        return None
    if not impressions:
        position = None
    elif isinstance(position, bool) or not isinstance(position, (int, float)) or not math.isfinite(position) or position < 0:
        return None
    return {
        "clicks": int(clicks),
        "impressions": int(impressions),
        "ctr": clicks / impressions if impressions else None,
        "position": position,
    }


def missed_clicks(totals: dict[str, Any]) -> int | None:
    """Estimated clicks below the illustrative curve. None when the position is outside the curve."""
    if totals["position"] is None:
        return None
    rank = int(totals["position"] + 0.5)
    if not 1 <= rank <= len(EXPECTED_CTR_CURVE):
        return None
    return max(0, int(totals["impressions"] * EXPECTED_CTR_CURVE[rank - 1] + 0.5) - totals["clicks"])


_QUERY_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "how", "in",
    "is", "it", "of", "on", "or", "that", "the", "to", "what", "when", "where",
    "which", "who", "why", "with", "your", "our", "vs", "versus",
})


_STRUCTURAL_SLUG_TOKENS = frozenset({
    "blog", "blogs", "post", "posts", "page", "pages", "product", "products",
    "category", "categories", "tag", "tags", "index", "html", "htm", "php",
    "en", "us", "uk", "ca", "au",
})


_MULTI_PART_TLDS = frozenset({
    "co.uk", "org.uk", "ac.uk", "gov.uk", "com.au", "net.au", "org.au",
    "co.nz", "co.za", "com.br", "com.mx", "co.jp", "co.in",
})


def _registrable_label(hostname: str) -> str:
    parts = [p for p in (hostname or "").lower().removeprefix("www.").split(".") if p]
    if len(parts) >= 3 and ".".join(parts[-2:]) in _MULTI_PART_TLDS:
        return parts[-3]
    if len(parts) >= 2:
        return parts[-2]
    return parts[0] if parts else ""


def _stem_token(tok: str) -> str:
    if tok == "ads":
        return "ad"
    # Pass 1: plurals and -ie/-ies -> -y
    if len(tok) > 4 and tok.endswith("ies"):
        tok = tok[:-3] + "y"
    elif len(tok) > 3 and tok.endswith("ie"):
        tok = tok[:-2] + "y"
    elif len(tok) > 4 and re.search(r"(?:ss|x|z|ch|sh)es$", tok):
        tok = tok[:-2]
    elif len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        tok = tok[:-1]
    # Pass 2: -ing / -ed (require vowel in remaining stem; never strip -ed from -eed)
    if len(tok) > 5 and tok.endswith("ing") and re.search(r"[aeiouy]", tok[:-3]):
        tok = tok[:-3]
    elif len(tok) > 4 and tok.endswith("ed") and not tok.endswith("eed") and re.search(r"[aeiouy]", tok[:-2]):
        tok = tok[:-2]
    # Pass 3: undouble final consonant (except l, s, z so call/calling converge)
    if len(tok) >= 4 and tok[-1] == tok[-2] and tok[-1] in "bcdfghjkmnpqrtvwx":
        tok = tok[:-1]
    # Pass 4: drop trailing e
    if len(tok) > 3 and tok.endswith("e"):
        tok = tok[:-1]
    return tok


def _meaningful_tokens(text: str) -> set[str]:
    return {
        _stem_token(tok)
        for tok in re.findall(r"[a-z0-9]+", (text or "").lower())
        if len(tok) >= 2 and tok not in _QUERY_STOPWORDS and not tok.isdigit()
    }


def _url_path_tokens(url_path: str) -> set[str]:
    tokens: set[str] = set()
    for segment in (url_path or "").strip("/").split("/"):
        seg_raw = [t for t in re.findall(r"[a-z0-9]+", segment.lower()) if len(t) >= 2]
        if not seg_raw:
            continue
        # Drop structural segments only when EVERY token in the segment is structural or numeric
        if all(t in _STRUCTURAL_SLUG_TOKENS or t.isdigit() for t in seg_raw):
            continue
        for tok in seg_raw:
            if tok not in _QUERY_STOPWORDS and not tok.isdigit():
                tokens.add(_stem_token(tok))
    return tokens


def classify_striking_distance(query_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Partition GSC queries in positions 6-25 into expand_existing (6-13) vs split_dedicated_page (>13-25)."""
    expand_existing: list[dict[str, Any]] = []
    split_dedicated_page: list[dict[str, Any]] = []
    mismatch_count = 0
    for row in query_rows:
        if not isinstance(row, dict):
            continue
        current = row.get("current") if isinstance(row.get("current"), dict) else None
        if not current:
            continue
        impressions = current.get("impressions")
        position = current.get("position")
        if not isinstance(impressions, int) or impressions <= 0 or not isinstance(position, (int, float)):
            continue
        pos = float(position)
        if not (6.0 <= pos <= 25.0):
            continue
        query_label = str(row.get("label") or "")
        target_url = row.get("related") if isinstance(row.get("related"), str) else None
        parsed_url = urllib.parse.urlparse(target_url) if target_url else None
        url_path = parsed_url.path if parsed_url else ""
        reg_label = _registrable_label(parsed_url.hostname or "") if parsed_url else ""
        brand_compact = re.sub(r"[^a-z0-9]+", "", reg_label)
        query_compact = re.sub(r"[^a-z0-9]+", "", query_label.lower())
        ascii_query = query_label.isascii()
        q_tokens = _meaningful_tokens(query_label)
        u_tokens = _url_path_tokens(url_path)
        is_branded = bool(brand_compact and len(brand_compact) >= 3 and brand_compact in query_compact)
        has_descriptive_slug = bool(u_tokens)
        possible_mismatch = bool(
            ascii_query
            and target_url
            and has_descriptive_slug
            and not is_branded
            and len(q_tokens) >= 2
            and not (q_tokens & u_tokens)
        )
        if possible_mismatch:
            mismatch_count += 1
        if pos <= 13.0:
            reason = (
                "Ranks in positions 6-13 with no lexical overlap between query and URL path (inferred possible topic mismatch); verify against page title/H1 and existing inventory before expanding or splitting."
                if possible_mismatch
                else "Ranks in positions 6-13; review the existing ranking page and add 2-4 targeted factual sentences if the query fits its topic."
            )
            expand_existing.append({
                "query": query_label,
                "target_url": target_url,
                "position": pos,
                "impressions": impressions,
                "clicks": current.get("clicks", 0),
                "missed_clicks": row.get("missed_clicks"),
                "action": "expand_existing",
                "possible_topic_mismatch": possible_mismatch,
                "topic_check_basis": "inferred_from_url_path_only",
                "reason": reason,
            })
        else:
            split_dedicated_page.append({
                "query": query_label,
                "target_url": target_url,
                "position": pos,
                "impressions": impressions,
                "clicks": current.get("clicks", 0),
                "missed_clicks": row.get("missed_clicks"),
                "action": "split_dedicated_page",
                "possible_topic_mismatch": possible_mismatch,
                "topic_check_basis": "inferred_from_url_path_only",
                "reason": "Ranks beyond position 13 (positions > 13 to 25); review whether a dedicated BOFU page linked from the existing ranking page fits better.",
            })
    key = lambda item: (-(item["missed_clicks"] if item["missed_clicks"] is not None else -1), -item["impressions"], item["query"])
    expand_existing.sort(key=key)
    split_dedicated_page.sort(key=key)
    return {
        "method": "gsc_positions_6_to_25_observational",
        "expand_existing": expand_existing[:50],
        "split_dedicated_page": split_dedicated_page[:50],
        "counts": {
            "expand_existing": len(expand_existing),
            "split_dedicated_page": len(split_dedicated_page),
            "possible_topic_mismatches": mismatch_count,
        },
    }


def group_pages_by_hub(page_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Roll up GSC page metrics by host and first URL path segment (hub / content group)."""
    buckets: dict[tuple[str, str], dict[str, Any]] = {}
    for row in page_rows:
        if not isinstance(row, dict):
            continue
        current = row.get("current") if isinstance(row.get("current"), dict) else None
        url = str(row.get("label") or "")
        if not current or not url:
            continue
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower()
        path = parsed.path.strip("/")
        hub = "/" if not path else f"/{path.split('/', 1)[0].lower()}/"
        bucket = buckets.setdefault((host, hub), {
            "host": host,
            "hub": hub,
            "pages_count": 0,
            "clicks": 0,
            "impressions": 0,
            "_pos_weighted": 0.0,
            "_pos_impressions": 0,
            "missed_clicks": 0,
            "_has_missed": False,
        })
        impressions = int(current.get("impressions") or 0)
        clicks = int(current.get("clicks") or 0)
        pos_raw = current.get("position")
        bucket["pages_count"] += 1
        bucket["clicks"] += clicks
        bucket["impressions"] += impressions
        if isinstance(pos_raw, (int, float)) and not isinstance(pos_raw, bool) and impressions > 0:
            bucket["_pos_weighted"] += float(pos_raw) * impressions
            bucket["_pos_impressions"] += impressions
        mc = row.get("missed_clicks")
        if isinstance(mc, int):
            bucket["missed_clicks"] += mc
            bucket["_has_missed"] = True
    groups: list[dict[str, Any]] = []
    for bucket in buckets.values():
        impr = bucket["impressions"]
        pos_impr = bucket["_pos_impressions"]
        groups.append({
            "host": bucket["host"],
            "hub": bucket["hub"],
            "pages_count": bucket["pages_count"],
            "clicks": bucket["clicks"],
            "impressions": impr,
            "ctr": round(bucket["clicks"] / impr, 4) if impr > 0 else None,
            "position": round(bucket["_pos_weighted"] / pos_impr, 2) if pos_impr > 0 else None,
            "missed_clicks": bucket["missed_clicks"] if bucket["_has_missed"] else None,
        })
    groups.sort(key=lambda g: (-(g["missed_clicks"] if g["missed_clicks"] is not None else -1), -g["impressions"], g["host"], g["hub"]))
    return groups


def _search_period(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    names = {"windowStart": "start", "windowEnd": "end", "previousStart": "previous_start", "previousEnd": "previous_end"}
    if not isinstance(raw, dict) or not isinstance(raw.get("days"), int) or any(
        not isinstance(raw.get(key), str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw[key]) for key in names
    ):
        raise MeasurementUnavailableError("Search summary returned an invalid period")
    return {**{new: raw[old] for old, new in names.items()}, "days": raw["days"]}


def _day_counts(raw: Any) -> dict[str, int | None]:
    raw = raw if isinstance(raw, dict) else {}
    return {key: raw[key] if type(raw.get(key)) is int and raw[key] >= 0 else None for key in ("current", "previous")}


def _search_property(raw: dict[str, Any], period: dict[str, Any] | None) -> dict[str, Any]:
    """The pod withholds incomplete comparisons; check its day counts here too before showing one."""
    days = _day_counts(raw.get("collectedDays"))
    complete = period is not None and days == {"current": period["days"], "previous": period["days"]}
    return {
        "collected_days": days,
        "current": _search_totals(raw.get("current")),
        "previous": _search_totals(raw.get("previous")) if complete else None,
    }


def _sanitize_collector_item(
    item: Any,
    *,
    expected_tenant_id: str,
    expected_resource_id: str | None = None,
) -> dict[str, Any] | None:
    """Strictly project typed, scalar-only collector status fields; fail closed on missing/mismatched identity or nested values."""
    if not isinstance(item, dict):
        return None
    raw_tid = item.get("tenantId")
    raw_rid = item.get("resourceId")
    raw_conn = item.get("connector")
    if not isinstance(raw_tid, str) or not isinstance(raw_rid, str) or not isinstance(raw_conn, str):
        return None
    if not raw_tid or raw_tid != expected_tenant_id or raw_tid != raw_tid.strip():
        return None
    if not raw_rid or raw_rid != raw_rid.strip():
        return None
    if expected_resource_id is not None and raw_rid != expected_resource_id:
        return None
    if raw_conn not in _COLLECTOR_VALID_CONNECTORS:
        return None

    out: dict[str, Any] = {
        "tenantId": raw_tid,
        "resourceId": raw_rid,
        "connector": raw_conn,
    }
    for key in _COLLECTOR_STRING_FIELDS:
        if key not in item or item[key] is None:
            continue
        val = item[key]
        if not isinstance(val, str):
            return None
        trimmed = val.strip()
        if trimmed:
            out[key] = trimmed
    for key in _COLLECTOR_BOOL_FIELDS:
        if key not in item or item[key] is None:
            continue
        val = item[key]
        if not isinstance(val, bool):
            return None
        out[key] = val
    for key in _COLLECTOR_INT_FIELDS:
        if key not in item or item[key] is None:
            continue
        val = item[key]
        if not isinstance(val, int) or isinstance(val, bool):
            return None
        out[key] = val

    if "lastErrorClass" in item and item["lastErrorClass"] is not None:
        raw_err_cls = item["lastErrorClass"]
        if not isinstance(raw_err_cls, str):
            return None
        err_cls = raw_err_cls.strip()
        if err_cls and _COLLECTOR_ERROR_CLASS_RE.fullmatch(err_cls):
            out["lastErrorClass"] = err_cls

    raw_state = item.get("freshnessState")
    if raw_state is not None:
        if not isinstance(raw_state, str) or raw_state.strip() not in _COLLECTOR_VALID_FRESHNESS_STATES:
            return None
        out["freshnessState"] = raw_state.strip()
    else:
        out["freshnessState"] = "never_collected"

    # Intentionally omit raw lastErrorMessage and any non-allowlisted / nested fields
    return out


class MeasurementUnavailableError(RuntimeError):
    """Raised when the shared measurement pod is unreachable, misconfigured, or frozen."""


class MeasurementPodVersionMismatchError(MeasurementUnavailableError):
    """Raised when the measurement pod reports an incompatible API/schema version."""


class MeasurementPodAuthError(MeasurementUnavailableError):
    """Raised when the measurement pod rejects credentials or tenant/resource grants."""


class MeasurementWritesFrozenError(MeasurementUnavailableError):
    """Raised when measurement writes are explicitly frozen for cutover/checkpoint."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse all HTTP 3xx redirects so Authorization headers can never leak across origins."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise MeasurementUnavailableError(f"Measurement pod returned disallowed redirect (HTTP {code})")


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())

_COMMON_DIMS_SCHEMA: dict[str, dict[str, Any]] = {
    "scope": {"type": "string", "required": True},
    "method": {"type": "string", "required": True},
    "run_id": {"type": "string", "required": True},
    "legacy_context": {"type": "string", "required": False},
    "evidence_ref": {"type": "string", "required": True},
    "value_status": {"type": "string", "required": False},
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


def validate_pod_base_url(url: str, *, allow_loopback_http: bool = False) -> str:
    parsed = urllib.parse.urlsplit(url.strip())
    if not parsed.hostname:
        raise ValueError("ORRERY_MEASUREMENT_POD_URL must specify a valid host")
    is_loopback_http = (
        allow_loopback_http
        and parsed.scheme == "http"
        and parsed.hostname in _LOOPBACK_HOSTS
    )
    if parsed.scheme != "https" and not is_loopback_http:
        raise ValueError(
            "ORRERY_MEASUREMENT_POD_URL must use https:// (or explicitly enabled loopback http://)"
        )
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
    raw_evidence_allowed: bool = False

    def __post_init__(self) -> None:
        if not self.tenant_id.strip():
            raise ValueError("tenant_id is required")
        if not self.resource_id.strip():
            raise ValueError("resource_id is required")
        if self.resource_type not in {"site", "analytics_property", "ad_account", "server_service"}:
            raise ValueError(f"unsupported resource_type: {self.resource_type}")
        if not self.source_resource_id.strip():
            object.__setattr__(self, "source_resource_id", f"orrery:{self.resource_type}:{self.resource_id}")
        if not isinstance(self.raw_evidence_allowed, bool):
            raise ValueError("raw_evidence_allowed must be a boolean")


def parse_resource_map(raw: str | dict[str, Any], *, default_tenant_id: str) -> dict[str, ResourceMapping]:
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("ORRERY_MEASUREMENT_RESOURCE_MAP must be valid JSON") from exc
    else:
        parsed = raw
    if not isinstance(parsed, dict) or not parsed:
        raise ValueError("ORRERY_MEASUREMENT_RESOURCE_MAP must be a non-empty JSON object")

    out: dict[str, ResourceMapping] = {}
    seen_targets: set[tuple[str, str]] = set()
    for dom, entry in parsed.items():
        if not isinstance(dom, str) or not dom.strip() or not isinstance(entry, dict):
            raise ValueError("ORRERY_MEASUREMENT_RESOURCE_MAP entries must map domain strings to objects")
        key = dom.strip().lower().rstrip(".")
        tid = str(entry.get("tenantId") or default_tenant_id).strip()
        rid = str(entry.get("resourceId") or "").strip()
        if not rid:
            raise ValueError(f"ORRERY_MEASUREMENT_RESOURCE_MAP entry for '{key}' must declare explicit resourceId")
        target = (tid, rid)
        if target in seen_targets:
            raise ValueError(f"Duplicate (tenantId, resourceId) mapping target: {target}")
        seen_targets.add(target)
        raw_allowed = entry.get("rawEvidenceAllowed", False)
        if not isinstance(raw_allowed, bool):
            raise ValueError(
                f"ORRERY_MEASUREMENT_RESOURCE_MAP entry for '{key}' must set boolean rawEvidenceAllowed"
            )
        out[key] = ResourceMapping(
            tenant_id=tid,
            resource_id=rid,
            resource_type=str(entry.get("resourceType") or "site").strip(),
            source_resource_id=str(entry.get("sourceResourceId") or f"orrery:site:{rid}").strip(),
            display_name=str(entry.get("displayName") or key).strip(),
            raw_evidence_allowed=raw_allowed,
        )
    return out


def build_explicit_resource_map(
    domains: set[str] | list[str],
    *,
    tenant_id: str = "orrery",
    raw_evidence_allowed: bool = False,
) -> dict[str, ResourceMapping]:
    """Construct an explicit per-domain ResourceMapping table (for migration configs & tests)."""
    out: dict[str, ResourceMapping] = {}
    for dom in sorted({d.strip().lower().rstrip(".") for d in domains if d and d.strip()}):
        out[dom] = ResourceMapping(
            tenant_id=tenant_id,
            resource_id=f"site:{dom}",
            resource_type="site",
            source_resource_id=f"orrery:site:{dom}",
            display_name=dom,
            raw_evidence_allowed=raw_evidence_allowed,
        )
    return out


@dataclass(frozen=True)
class MeasurementPodConfig:
    base_url: str
    bearer_token: str
    resource_map: dict[str, ResourceMapping]
    tenant_id: str = "orrery"
    raw_evidence_token: str | None = None
    expected_api_version: str = PINNED_MEASUREMENT_API_VERSION
    timeout_s: float = DEFAULT_TIMEOUT_SECONDS
    max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES
    batch_size: int = MAX_POD_BATCH_OBSERVATIONS
    max_atomic_observations: int = MAX_POD_ATOMIC_OBSERVATIONS
    allow_loopback_http: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "base_url",
            validate_pod_base_url(self.base_url, allow_loopback_http=self.allow_loopback_http),
        )
        if not self.bearer_token or not self.bearer_token.strip():
            raise ValueError("ORRERY_MEASUREMENT_POD_TOKEN is required when pod authority is enabled")
        if not self.tenant_id or not self.tenant_id.strip():
            raise ValueError("ORRERY_MEASUREMENT_TENANT_ID must be non-empty")
        if not isinstance(self.resource_map, dict) or not self.resource_map:
            raise ValueError(
                "Explicit resource_map (ORRERY_MEASUREMENT_RESOURCE_MAP or _FILE) is required; "
                "hostname-only implicit tenant mapping is disallowed"
            )
        if self.raw_evidence_token is not None and not self.raw_evidence_token.strip():
            object.__setattr__(self, "raw_evidence_token", None)
        if self.raw_evidence_token is not None and hmac.compare_digest(
            self.raw_evidence_token.strip(), self.bearer_token.strip()
        ):
            raise ValueError(
                "ORRERY_MEASUREMENT_RAW_EVIDENCE_TOKEN must be distinct from ORRERY_MEASUREMENT_POD_TOKEN"
            )
        if self.timeout_s <= 0 or self.timeout_s > 60:
            raise ValueError("timeout_s must be in (0, 60]")
        if self.max_response_bytes < 1024 or self.max_response_bytes > 64 * 1024 * 1024:
            raise ValueError("max_response_bytes out of bounds")
        if not 1 <= self.batch_size <= MAX_POD_BATCH_OBSERVATIONS:
            raise ValueError(f"batch_size must be in [1, {MAX_POD_BATCH_OBSERVATIONS}]")
        if not 0 <= self.max_atomic_observations <= MAX_POD_ATOMIC_OBSERVATIONS:
            raise ValueError(f"max_atomic_observations must be in [0, {MAX_POD_ATOMIC_OBSERVATIONS}]")

    def resolve_resource(self, domain: str) -> ResourceMapping:
        norm = domain.strip().lower().rstrip(".")
        mapped = self.resource_map.get(norm)
        if mapped is None:
            raise ValueError(f"Domain '{norm}' is not mapped in ORRERY_MEASUREMENT_RESOURCE_MAP")
        return mapped

    def resolve_by_target(self, tenant_id: str, resource_id: str) -> ResourceMapping | None:
        for m in self.resource_map.values():
            if m.tenant_id == tenant_id and m.resource_id == resource_id:
                return m
        return None

    def all_tenants(self) -> list[str]:
        return sorted({m.tenant_id for m in self.resource_map.values()})

    def reverse_lookup_map(self) -> dict[tuple[str, str], str]:
        return {(m.tenant_id, m.resource_id): dom for dom, m in self.resource_map.items()}

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "MeasurementPodConfig":
        source = os.environ if env is None else env
        base_url = source.get("ORRERY_MEASUREMENT_POD_URL", "").strip()
        token = source.get("ORRERY_MEASUREMENT_POD_TOKEN", "").strip()
        raw_ev_token = source.get("ORRERY_MEASUREMENT_RAW_EVIDENCE_TOKEN", "").strip() or None
        tenant_id = source.get("ORRERY_MEASUREMENT_TENANT_ID", "orrery").strip()
        expected_version = source.get("ORRERY_MEASUREMENT_POD_VERSION", PINNED_MEASUREMENT_API_VERSION).strip()
        timeout_raw = source.get("ORRERY_MEASUREMENT_POD_TIMEOUT_S", str(DEFAULT_TIMEOUT_SECONDS)).strip()
        max_bytes_raw = source.get("ORRERY_MEASUREMENT_POD_MAX_BYTES", str(DEFAULT_MAX_RESPONSE_BYTES)).strip()
        batch_raw = source.get("ORRERY_MEASUREMENT_POD_BATCH_SIZE", str(MAX_POD_BATCH_OBSERVATIONS)).strip()
        allow_loopback = source.get("ORRERY_MEASUREMENT_ALLOW_LOOPBACK_HTTP", "").strip().lower() in {"1", "true", "yes"}
        raw_map = source.get("ORRERY_MEASUREMENT_RESOURCE_MAP", "").strip()
        map_file = source.get("ORRERY_MEASUREMENT_RESOURCE_MAP_FILE", "").strip()

        if map_file:
            raw_map = Path(map_file).read_text(encoding="utf-8")
        if not raw_map:
            raise ValueError("ORRERY_MEASUREMENT_RESOURCE_MAP or ORRERY_MEASUREMENT_RESOURCE_MAP_FILE is required")

        try:
            timeout_s = float(timeout_raw)
        except ValueError as exc:
            raise ValueError("ORRERY_MEASUREMENT_POD_TIMEOUT_S must be numeric") from exc
        try:
            max_response_bytes = int(max_bytes_raw)
        except ValueError as exc:
            raise ValueError("ORRERY_MEASUREMENT_POD_MAX_BYTES must be an integer") from exc
        try:
            batch_size = int(batch_raw)
        except ValueError as exc:
            raise ValueError("ORRERY_MEASUREMENT_POD_BATCH_SIZE must be an integer") from exc

        resource_map = parse_resource_map(raw_map, default_tenant_id=tenant_id)
        return cls(
            base_url=base_url,
            bearer_token=token,
            resource_map=resource_map,
            tenant_id=tenant_id,
            raw_evidence_token=raw_ev_token,
            expected_api_version=expected_version,
            timeout_s=timeout_s,
            max_response_bytes=max_response_bytes,
            batch_size=batch_size,
            allow_loopback_http=allow_loopback,
        )


def format_decimal_ratio(numerator: int | float, denominator: int) -> str:
    if denominator == 0:
        return "0"
    try:
        ratio = Decimal(str(numerator)) / Decimal(str(denominator))
    except (InvalidOperation, ZeroDivisionError):
        return "0"
    text = format(ratio.quantize(Decimal("0.000000000001")), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def sanitize_evidence_ref(evidence_ref: str) -> str:
    """Return an opaque browser-safe evidence identifier (idempotent & replayable); never expose raw private paths."""
    cleaned = evidence_ref.strip()
    match = _SHA256_PREFIX_RE.fullmatch(cleaned)
    if match:
        return f"sha256:{match.group(1)}"
    opaque_match = _OPAQUE_EVIDENCE_RE.fullmatch(cleaned)
    if opaque_match:
        return cleaned
    digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
    return f"evidence:ev_{digest}"


def evidence_id_for_ref(evidence_ref: str, *, tenant_id: str, resource_id: str) -> tuple[str, str]:
    """Return globally collision-free (tenant/resource-scoped evidenceId, content sha256)."""
    cleaned = evidence_ref.strip()
    match = _SHA256_PREFIX_RE.fullmatch(cleaned)
    opaque_match = _OPAQUE_EVIDENCE_RE.fullmatch(cleaned)
    if match:
        digest = match.group(1)
    elif opaque_match:
        digest = opaque_match.group(1)
    else:
        digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
    scoped_payload = json.dumps([tenant_id, resource_id, digest], separators=(",", ":"), ensure_ascii=True)
    scoped = hashlib.sha256(scoped_payload.encode("utf-8")).hexdigest()[:32]
    return f"ev_{scoped}", digest


def infer_source_name(metric: str) -> str:
    """Deterministic source attribution derived strictly from metric identity (batch-invariant)."""
    if metric.startswith("gsc_"):
        return "orrery_gsc"
    if metric.startswith("aeo_"):
        return "orrery_answer_panel"
    if metric == "signup_click_rate":
        return "orrery_analytics"
    return "orrery_manual"


def _evidence_handle(
    evidence_ref: str,
    *,
    tenant_id: str,
    resource_id: str,
    byte_size: int = 0,
    extension: str | None = None,
) -> dict[str, Any]:
    """Build an immutable opaque evidence metadata handle scoped to (tenant_id, resource_id)."""
    ev_id, digest = evidence_id_for_ref(evidence_ref, tenant_id=tenant_id, resource_id=resource_id)
    if _SHA256_PREFIX_RE.fullmatch(evidence_ref.strip()):
        uri_pointer = f"evidence://orrery/sha256/{digest}"
        media_type = "application/zip" if extension == "zip" else (
            "application/json" if extension == "json" else "application/octet-stream"
        )
    else:
        uri_pointer = f"evidence://orrery/ref/{digest}"
        media_type = "text/plain"
    return {
        "evidenceId": ev_id,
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
    is_unknown_rate = defn["valueType"] != "integer" and int(denominator) == 0
    dimensions = {
        "scope": scope,
        "method": method,
        "run_id": run_id,
        "legacy_context": legacy_context,
        "evidence_ref": sanitize_evidence_ref(evidence),
        "value_status": "unknown" if is_unknown_rate else "measured",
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
        obs["valueText"] = format_decimal_ratio(numerator, den_int)
        obs["numerator"] = numerator
        obs["denominator"] = den_int
        if den_int == 0:
            obs["exclusions"] = {"eligible_denominator_zero": True, "value_status": "unknown"}
    return obs


def observation_to_receipt_row(
    point: dict[str, Any],
    *,
    domain: str,
    comparable: bool = True,
    incompatibility_reason: str | None = None,
    coverage_lookup: dict[tuple[str, str, str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Translate a shared-core querySeries point back to an Orrery observation row + exact-window provenance."""
    dims = point.get("dimensions") or {}
    metric = str(point["metricId"])
    scope = str(dims.get("scope") or "")
    method = str(dims.get("method") or "")
    evidence_ref = sanitize_evidence_ref(str(dims.get("evidence_ref") or f"evidence:{point.get('evidenceId', '')}"))
    legacy_context = dims.get("legacy_context", "unknown")

    numerator = point.get("numerator")
    denominator = point.get("denominator")
    if numerator is None and point.get("valueNum") is not None:
        numerator = point["valueNum"]

    exclusions = point.get("exclusions") or {}
    is_unknown = (
        (denominator is not None and denominator == 0)
        or bool(exclusions.get("eligible_denominator_zero"))
        or exclusions.get("value_status") == "unknown"
        or dims.get("value_status") == "unknown"
    )
    if denominator is not None:
        value = None if is_unknown else numerator / denominator
    else:
        value = numerator

    pod_run_id = str(point.get("runId") or "")
    display_run_id = str(dims.get("run_id") or pod_run_id)
    source_name = str(point.get("source") or "")
    win_start = str(point["windowStart"])
    win_end = str(point["windowEnd"])

    # Match coverage strictly by exact (source, windowStart, windowEnd); never inherit unrelated windows.
    cov = (coverage_lookup or {}).get((source_name, win_start, win_end)) or {}

    # Build a browser-safe dimensions projection: NEVER expose raw private locators nested inside dimensions.
    safe_dims: dict[str, Any] = {}
    for k, v in dims.items():
        if k == "evidence_ref":
            safe_dims[k] = evidence_ref
        elif isinstance(v, str) and "evidence" in str(k).lower():
            safe_dims[k] = sanitize_evidence_ref(v)
        else:
            safe_dims[k] = v

    return {
        "domain": domain,
        "metric": metric,
        "scope": scope,
        "method": method,
        "start_date": win_start,
        "end_date": win_end,
        "run_id": display_run_id,
        "numerator": numerator,
        "denominator": denominator,
        "evidence": evidence_ref,
        "value": value,
        "value_status": "unknown" if is_unknown else "measured",
        "_record_seq": int(point.get("recordSeq") or 0),
        "stored_value_num": point.get("valueNum"),
        "stored_value_text": point.get("valueText"),
        "unit": (ORRERY_METRIC_DEFINITIONS.get(metric) or {}).get("unit", "unknown"),
        "window": {"start_date": win_start, "end_date": win_end},
        # Enriched shared-core provenance & comparability fields (#11)
        "definition_version": point.get("definitionVersion"),
        "dimensions": safe_dims,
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


def _pod_run_identity(
    *,
    tenant_id: str,
    resource_id: str,
    source_name: str,
    run_label: str,
    window_start: str,
    window_end: str,
) -> tuple[str, str]:
    """Derive bijective (runId, idempotencyKey) from the complete envelope identity."""
    envelope = json.dumps(
        [tenant_id, resource_id, source_name, run_label, window_start, window_end],
        separators=(",", ":"),
        ensure_ascii=True,
    )
    digest = hashlib.sha256(envelope.encode("utf-8")).hexdigest()[:32]
    return f"orrery_{digest}", f"orrery-run:{digest}"


def _coverage_status_for_items(observations: list[dict[str, Any]], *, is_last: bool) -> str:
    if not is_last:
        return "partial"
    unknown_count = sum(1 for o in observations if (o.get("dimensions") or {}).get("value_status") == "unknown")
    # Preserve unknown values without falsely reporting measured zero AND stay within the shared-core
    # contract (which forbids ingesting observations under 'not-collected').
    if unknown_count > 0:
        return "partial"
    all_measured_zero = all(
        (o.get("valueNum") == 0 if "valueNum" in o else o.get("numerator") == 0)
        for o in observations
    )
    return "zero" if all_measured_zero else "successful"


def _parse_publish_counts(status: int, body: Any, *, context: str) -> dict[str, int]:
    """Validate post-dispatch publish response counters; mark any malformed/non-200 outcome ambiguous."""
    if status != 200 or not isinstance(body, dict):
        err = MeasurementUnavailableError(f"{context} failed with HTTP {status}")
        err._orrery_ambiguous_publish = True  # type: ignore[attr-defined]
        raise err
    if "inserted" not in body or "replayedNoop" not in body:
        err = MeasurementUnavailableError(f"{context} returned incomplete counters")
        err._orrery_ambiguous_publish = True  # type: ignore[attr-defined]
        raise err
    ins = body["inserted"]
    dup = body["replayedNoop"]
    if (
        isinstance(ins, bool)
        or not isinstance(ins, int)
        or ins < 0
        or isinstance(dup, bool)
        or not isinstance(dup, int)
        or dup < 0
    ):
        err = MeasurementUnavailableError(f"{context} returned malformed counters")
        err._orrery_ambiguous_publish = True  # type: ignore[attr-defined]
        raise err
    return {"inserted": ins, "duplicates": dup}


class MeasurementPodClient:
    """Bounded, version-pinned, redirect-blocking, fail-closed HTTP client for Measurement Pod."""

    def __init__(self, config: MeasurementPodConfig) -> None:
        self._search_lock = threading.Lock()
        self._search_sites: dict[tuple[str, str | None], tuple[float, dict[str, Any]]] = {}
        self.config = config
        self._last_verified_version: str | None = None
        self._defined_tenants: set[str] = set()
        self._registered_resources: set[tuple[str, str]] = set()

    @property
    def api_version(self) -> str:
        return self._last_verified_version or self.config.expected_api_version

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
        authenticated: bool = True,
        token_override: str | None = None,
    ) -> tuple[int, Any]:
        url = self.config.base_url + path
        if query:
            filtered = {k: str(v) for k, v in query.items() if v is not None}
            if filtered:
                url += "?" + urllib.parse.urlencode(filtered)

        headers = {
            "Accept": "application/json",
            "User-Agent": "Orrery-MeasurementClient/1.0",
        }
        data: bytes | None = None
        if authenticated:
            tok = token_override if token_override is not None else self.config.bearer_token
            headers["Authorization"] = f"Bearer {tok}"
        if payload is not None:
            data = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with _NO_REDIRECT_OPENER.open(req, timeout=self.config.timeout_s) as resp:
                raw = self._read_bounded(resp)
                return resp.status, self._parse_json(raw)
        except MeasurementUnavailableError:
            raise
        except urllib.error.HTTPError as exc:
            try:
                raw = self._read_bounded(exc)
            finally:
                exc.close()
            if exc.code in (401, 403):
                err = MeasurementPodAuthError(
                    f"Measurement pod rejected scoped authorization (HTTP {exc.code})"
                )
                err._orrery_definitive_reject = True  # type: ignore[attr-defined]
                raise err from None
            if exc.code == 409:
                err_val = ValueError(
                    "conflicting replay: the measurement pod rejected conflicting evidence or values"
                )
                err_val._orrery_definitive_reject = True  # type: ignore[attr-defined]
                raise err_val from None
            if exc.code == 400:
                err_val = ValueError(
                    "measurement pod rejected invalid observation payload"
                )
                err_val._orrery_definitive_reject = True  # type: ignore[attr-defined]
                raise err_val from None
            if exc.code == 404:
                return 404, None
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
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
            raise MeasurementUnavailableError("Measurement pod returned malformed JSON") from None

    def verify_version(self) -> dict[str, Any]:
        """Revalidate pod API version & role fail-closed at every operation boundary."""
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
        self._last_verified_version = str(reported)
        return body

    def ensure_definitions(self, tenant_id: str) -> None:
        tid = tenant_id.strip()
        if tid in self._defined_tenants:
            return
        for defn in ORRERY_METRIC_DEFINITIONS.values():
            status, _ = self._request_json("POST", "/api/measurement/definitions", payload={"tenantId": tid, **defn})
            if status not in (200, 201):
                raise MeasurementUnavailableError(f"Failed to register definition {defn['metricId']} (HTTP {status})")
        self._defined_tenants.add(tid)

    def ensure_resource(self, domain: str, *, active_from: str = "2020-01-01T00:00:00Z") -> ResourceMapping:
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

    def _resolve_evidence_handle(
        self,
        evidence_ref: str,
        *,
        mapping: ResourceMapping,
        source_meta: dict[str, tuple[int, str]] | None = None,
    ) -> dict[str, Any]:
        """Build an evidence handle, preserving recorded pod metadata when raw bytes were not supplied."""
        digest_match = _SHA256_PREFIX_RE.fullmatch(evidence_ref.strip())
        explicit_meta = bool(digest_match and source_meta and digest_match.group(1) in source_meta)
        byte_size, ext = (0, None)
        if explicit_meta and digest_match and source_meta:
            byte_size, ext = source_meta[digest_match.group(1)]
        ev = _evidence_handle(
            evidence_ref,
            tenant_id=mapping.tenant_id,
            resource_id=mapping.resource_id,
            byte_size=byte_size,
            extension=ext,
        )
        existing_ev = self.query_evidence_metadata(ev["evidenceId"], mapping.tenant_id, _verify=False)
        if existing_ev is not None:
            if (
                existing_ev.get("tenantId") != mapping.tenant_id
                or existing_ev.get("resourceId") != mapping.resource_id
                or existing_ev.get("sha256") != ev["sha256"]
            ):
                raise ValueError(
                    "conflicting replay: the measurement pod already recorded different evidence metadata"
                )
            if explicit_meta:
                if (
                    existing_ev.get("uriPointer") != ev["uriPointer"]
                    or existing_ev.get("byteSize") != ev["byteSize"]
                    or existing_ev.get("mediaType") != ev["mediaType"]
                ):
                    raise ValueError(
                        "conflicting replay: the measurement pod already recorded different evidence metadata"
                    )
            else:
                ev = {
                    **ev,
                    "uriPointer": str(existing_ev["uriPointer"]),
                    "byteSize": int(existing_ev["byteSize"]),
                    "mediaType": str(existing_ev["mediaType"]),
                }
        return ev

    def _preflight_conflict_check(
        self,
        groups: list[tuple[tuple[str, str, str], list[tuple[Any, ...]]]],
        *,
        source_meta: dict[str, tuple[int, str]] | None = None,
        legacy_context: str = "unknown",
    ) -> None:
        """Exhaustively check evidence metadata and exact canonical observation payloads BEFORE writing."""
        # 1. Check evidence handle metadata conflicts across every group
        for (domain, _source_name, evidence_ref), _items in groups:
            mapping = self.config.resolve_resource(domain)
            self._resolve_evidence_handle(evidence_ref, mapping=mapping, source_meta=source_meta)

        # 2. Check existing observations across every target (domain, metric) using exact canonical equality
        by_dm: dict[tuple[str, str], list[tuple[Any, ...]]] = {}
        for _key, items in groups:
            for rec in items:
                by_dm.setdefault((rec[0], rec[1]), []).append(rec)

        for (domain, metric), recs in by_dm.items():
            mapping = self.config.resolve_resource(domain)
            res = self.query_series(domain, metric, _verify=False)
            existing_map: dict[tuple[Any, ...], dict[str, Any]] = {}
            for pt in res["points"]:
                dims = pt.get("dimensions") or {}
                ident = (
                    domain,
                    metric,
                    str(dims.get("scope") or ""),
                    str(dims.get("method") or ""),
                    str(pt["windowStart"]),
                    str(pt["windowEnd"]),
                    str(dims.get("run_id") or pt.get("runId") or ""),
                )
                existing_map[ident] = pt

            for rec in recs:
                ident = rec[:7]
                pt = existing_map.get(ident)
                if pt is None:
                    continue
                proposed = receipt_to_observation(rec, legacy_context=legacy_context)
                exp_ev_id, _ = evidence_id_for_ref(
                    rec[9],
                    tenant_id=mapping.tenant_id,
                    resource_id=mapping.resource_id,
                )
                # Exact equality matching the pod's canonical payload digest (no float tolerance!)
                exact_match = (
                    pt.get("source") == infer_source_name(metric)
                    and pt.get("evidenceId") == exp_ev_id
                    and pt.get("definitionVersion") == proposed["definitionVersion"]
                    and pt.get("windowTz") == proposed["windowTz"]
                    and pt.get("grain") == proposed["grain"]
                    and pt.get("valueNum") == proposed.get("valueNum")
                    and pt.get("valueText") == proposed.get("valueText")
                    and pt.get("numerator") == proposed.get("numerator")
                    and pt.get("denominator") == proposed.get("denominator")
                    and (pt.get("dimensions") or {}) == proposed["dimensions"]
                    and (pt.get("exclusions") or None) == (proposed.get("exclusions") or None)
                    and pt.get("interpretationVersion") == proposed["interpretationVersion"]
                    and pt.get("sourceRevision", 1) == proposed.get("sourceRevision", 1)
                    and pt.get("sourceAsOf") == proposed["sourceAsOf"]
                )
                if not exact_match:
                    raise ValueError(
                        "conflicting replay: the measurement pod already recorded different evidence or values"
                    )

    def validate_receipts_admission(
        self,
        receipts: list[tuple[Any, ...]],
        *,
        allow_multi_group: bool = False,
    ) -> tuple[
        list[tuple[tuple[str, str, str], list[tuple[Any, ...]]]],
        set[str],
        bool,
        bool,
        bool,
    ]:
        """Validate receipt batch limits, explicit mappings, duplicates, and single-tenant atomicity before any network call."""
        if not receipts:
            raise ValueError("a batch must contain at least 1 receipt")
        if len(receipts) > MAX_POD_STAGED_OBSERVATIONS:
            raise ValueError(
                f"atomic import exceeds pod staged limit ({MAX_POD_STAGED_OBSERVATIONS} observations); "
                "split into smaller imports rather than downgrading to non-atomic sequential writes"
            )

        # Fail fast on unmapped domains or in-batch conflicting duplicates before touching network.
        seen: dict[tuple[Any, ...], tuple[Any, ...]] = {}
        for rec in receipts:
            self.config.resolve_resource(rec[0])
            identity = rec[:7]
            tail = (rec[7], rec[8], sanitize_evidence_ref(rec[9]))
            if identity in seen and seen[identity] != tail:
                raise ValueError("conflicting replay: the run already recorded different evidence or values")
            seen[identity] = tail

        # Group contiguous runs by (domain, metric-derived source_name, evidence) so batch composition
        # never alters source identity AND insertion order (recordSeq) is preserved 100% faithfully.
        groups: list[tuple[tuple[str, str, str], list[tuple[Any, ...]]]] = []
        for rec in receipts:
            key = (rec[0], infer_source_name(rec[1]), rec[9])
            if groups and groups[-1][0] == key:
                groups[-1][1].append(rec)
            else:
                groups.append((key, [rec]))

        tenants = {self.config.resolve_resource(domain).tenant_id for (domain, _, _), _items in groups}
        if len(tenants) > 1:
            raise ValueError(
                "pod authority requires a single tenant per atomic batch; "
                "partition multi-tenant imports by tenant rather than downgrading to non-atomic sequential writes"
            )
        needs_multi_or_large = len(groups) > 1 or len(receipts) > self.config.batch_size
        can_use_atomic = (
            len(tenants) == 1
            and len(groups) <= MAX_POD_ATOMIC_GROUPS
            and len(receipts) <= self.config.max_atomic_observations
        )
        can_use_staged_atomic = (
            len(tenants) == 1
            and self.config.max_atomic_observations > 0
            and len(receipts) <= MAX_POD_STAGED_OBSERVATIONS
        )

        if not allow_multi_group and needs_multi_or_large and not can_use_atomic:
            raise ValueError(
                f"atomic batch exceeds pod limits (at most {self.config.max_atomic_observations} observations "
                f"and {MAX_POD_ATOMIC_GROUPS} groups)"
            )
        if allow_multi_group and needs_multi_or_large and self.config.max_atomic_observations > 0 and not can_use_atomic and not can_use_staged_atomic:
            raise ValueError(
                f"atomic import exceeds pod staged limit ({MAX_POD_STAGED_OBSERVATIONS} observations); "
                "split into smaller imports rather than downgrading to non-atomic sequential writes"
            )
        return groups, tenants, needs_multi_or_large, can_use_atomic, can_use_staged_atomic

    def record_receipts(
        self,
        receipts: list[tuple[Any, ...]],
        *,
        source_meta: dict[str, tuple[int, str]] | None = None,
        legacy_context: str = "unknown",
        allow_multi_group: bool = False,
    ) -> dict[str, Any]:
        """Translate and ingest validated Orrery receipts idempotently into the measurement pod.

        Interactive API batches require a single (domain, source, evidence) envelope (<= 500 rows)
        so every batch commits atomically in one pod db.batch() transaction. Multi-group/multi-chunk
        migrations (allow_multi_group=True) run exhaustive preflight conflict checks before chunk 1.
        """
        groups, tenants, needs_multi_or_large, can_use_atomic, can_use_staged_atomic = (
            self.validate_receipts_admission(receipts, allow_multi_group=allow_multi_group)
        )

        # Revalidate pod version fail-closed at every operation boundary.
        self.verify_version()

        def _build_atomic_group_envelopes(
            run_groups: list[tuple[tuple[str, str, str], list[tuple[Any, ...]]]],
            *,
            max_obs_per_envelope: int,
        ) -> list[dict[str, Any]]:
            envelopes: list[dict[str, Any]] = []
            for (domain, source_name, evidence_ref), items in run_groups:
                mapping = self.ensure_resource(domain)
                min_start = min(r[4] for r in items)
                max_end = max(r[5] for r in items)
                distinct_rids = sorted({r[6] for r in items})
                run_label = distinct_rids[0] if len(distinct_rids) == 1 else (
                    "batch-" + hashlib.sha256("|".join(distinct_rids).encode("utf-8")).hexdigest()[:24]
                )
                pod_rid, run_idem = _pod_run_identity(
                    tenant_id=mapping.tenant_id,
                    resource_id=mapping.resource_id,
                    source_name=source_name,
                    run_label=run_label,
                    window_start=min_start,
                    window_end=max_end,
                )
                ev_base = self._resolve_evidence_handle(
                    evidence_ref,
                    mapping=mapping,
                    source_meta=source_meta,
                )
                ev_payload = {
                    **ev_base,
                    "collectedAt": f"{max_end}T00:00:00Z",
                    "sourceAsOf": f"{max_end}T00:00:00Z",
                }
                observations = [
                    receipt_to_observation(r, legacy_context=legacy_context)
                    for r in items
                ]
                num_sub = (len(observations) + max_obs_per_envelope - 1) // max_obs_per_envelope
                for sub_idx in range(num_sub):
                    sub_obs = observations[sub_idx * max_obs_per_envelope : (sub_idx + 1) * max_obs_per_envelope]
                    is_last = sub_idx == num_sub - 1
                    cov_status = _coverage_status_for_items(observations, is_last=is_last)
                    env_entry: dict[str, Any] = {
                        "resourceId": mapping.resource_id,
                        "source": source_name,
                        "runId": pod_rid,
                        "runIdempotencyKey": run_idem,
                        "sourceResourceId": mapping.source_resource_id,
                        "windowStart": min_start,
                        "windowEnd": max_end,
                        "runStatus": "succeeded" if is_last else "partial",
                        "evidence": ev_payload,
                        "observations": sub_obs,
                        "coverage": {
                            "status": cov_status,
                            "reconciliationStatus": "partial" if cov_status == "partial" else "matched",
                            "freshnessAt": f"{max_end}T00:00:00Z",
                        },
                    }
                    if num_sub > 1:
                        env_entry["cursor"] = f"chunk-{sub_idx + 1}-of-{num_sub}"
                    envelopes.append(env_entry)
            return envelopes

        # Single-tenant multi-group or 501..1000 batches commit atomically in ONE pod transaction (#11)
        if needs_multi_or_large and can_use_atomic:
            tenant_id = next(iter(tenants))
            self.ensure_definitions(tenant_id)
            atomic_groups = _build_atomic_group_envelopes(groups, max_obs_per_envelope=self.config.max_atomic_observations)
            try:
                status, body = self._request_json(
                    "POST",
                    "/api/measurement/ingest-atomic",
                    payload={"tenantId": tenant_id, "groups": atomic_groups},
                )
            except Exception as exc:
                if not getattr(exc, "_orrery_definitive_reject", False):
                    exc._orrery_ambiguous_publish = True  # type: ignore[attr-defined]
                raise
            return _parse_publish_counts(status, body, context="Atomic ingest")

        # Large single-tenant imports (1,001..20,000 observations): stage invisibly then commit atomically (#11)
        if needs_multi_or_large and allow_multi_group and can_use_staged_atomic:
            tenant_id = next(iter(tenants))
            self.ensure_definitions(tenant_id)
            # Staged chunks support up to 1,000 observations and 1,000 groups per chunk (matching /imports/stage).
            stage_chunk_limit = min(self.config.max_atomic_observations, MAX_POD_ATOMIC_OBSERVATIONS)
            stage_byte_limit = 1_000_000
            import_id = f"imp_{uuid.uuid4().hex[:24]}"

            def _encoded_bytes(obj: Any) -> int:
                return max(
                    len(json.dumps(obj, separators=(",", ":"), ensure_ascii=True).encode("utf-8")),
                    len(json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")),
                )

            def _stage_payload_bytes(chunk_groups: list[dict[str, Any]], chunk_idx: int) -> int:
                return _encoded_bytes({
                    "tenantId": tenant_id,
                    "importId": import_id,
                    "chunkIndex": chunk_idx,
                    "groups": chunk_groups,
                })

            envelopes = _build_atomic_group_envelopes(groups, max_obs_per_envelope=stage_chunk_limit)
            # Exact greedy byte-bounded splitting: guarantees EVERY final staged HTTP payload <= 1,000,000 bytes
            # even with wildly uneven observation sizes and full request/envelope overhead!
            bounded_envelopes: list[dict[str, Any]] = []
            for env_item in envelopes:
                if _stage_payload_bytes([env_item], MAX_POD_STAGED_CHUNKS - 1) <= stage_byte_limit:
                    bounded_envelopes.append(env_item)
                    continue
                obs_all = env_item["observations"]
                sub_slices: list[list[dict[str, Any]]] = []
                cur_slice: list[dict[str, Any]] = []
                base_cursor = env_item.get("cursor", "chunk")
                for obs_row in obs_all:
                    candidate_slice = cur_slice + [obs_row]
                    candidate_env = {
                        **env_item,
                        "observations": candidate_slice,
                        "runStatus": "partial",
                        "coverage": {**env_item["coverage"], "status": "partial", "reconciliationStatus": "partial"},
                        "cursor": f"{base_cursor}-part-{len(sub_slices) + 1}",
                    }
                    if _stage_payload_bytes([candidate_env], MAX_POD_STAGED_CHUNKS - 1) > stage_byte_limit:
                        if not cur_slice:
                            raise ValueError(
                                f"Single observation envelope exceeds {stage_byte_limit}-byte staged chunk limit"
                            )
                        sub_slices.append(cur_slice)
                        cur_slice = [obs_row]
                        single_env = {
                            **env_item,
                            "observations": cur_slice,
                            "runStatus": "partial",
                            "coverage": {**env_item["coverage"], "status": "partial", "reconciliationStatus": "partial"},
                            "cursor": f"{base_cursor}-part-{len(sub_slices) + 1}",
                        }
                        if _stage_payload_bytes([single_env], MAX_POD_STAGED_CHUNKS - 1) > stage_byte_limit:
                            raise ValueError(
                                f"Single observation envelope exceeds {stage_byte_limit}-byte staged chunk limit"
                            )
                    else:
                        cur_slice = candidate_slice
                if cur_slice:
                    sub_slices.append(cur_slice)
                for s_idx, sub_slice in enumerate(sub_slices):
                    is_last_slice = s_idx == len(sub_slices) - 1
                    cov_copy = dict(env_item["coverage"])
                    if not is_last_slice:
                        cov_copy["status"] = "partial"
                        cov_copy["reconciliationStatus"] = "partial"
                    bounded_envelopes.append({
                        **env_item,
                        "observations": sub_slice,
                        "runStatus": env_item["runStatus"] if is_last_slice else "partial",
                        "coverage": cov_copy,
                        "cursor": f"{base_cursor}-part-{s_idx + 1}",
                    })

            chunks: list[list[dict[str, Any]]] = []
            cur_chunk: list[dict[str, Any]] = []
            cur_obs = 0
            for env_item in bounded_envelopes:
                env_len = len(env_item["observations"])
                next_idx = len(chunks)
                if cur_chunk and (
                    cur_obs + env_len > stage_chunk_limit
                    or len(cur_chunk) >= stage_chunk_limit
                    or _stage_payload_bytes(cur_chunk + [env_item], next_idx) > stage_byte_limit
                ):
                    chunks.append(cur_chunk)
                    cur_chunk = []
                    cur_obs = 0
                cur_chunk.append(env_item)
                cur_obs += env_len
            if cur_chunk:
                chunks.append(cur_chunk)

            # Fail closed BEFORE staging chunk 0 if plan exceeds pod limits; NEVER silently downgrade to sequential writes!
            if len(chunks) > MAX_POD_STAGED_CHUNKS:
                raise ValueError(
                    f"Atomic staged import requires {len(chunks)} chunks, exceeding pod limit of "
                    f"{MAX_POD_STAGED_CHUNKS} chunks; split the import rather than downgrading to non-atomic writes"
                )
            for chunk_idx, chunk_groups in enumerate(chunks):
                payload_bytes = _stage_payload_bytes(chunk_groups, chunk_idx)
                if payload_bytes > stage_byte_limit:
                    raise ValueError(
                        f"Staged import chunk {chunk_idx} size ({payload_bytes} bytes) exceeds {stage_byte_limit}-byte limit"
                    )

            try:
                for chunk_idx, chunk_groups in enumerate(chunks):
                    st_status, _ = self._request_json(
                        "POST",
                        "/api/measurement/imports/stage",
                        payload={
                            "tenantId": tenant_id,
                            "importId": import_id,
                            "chunkIndex": chunk_idx,
                            "groups": chunk_groups,
                        },
                    )
                    if st_status not in (200, 201):
                        raise MeasurementUnavailableError(f"Failed to stage import chunk {chunk_idx} (HTTP {st_status})")
            except Exception:
                # Staging never writes to ms_observations; best-effort discard staged chunks and roll back cleanly!
                try:
                    self._request_json(
                        "POST",
                        f"/api/measurement/imports/{urllib.parse.quote(import_id, safe='')}/abort",
                        payload={"tenantId": tenant_id},
                    )
                except Exception:
                    pass
                raise

            try:
                c_status, c_body = self._request_json(
                    "POST",
                    f"/api/measurement/imports/{urllib.parse.quote(import_id, safe='')}/commit",
                    payload={"tenantId": tenant_id, "expectedChunks": len(chunks)},
                )
            except Exception as exc:
                if isinstance(exc, ValueError) and getattr(exc, "_orrery_definitive_reject", False):
                    # Pod rolled back the atomic commit on 400/409; best-effort discard staged chunks
                    try:
                        self._request_json(
                            "POST",
                            f"/api/measurement/imports/{urllib.parse.quote(import_id, safe='')}/abort",
                            payload={"tenantId": tenant_id},
                        )
                    except Exception:
                        pass
                elif not getattr(exc, "_orrery_definitive_reject", False):
                    exc._orrery_ambiguous_publish = True  # type: ignore[attr-defined]
                raise
            return _parse_publish_counts(c_status, c_body, context="Staged import commit")

        # Exhaustive preflight conflict check for multi-group or multi-chunk fallback operations BEFORE any write.
        needs_preflight = len(groups) > 1 or any(len(v) > self.config.batch_size for _k, v in groups)
        if needs_preflight:
            self._preflight_conflict_check(groups, source_meta=source_meta, legacy_context=legacy_context)

        total_inserted = 0
        total_duplicates = 0
        ingest_attempted = False

        try:
            for (domain, source_name, evidence_ref), items in groups:
                mapping = self.ensure_resource(domain)
                self.ensure_definitions(mapping.tenant_id)

                min_start = min(r[4] for r in items)
                max_end = max(r[5] for r in items)
                distinct_rids = sorted({r[6] for r in items})
                run_label = distinct_rids[0] if len(distinct_rids) == 1 else (
                    "batch-" + hashlib.sha256("|".join(distinct_rids).encode("utf-8")).hexdigest()[:24]
                )
                pod_rid, run_idem = _pod_run_identity(
                    tenant_id=mapping.tenant_id,
                    resource_id=mapping.resource_id,
                    source_name=source_name,
                    run_label=run_label,
                    window_start=min_start,
                    window_end=max_end,
                )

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

                ev_base = self._resolve_evidence_handle(
                    evidence_ref,
                    mapping=mapping,
                    source_meta=source_meta,
                )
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
                    cov_status = _coverage_status_for_items(observations, is_last=is_last)
                    prior_ingest_attempted = ingest_attempted
                    ingest_attempted = True
                    try:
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
                                    "reconciliationStatus": "partial" if cov_status == "partial" else "matched",
                                    "freshnessAt": f"{max_end}T00:00:00Z",
                                },
                            },
                        )
                    except Exception as exc:
                        if isinstance(exc, ValueError) and getattr(exc, "_orrery_definitive_reject", False):
                            if prior_ingest_attempted:
                                exc._orrery_partial_publish = True  # type: ignore[attr-defined]
                                try:
                                    self._request_json(
                                        "POST",
                                        f"/api/measurement/runs/{urllib.parse.quote(pod_rid, safe='')}/attempts",
                                        payload={
                                            "tenantId": mapping.tenant_id,
                                            "status": "failed",
                                            "cursor": f"chunk-{chunk_idx + 1}-of-{num_chunks}",
                                            "errorClass": "conflict_abort",
                                        },
                                    )
                                except Exception:
                                    pass
                        elif not getattr(exc, "_orrery_definitive_reject", False):
                            exc._orrery_ambiguous_publish = True  # type: ignore[attr-defined]
                        raise
                    counts = _parse_publish_counts(status, body, context="Ingest")
                    total_inserted += counts["inserted"]
                    total_duplicates += counts["duplicates"]
        except Exception as exc:
            # Once ANY ingest call has been attempted in this operation, preserve staged local
            # evidence bytes regardless of which subsequent group/run/resource step fails!
            if ingest_attempted and not isinstance(exc, ValueError):
                exc._orrery_ambiguous_publish = True  # type: ignore[attr-defined]
            elif ingest_attempted and not getattr(exc, "_orrery_partial_publish", False):
                # For a single-call atomic 409/400 on the very first ingest call, the pod rolled back atomically.
                # Only mark partial when an earlier ingest already succeeded (total_inserted > 0 or total_duplicates > 0).
                if total_inserted > 0 or total_duplicates > 0:
                    exc._orrery_partial_publish = True  # type: ignore[attr-defined]
            raise

        return {"inserted": total_inserted, "duplicates": total_duplicates}

    def query_coverage(
        self,
        tenant_id: str,
        resource_id: str | None = None,
        *,
        _verify: bool = True,
    ) -> list[dict[str, Any]]:
        if _verify:
            self.verify_version()
        tid = tenant_id.strip()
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

    def query_events_resources(self, tenant_id: str, *, _verify: bool = True) -> set[str]:
        if _verify:
            self.verify_version()
        tid = tenant_id.strip()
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
        window_start: str | None = None,
        window_end: str | None = None,
        _verify: bool = True,
    ) -> dict[str, Any]:
        if _verify:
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
                    "windowStart": window_start,
                    "windowEnd": window_end,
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

    def query_evidence_metadata(
        self,
        evidence_id: str,
        tenant_id: str,
        *,
        _verify: bool = True,
        token_override: str | None = None,
    ) -> dict[str, Any] | None:
        if _verify:
            self.verify_version()
        tid = tenant_id.strip()
        status, body = self._request_json(
            "GET",
            f"/api/measurement/evidence/{urllib.parse.quote(evidence_id, safe='')}",
            query={"tenantId": tid},
            token_override=token_override,
        )
        if status == 404:
            return None
        if status != 200 or not isinstance(body, dict):
            raise MeasurementUnavailableError(f"Evidence metadata query failed (HTTP {status})")
        return body

    def authorize_evidence_download(
        self,
        *,
        evidence_id: str,
        tenant_id: str,
        resource_id: str,
        expected_sha256: str,
    ) -> dict[str, Any]:
        """Enforce narrower raw-evidence download authorization distinct from aggregate reads.

        Requires:
        1. Explicit per-resource `rawEvidenceAllowed: true` in ORRERY_MEASUREMENT_RESOURCE_MAP,
        2. A dedicated `ORRERY_MEASUREMENT_RAW_EVIDENCE_TOKEN` distinct from the aggregate token,
        3. Pod-side authoritative `evidence:read` capability check via `/api/measurement/evidence/:id/authorize`
           verifying `(tenant_id, resource_id)` ownership and exact `sha256`.
        """
        mapping = self.config.resolve_by_target(tenant_id, resource_id)
        if mapping is None or not mapping.raw_evidence_allowed:
            raise MeasurementPodAuthError("Raw evidence download is not granted for this resource")
        if not self.config.raw_evidence_token:
            raise MeasurementPodAuthError(
                "Raw evidence download requires a dedicated ORRERY_MEASUREMENT_RAW_EVIDENCE_TOKEN"
            )
        if hmac.compare_digest(self.config.raw_evidence_token.strip(), self.config.bearer_token.strip()):
            raise MeasurementPodAuthError(
                "ORRERY_MEASUREMENT_RAW_EVIDENCE_TOKEN must be distinct from ORRERY_MEASUREMENT_POD_TOKEN"
            )
        self.verify_version()
        tid = tenant_id.strip()
        status, meta = self._request_json(
            "GET",
            f"/api/measurement/evidence/{urllib.parse.quote(evidence_id, safe='')}/authorize",
            query={"tenantId": tid},
            token_override=self.config.raw_evidence_token,
        )
        if status == 404 or not isinstance(meta, dict):
            raise MeasurementPodAuthError("Evidence download capability not granted or handle not found")
        if status != 200:
            raise MeasurementUnavailableError(f"Evidence authorization check failed (HTTP {status})")
        if (
            meta.get("tenantId") != tenant_id
            or meta.get("resourceId") != resource_id
            or str(meta.get("sha256") or "").lower() != expected_sha256.lower()
        ):
            raise MeasurementPodAuthError("Evidence ownership or digest mismatch")
        return meta

    def read_observations(
        self,
        declared_domains: set[str],
    ) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]], set[str]]:
        """Fetch observations + exact-window coverage across all mapped tenants/resources.

        Supports both tenant-wildcard readers and strictly resource-scoped readers (falling back
        to per-resource queries whenever tenant-wide discovery returns 403).
        """
        self.verify_version()
        reverse_map = self.config.reverse_lookup_map()
        coverage_by_domain: dict[str, list[dict[str, Any]]] = {}
        measured_pairs: set[tuple[str, str]] = set()

        for tid in self.config.all_tenants():
            tenant_mappings = [(dom, m) for dom, m in self.config.resource_map.items() if m.tenant_id == tid]
            try:
                cov_items = self.query_coverage(tid, _verify=False)
                for item in cov_items:
                    rid = str(item.get("resourceId") or "")
                    dom = reverse_map.get((tid, rid))
                    if dom is not None:
                        measured_pairs.add((tid, rid))
                        coverage_by_domain.setdefault(dom, []).append(item)
                for rid in self.query_events_resources(tid, _verify=False):
                    if (tid, rid) in reverse_map:
                        measured_pairs.add((tid, rid))
            except MeasurementPodAuthError:
                # Resource-scoped credentials cannot run wildcard tenant discovery: query each mapped resource explicitly.
                any_authorized = False
                last_err: MeasurementPodAuthError | None = None
                for dom, m in tenant_mappings:
                    try:
                        cov_items = self.query_coverage(tid, m.resource_id, _verify=False)
                        any_authorized = True
                        if cov_items:
                            coverage_by_domain.setdefault(dom, []).extend(cov_items)
                        measured_pairs.add((tid, m.resource_id))
                    except MeasurementPodAuthError as exc:
                        last_err = exc
                if not any_authorized and last_err is not None:
                    raise last_err

        domains_to_query = {reverse_map[pair] for pair in measured_pairs if pair in reverse_map}
        all_rows: list[dict[str, Any]] = []

        for domain in sorted(domains_to_query):
            cov_list = coverage_by_domain.get(domain, [])
            cov_by_window: dict[tuple[str, str, str], dict[str, Any]] = {}
            for c in cov_list:
                src = str(c.get("source") or "")
                cov_by_window[(src, str(c.get("windowStart") or ""), str(c.get("windowEnd") or ""))] = c

            # Scheduled collectors store a row per page and query each day under their own definitions. Those belong to
            # the search summary; paging through them here never finishes for a large site and overloads the pod.
            if cov_list and all(c.get("source") in COLLECTOR_SOURCES for c in cov_list):
                continue
            for metric_id, definition in sorted(ORRERY_METRIC_DEFINITIONS.items()):
                # Coverage gives the exact dates of each import, so the pod need not scan newer collector rows.
                own = [c for c in cov_list if c.get("source") == infer_source_name(metric_id) and c.get("windowStart") and c.get("windowEnd")]
                res = self.query_series(
                    domain,
                    metric_id,
                    definition_version=definition["version"],
                    window_start=min((str(c["windowStart"]) for c in own), default=None),
                    window_end=max((str(c["windowEnd"]) for c in own), default=None),
                    _verify=False,
                )
                for pt in res["points"]:
                    all_rows.append(
                        observation_to_receipt_row(
                            pt,
                            domain=domain,
                            comparable=res["comparable"],
                            incompatibility_reason=res["incompatibilityReason"],
                            coverage_lookup=cov_by_window,
                        )
                    )

        all_rows.sort(
            key=lambda r: (r["end_date"], r["start_date"], int(r.get("_record_seq") or 0), r["run_id"], r["scope"], r["method"]),
            reverse=True,
        )
        all_domains = (set(declared_domains) | set(self.config.resource_map.keys()) | domains_to_query)
        return all_rows, coverage_by_domain, all_domains

    def query_collector_status(
        self,
        tenant_id: str,
        resource_id: str | None = None,
        *,
        _verify: bool = True,
    ) -> list[dict[str, Any]]:
        """Query read-only scheduled collector freshness/status from measurement-pod (zero secrets)."""
        if _verify:
            self.verify_version()
        expected_tid = tenant_id.strip()
        expected_rid = resource_id.strip() if resource_id else None
        query: dict[str, Any] = {"tenantId": expected_tid}
        if expected_rid:
            query["resourceId"] = expected_rid
        status, body = self._request_json("GET", "/api/measurement/collectors/status", query=query)
        if status != 200 or not isinstance(body, dict) or not isinstance(body.get("items"), list):
            raise MeasurementUnavailableError(f"Collector status query failed (HTTP {status})")
        items: list[dict[str, Any]] = []
        for raw in body["items"]:
            clean = _sanitize_collector_item(
                raw,
                expected_tenant_id=expected_tid,
                expected_resource_id=expected_rid,
            )
            if clean is not None:
                items.append(clean)
        return items

    def read_collector_matrix(self, declared_domains: set[str]) -> dict[str, Any]:
        """Build a read-only Site x Account Profile x Connector matrix from measurement-pod."""
        self.verify_version()
        reverse_map = self.config.reverse_lookup_map()
        by_domain_connector: dict[tuple[str, str], dict[str, Any]] = {}

        for tid in self.config.all_tenants():
            tenant_mappings = [(dom, m) for dom, m in self.config.resource_map.items() if m.tenant_id == tid]
            try:
                items = self.query_collector_status(tid, _verify=False)
            except MeasurementPodAuthError as wildcard_err:
                items = []
                any_authorized = False
                last_err: MeasurementPodAuthError = wildcard_err
                for _dom, m in tenant_mappings:
                    try:
                        scoped_items = self.query_collector_status(tid, m.resource_id, _verify=False)
                        items.extend(scoped_items)
                        any_authorized = True
                    except MeasurementPodAuthError as exc:
                        last_err = exc
                if not any_authorized:
                    raise last_err

            for item in items:
                item_tid = item.get("tenantId")
                rid = item.get("resourceId")
                connector = item.get("connector")
                if item_tid != tid or not isinstance(rid, str):
                    continue
                dom = reverse_map.get((tid, rid))
                if dom is not None and connector in _COLLECTOR_VALID_CONNECTORS:
                    by_domain_connector[(dom, connector)] = item

        all_domains = sorted(set(declared_domains) | set(self.config.resource_map.keys()))
        sites: list[dict[str, Any]] = []
        account_agg: dict[tuple[str, str], dict[str, Any]] = {}
        state_counts = {
            "fresh": 0,
            "stale": 0,
            "failing": 0,
            "blocked": 0,
            "never_collected": 0,
            "disabled": 0,
        }
        gsc_schedules = 0
        bing_schedules = 0
        unscheduled_sites = 0

        for dom in all_domains:
            mapping = self.config.resource_map.get(dom)
            gsc_item = by_domain_connector.get((dom, "gsc"))
            bing_item = by_domain_connector.get((dom, "bing_webmaster"))
            if gsc_item is None and bing_item is None:
                unscheduled_sites += 1
            if gsc_item is not None:
                gsc_schedules += 1
            if bing_item is not None:
                bing_schedules += 1

            for item in (gsc_item, bing_item):
                if item is None:
                    continue
                fstate = str(item.get("freshnessState") or "never_collected")
                if fstate in state_counts:
                    state_counts[fstate] += 1
                ref = str(item.get("credentialRef") or "")
                conn = str(item.get("connector") or "")
                akey = (ref, conn)
                acct = account_agg.setdefault(
                    akey,
                    {
                        "credential_ref": ref,
                        "connector": conn,
                        "sites_count": 0,
                        "fresh_count": 0,
                        "stale_count": 0,
                        "failing_count": 0,
                        "blocked_count": 0,
                        "configured": True,
                        "authorized": True,
                        "domains": [],
                    },
                )
                acct["sites_count"] += 1
                acct["domains"].append(dom)
                if fstate == "fresh":
                    acct["fresh_count"] += 1
                elif fstate == "stale":
                    acct["stale_count"] += 1
                elif fstate == "failing":
                    acct["failing_count"] += 1
                elif fstate == "blocked":
                    acct["blocked_count"] += 1
                if not bool(item.get("credentialConfigured", False)):
                    acct["configured"] = False
                if not bool(item.get("credentialScopeAuthorized", False)):
                    acct["authorized"] = False

            sites.append(
                {
                    "domain": dom,
                    "resource_id": mapping.resource_id if mapping is not None else None,
                    "tenant_id": mapping.tenant_id if mapping is not None else None,
                    "gsc": gsc_item,
                    "bing": bing_item,
                }
            )

        accounts = sorted(account_agg.values(), key=lambda a: (a["credential_ref"], a["connector"]))
        return {
            "authority": "pod",
            "available": True,
            "api_version": self.api_version,
            "sites": sites,
            "accounts": accounts,
            "summary": {
                "total_sites": len(sites),
                "total_schedules": gsc_schedules + bing_schedules,
                "gsc_schedules": gsc_schedules,
                "bing_schedules": bing_schedules,
                "fresh": state_counts["fresh"],
                "stale": state_counts["stale"],
                "failing": state_counts["failing"],
                "blocked": state_counts["blocked"],
                "never_collected": state_counts["never_collected"],
                "disabled": state_counts["disabled"],
                "unscheduled_sites": unscheduled_sites,
            },
        }

    def _query_search(self, view: str, query: dict[str, Any]) -> dict[str, Any]:
        status, body = self._request_json("GET", f"/api/measurement/search/{view}", query=query)
        if status == 404:
            raise MeasurementUnavailableError("This measurement pod version does not provide search summaries yet")
        if status != 200 or not isinstance(body, dict) or body.get("tenantId") != query["tenantId"]:
            raise MeasurementUnavailableError(f"Search {view} query failed (HTTP {status})")
        return body

    def read_search_summary(self, declared_domains: set[str]) -> dict[str, Any]:
        """Search Console totals for every declared property, including those with nothing collected."""
        self.verify_version()
        reverse_map = self.config.reverse_lookup_map()
        by_domain: dict[str, dict[str, Any]] = {}
        unmapped: list[str] = []
        period: dict[str, Any] | None = None
        for tid in self.config.all_tenants():
            # Later tenants reuse the first period so one table never mixes date ranges.
            body = self._query_search("summary", {"tenantId": tid, "windowEnd": period["end"] if period else None})
            returned = _search_period(body.get("period"))
            if period is not None and returned != period:
                raise MeasurementUnavailableError("Search summaries returned different periods")
            period = returned
            for raw in body.get("sites") or []:
                rid = raw.get("resourceId") if isinstance(raw, dict) else None
                if not isinstance(rid, str):
                    continue
                site = _search_property(raw, period)
                domain = reverse_map.get((tid, rid))
                if domain is not None:
                    by_domain[domain] = site
                elif site["current"] is not None:
                    unmapped.append(rid[:128])
        empty = {"collected_days": {"current": None, "previous": None}, "current": None, "previous": None}
        sites = [
            {"domain": domain, "mapped": domain in self.config.resource_map, **by_domain.get(domain, empty)}
            for domain in sorted(set(declared_domains) | set(self.config.resource_map))
        ]
        sites.sort(key=lambda s: (-(s["current"]["clicks"] if s["current"] else -1), -(s["current"]["impressions"] if s["current"] else -1)))
        return {"available": True, "period": period, "sites": sites, "unmapped": sorted(unmapped)}

    def read_search_site(self, domain: str, end: str | None = None) -> dict[str, Any]:
        """One property's daily trend, pages and queries. Kept briefly: a large property is a costly pod read."""
        key = (domain, end)
        with self._search_lock:  # Also makes simultaneous requests for one property share a single read.
            kept = self._search_sites.get(key)
            if kept is not None and time.monotonic() - kept[0] < SEARCH_SITE_KEEP_SECONDS:
                return kept[1]
            result = self._load_search_site(domain, end)
            if len(self._search_sites) >= 100:
                self._search_sites.clear()
            self._search_sites[key] = (time.monotonic(), result)
            return result

    def _load_search_site(self, domain: str, end: str | None) -> dict[str, Any]:
        if end is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", end):
            raise ValueError("end must be a date")
        self.verify_version()
        mapping = self.config.resolve_resource(domain)
        scope = {"tenantId": mapping.tenant_id, "resourceId": mapping.resource_id}
        summary = self._query_search("summary", {**scope, "windowEnd": end})
        period = _search_period(summary.get("period"))
        if end is not None and period is not None and period["end"] != end:
            raise MeasurementUnavailableError("Search summary returned a different period")
        site = next(
            (s for s in summary.get("sites") or [] if isinstance(s, dict) and s.get("resourceId") == mapping.resource_id), {}
        )
        result = {
            "available": True,
            "domain": domain,
            "period": period,
            **_search_property(site, period),
            "truncated_days": {"current": None, "previous": None},
            "daily": [
                {"date": d["date"], "clicks": d["clicks"], "impressions": d["impressions"]}
                for d in site.get("daily") or []
                if isinstance(d, dict) and isinstance(d.get("date"), str) and _search_totals({**d, "position": 0}) is not None
            ],
            "pages": {"withheld_rows": None, "rows": []},
            "queries": {"withheld_rows": None, "rows": []},
            "striking_distance": classify_striking_distance([]),
            "hub_groups": [],
        }
        if period is None:
            return result
        body = self._query_search("breakdown", {**scope, "windowEnd": period["end"], "days": period["days"], "limit": 200})
        if body.get("resourceId") != mapping.resource_id or _search_period(body.get("period")) != period:
            raise MeasurementUnavailableError("Search breakdown returned a different property or period")
        result["truncated_days"] = _day_counts(body.get("truncatedDays"))
        comparable = result["previous"] is not None and result["truncated_days"] == {"current": 0, "previous": 0}
        for view, by, related in (("pages", "page", "topQuery"), ("queries", "query", "topPage")):
            part = body.get(view)
            if not isinstance(part, dict) or not isinstance(part.get("rows"), list):
                raise MeasurementUnavailableError("Search breakdown returned an unexpected response")
            rows = []
            for raw in part["rows"]:
                current = _search_totals(raw.get("current")) if isinstance(raw, dict) else None
                if current is None or not isinstance(raw.get(by), str):
                    continue
                rows.append({
                    "label": raw[by][:2048],
                    "related": raw[related][:2048] if isinstance(raw.get(related), str) else None,
                    "current": current,
                    "previous": _search_totals(raw.get("previous")) if comparable else None,
                    "missed_clicks": missed_clicks(current),
                })
            rows.sort(key=lambda r: (-(r["missed_clicks"] if r["missed_clicks"] is not None else -1), -r["current"]["impressions"]))
            result[view] = {"withheld_rows": part["withheldRows"] if type(part.get("withheldRows")) is int else None, "rows": rows}
        result["striking_distance"] = classify_striking_distance(result["queries"]["rows"])
        result["hub_groups"] = group_pages_by_hub(result["pages"]["rows"])
        return result
