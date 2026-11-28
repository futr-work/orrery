"""Server-side zero-secret client for the shared Accounts Pod HTTP contract.

Browser code never receives pod credentials, vault tokens, or raw backend config.
All TLS enforcement, redirect blocking, timeouts, response-size bounds, tenant
pinning, and strict scalar-only projection are enforced fail-closed server-side.
"""
from __future__ import annotations

from dataclasses import dataclass
import http.client
import json
import math
import os
import re
import socket
from typing import Any
import urllib.error
import urllib.parse
import urllib.request


DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_MAX_RESPONSE_BYTES = 4 * 1024 * 1024
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._:@/-]{1,160}$")
_VALID_VAULT_DRIVERS = frozenset({
    "infisical",
    "onepassword_connect",
    "onepassword_cli",
    "lastpass",
    "bitwarden",
    "aws_sm",
    "gcp_sm",
    "cf_secret",
    "oauth_broker",
})
_VALID_BACKEND_STATUSES = frozenset({"active", "degraded", "disabled"})
_VALID_CONNECTION_STATUSES = frozenset({"healthy", "needs_auth", "expired", "revoked", "unconfigured"})
_VALID_DISCOVERY_STATES = frozenset({"verified", "missing_grant", "overlap_conflict", "stale", "manual"})


class AccountsPodError(RuntimeError):
    """Base error for Accounts Pod integration."""


class AccountsPodConfigError(AccountsPodError):
    """Invalid or unsafe Accounts Pod configuration."""


class AccountsPodUnavailableError(AccountsPodError):
    """Accounts Pod is unreachable or returned an invalid response."""


class AccountsPodAuthError(AccountsPodError):
    """Accounts Pod rejected caller credentials or scope."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"redirect blocked ({code})", headers, fp)


def _validate_base_url(raw_url: str, *, allow_loopback_http: bool = False) -> str:
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise AccountsPodConfigError("ORRERY_ACCOUNTS_POD_URL must be a non-empty HTTPS URL")
    candidate = raw_url.strip()
    parsed = urllib.parse.urlsplit(candidate)
    is_loopback = parsed.hostname in _LOOPBACK_HOSTS
    if parsed.scheme != "https" and not (allow_loopback_http and parsed.scheme == "http" and is_loopback):
        raise AccountsPodConfigError("ORRERY_ACCOUNTS_POD_URL must use https://")
    if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise AccountsPodConfigError("ORRERY_ACCOUNTS_POD_URL must not contain credentials, query, or fragment")
    return candidate.rstrip("/")


def _clean_scalar_str(value: Any, max_len: int = 256) -> str | None:
    if not isinstance(value, str):
        return None
    s = value.replace("\x00", "").strip()
    if not s:
        return None
    return s[:max_len]


def _sanitize_binding_summary(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    canonical = raw.get("canonical")
    count = raw.get("count")
    has_overlap = raw.get("hasOverlap")
    out: dict[str, Any] = {
        "count": count if type(count) is int and count >= 0 else 0,
        "has_overlap": bool(has_overlap) if type(has_overlap) is bool else False,
        "canonical": None,
    }
    if isinstance(canonical, dict):
        conn_status = canonical.get("connectionStatus")
        disc_state = canonical.get("discoveryState")
        vault_driver = canonical.get("vaultDriver")
        out["canonical"] = {
            "account_id": _clean_scalar_str(canonical.get("accountId"), 160),
            "account_label": _clean_scalar_str(canonical.get("accountLabel"), 200),
            "owner_email": _clean_scalar_str(canonical.get("ownerEmail"), 200),
            "external_resource_id": _clean_scalar_str(canonical.get("externalResourceId"), 256),
            "connection_id": _clean_scalar_str(canonical.get("connectionId"), 160),
            "vault_backend_id": _clean_scalar_str(canonical.get("vaultBackendId"), 120),
            "vault_driver": vault_driver if isinstance(vault_driver, str) and vault_driver in _VALID_VAULT_DRIVERS else None,
            "vault_uri": _clean_scalar_str(canonical.get("vaultUri"), 256),
            "connection_status": conn_status if isinstance(conn_status, str) and conn_status in _VALID_CONNECTION_STATUSES else None,
            "discovery_state": disc_state if isinstance(disc_state, str) and disc_state in _VALID_DISCOVERY_STATES else None,
        }
    return out


@dataclass(frozen=True)
class AccountsPodConfig:
    base_url: str
    token: str
    tenant_id: str = "orrery"
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES
    allow_loopback_http: bool = False

    def __post_init__(self) -> None:
        normalized_url = _validate_base_url(self.base_url, allow_loopback_http=bool(self.allow_loopback_http))
        object.__setattr__(self, "base_url", normalized_url)
        if not isinstance(self.token, str) or not self.token.strip():
            raise AccountsPodConfigError("ORRERY_ACCOUNTS_POD_TOKEN must be a non-empty string")
        object.__setattr__(self, "token", self.token.strip())
        if not isinstance(self.tenant_id, str) or not self.tenant_id.strip() or not _SAFE_ID_RE.fullmatch(self.tenant_id.strip()):
            raise AccountsPodConfigError("ORRERY_ACCOUNTS_TENANT_ID must be a safe non-empty identifier")
        object.__setattr__(self, "tenant_id", self.tenant_id.strip())
        if type(self.timeout_seconds) not in (int, float) or not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise AccountsPodConfigError("timeout_seconds must be a positive finite number")
        if type(self.max_response_bytes) is not int or self.max_response_bytes <= 0:
            raise AccountsPodConfigError("max_response_bytes must be a positive integer")

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "AccountsPodConfig | None":
        src = os.environ if env is None else env
        raw_url = (src.get("ORRERY_ACCOUNTS_POD_URL") or "").strip()
        raw_token = (src.get("ORRERY_ACCOUNTS_POD_TOKEN") or "").strip()
        if not raw_url and not raw_token:
            return None
        if not raw_url or not raw_token:
            raise AccountsPodConfigError(
                "Both ORRERY_ACCOUNTS_POD_URL and ORRERY_ACCOUNTS_POD_TOKEN must be set together"
            )
        allow_loopback = (src.get("ORRERY_ACCOUNTS_ALLOW_LOOPBACK") or "").strip() == "1"
        base_url = _validate_base_url(raw_url, allow_loopback_http=allow_loopback)
        tenant_id = (src.get("ORRERY_ACCOUNTS_TENANT_ID") or "orrery").strip()
        if not tenant_id or not _SAFE_ID_RE.fullmatch(tenant_id):
            raise AccountsPodConfigError("ORRERY_ACCOUNTS_TENANT_ID must be a safe non-empty identifier")
        return cls(
            base_url=base_url,
            token=raw_token,
            tenant_id=tenant_id,
            allow_loopback_http=allow_loopback,
        )


class AccountsPodClient:
    """Read-only server-side client for accounts-pod."""

    def __init__(self, config: AccountsPodConfig):
        self.config = config
        self._opener = urllib.request.build_opener(_NoRedirectHandler())

    def _get_json(self, path: str, query: dict[str, str]) -> dict[str, Any]:
        qs = urllib.parse.urlencode(query)
        url = f"{self.config.base_url}{path}?{qs}"
        req = urllib.request.Request(
            url,
            method="GET",
            headers={
                "Authorization": f"Bearer {self.config.token}",
                "Accept": "application/json",
                "User-Agent": "Orrery-AccountsPodClient/1.0",
            },
        )
        try:
            with self._opener.open(req, timeout=self.config.timeout_seconds) as resp:
                raw = resp.read(self.config.max_response_bytes + 1)
                if len(raw) > self.config.max_response_bytes:
                    raise AccountsPodUnavailableError("Accounts Pod response exceeded size limit")
        except urllib.error.HTTPError as exc:
            code = exc.code
            exc.close()
            if code in (401, 403):
                raise AccountsPodAuthError(f"Accounts Pod rejected credentials (HTTP {code})") from None
            if 300 <= code < 400:
                raise AccountsPodUnavailableError(f"Accounts Pod redirect blocked (HTTP {code})") from None
            raise AccountsPodUnavailableError(f"Accounts Pod returned HTTP {code}") from None
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, socket.timeout, OSError):
            raise AccountsPodUnavailableError("Accounts Pod is unavailable") from None

        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise AccountsPodUnavailableError("Accounts Pod returned malformed JSON") from None
        if not isinstance(parsed, dict):
            raise AccountsPodUnavailableError("Accounts Pod returned unexpected payload shape")
        if parsed.get("tenantId") != self.config.tenant_id:
            raise AccountsPodUnavailableError("Accounts Pod tenantId mismatch")
        return parsed

    def read_matrix(self, *, asset_kind: str | None = None) -> dict[str, Any]:
        query: dict[str, str] = {"tenantId": self.config.tenant_id}
        if asset_kind:
            query["assetKind"] = asset_kind
        matrix = self._get_json("/api/accounts/matrix", query)

        ov_query: dict[str, str] = {
            "tenantId": self.config.tenant_id,
            "expectedProviders": "gsc,bing_webmaster",
        }
        if asset_kind:
            ov_query["assetKind"] = asset_kind
        ov_data = self._get_json("/api/accounts/overlaps-and-gaps", ov_query)

        raw_vault_backends = matrix.get("vaultBackends")
        raw_accounts = matrix.get("accounts")
        raw_assets = matrix.get("assets")
        raw_gaps = ov_data.get("gaps")
        raw_overlaps = ov_data.get("overlaps")
        if (
            (raw_vault_backends is not None and not isinstance(raw_vault_backends, list))
            or (raw_accounts is not None and not isinstance(raw_accounts, list))
            or not isinstance(raw_assets, list)
            or (raw_gaps is not None and not isinstance(raw_gaps, list))
            or (raw_overlaps is not None and not isinstance(raw_overlaps, list))
        ):
            raise AccountsPodUnavailableError("Accounts Pod returned malformed collection fields")

        vault_backends: list[dict[str, Any]] = []
        for vb in raw_vault_backends or []:
            if not isinstance(vb, dict):
                continue
            driver = vb.get("driver")
            status = vb.get("status")
            raw_caps = vb.get("capabilities")
            caps = [c for c in raw_caps if isinstance(c, str) and c.strip() and "*" not in c] if isinstance(raw_caps, list) else []
            vault_backends.append({
                "backend_id": _clean_scalar_str(vb.get("backendId"), 120),
                "driver": driver if isinstance(driver, str) and driver in _VALID_VAULT_DRIVERS else None,
                "label": _clean_scalar_str(vb.get("label"), 200),
                "status": status if isinstance(status, str) and status in _VALID_BACKEND_STATUSES else "disabled",
                "capabilities": caps[:16],
            })

        accounts: list[dict[str, Any]] = []
        for acct in raw_accounts or []:
            if not isinstance(acct, dict):
                continue
            accounts.append({
                "account_id": _clean_scalar_str(acct.get("accountId"), 160),
                "provider": _clean_scalar_str(acct.get("provider"), 64),
                "label": _clean_scalar_str(acct.get("label"), 200),
                "owner_principal_id": _clean_scalar_str(acct.get("ownerPrincipalId"), 160),
                "environment": _clean_scalar_str(acct.get("environment"), 64),
                "status": _clean_scalar_str(acct.get("status"), 32),
            })

        gaps_by_asset: dict[str, list[str]] = {}
        gaps: list[dict[str, Any]] = []
        for g in raw_gaps or []:
            if not isinstance(g, dict):
                continue
            aid = _clean_scalar_str(g.get("assetId"), 160)
            raw_missing = g.get("missingProviders")
            missing = [p for p in raw_missing if isinstance(p, str) and p.strip()] if isinstance(raw_missing, list) else []
            if aid:
                gaps_by_asset[aid] = missing
                gaps.append({"asset_id": aid, "missing_providers": missing})

        overlaps: list[dict[str, Any]] = []
        for ov in raw_overlaps or []:
            if not isinstance(ov, dict):
                continue
            aid = _clean_scalar_str(ov.get("assetId"), 160)
            prov = _clean_scalar_str(ov.get("provider"), 64)
            raw_accts = ov.get("accounts")
            accts = [a for a in raw_accts if isinstance(a, str) and a.strip()] if isinstance(raw_accts, list) else []
            if aid and prov:
                overlaps.append({
                    "asset_id": aid,
                    "provider": prov,
                    "accounts": accts,
                    "canonical_account_id": _clean_scalar_str(ov.get("canonicalAccountId"), 160),
                })

        assets: list[dict[str, Any]] = []
        sites_by_domain: dict[str, dict[str, Any]] = {}
        for row in raw_assets:
            if not isinstance(row, dict):
                continue
            asset = row.get("asset")
            by_prov = row.get("bindingsByProvider")
            if not isinstance(asset, dict):
                continue
            asset_id = _clean_scalar_str(asset.get("assetId"), 160)
            canonical_name = _clean_scalar_str(asset.get("canonicalName"), 256)
            asset_kind_val = _clean_scalar_str(asset.get("assetKind"), 64)
            if not asset_id or not canonical_name:
                continue
            providers_proj: dict[str, dict[str, Any]] = {}
            if isinstance(by_prov, dict):
                for prov_key, prov_val in by_prov.items():
                    clean_prov = _clean_scalar_str(prov_key, 64)
                    proj = _sanitize_binding_summary(prov_val)
                    if clean_prov and proj is not None:
                        providers_proj[clean_prov] = proj
            item = {
                "asset_id": asset_id,
                "asset_kind": asset_kind_val,
                "canonical_name": canonical_name,
                "brand_group": _clean_scalar_str(asset.get("brandGroup"), 120),
                "lifecycle_status": _clean_scalar_str(asset.get("lifecycleStatus"), 32),
                "providers": providers_proj,
                "missing_providers": gaps_by_asset.get(asset_id, []),
            }
            assets.append(item)
            if asset_kind_val == "site":
                sites_by_domain[canonical_name.lower()] = item

        raw_summary = matrix.get("summary") if isinstance(matrix.get("summary"), dict) else {}
        return {
            "authority": "accounts-pod",
            "available": True,
            "tenant_id": self.config.tenant_id,
            "vault_backends": vault_backends,
            "accounts": accounts,
            "assets": assets,
            "sites_by_domain": sites_by_domain,
            "overlaps": overlaps,
            "gaps": gaps,
            "summary": {
                "total_assets": raw_summary.get("totalAssets", len(assets)) if type(raw_summary.get("totalAssets")) is int else len(assets),
                "total_accounts": raw_summary.get("totalAccounts", len(accounts)) if type(raw_summary.get("totalAccounts")) is int else len(accounts),
                "total_bindings": raw_summary.get("totalBindings", 0) if type(raw_summary.get("totalBindings")) is int else 0,
                "vault_backends_count": len(vault_backends),
                "active_vault_backends": sum(1 for v in vault_backends if v["status"] == "active"),
                "overlap_count": len(overlaps),
                "gap_count": len(gaps),
                "unbound_assets": raw_summary.get("unboundAssets", 0) if type(raw_summary.get("unboundAssets")) is int else 0,
            },
        }
