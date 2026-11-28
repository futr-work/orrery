"""Tests for Orrery Accounts Pod read-only integration (accounts_pod.py + /api/accounts/matrix)."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from accounts_pod import (
    AccountsPodAuthError,
    AccountsPodClient,
    AccountsPodConfig,
    AccountsPodConfigError,
    AccountsPodUnavailableError,
)
from measurement import MeasurementService
from orrery import Handler, MissionRunner, MissionStore, OrreryHTTPServer, ProcessConfig


class FakeAccountsPod:
    def __init__(
        self,
        *,
        expected_token: str = "acc_orr_test_tok",
        status_code: int = 200,
        tenant_id: str = "orrery",
        redirect_to: str | None = None,
        override_matrix: dict | None = None,
        truncated_chunked: bool = False,
    ):
        self.expected_token = expected_token
        self.status_code = status_code
        self.tenant_id = tenant_id
        self.redirect_to = redirect_to
        self.override_matrix = override_matrix
        self.truncated_chunked = truncated_chunked
        self.requests: list[tuple[str, str]] = []
        parent = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                return

            def do_GET(self):
                auth = self.headers.get("Authorization", "")
                parent.requests.append((self.path, auth))
                if parent.truncated_chunked:
                    self.wfile.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nContent-Type: application/json\r\n\r\n10\r\n{\"tenantId\"")
                    self.wfile.flush()
                    self.close_connection = True
                    return
                if parent.redirect_to:
                    self.send_response(302)
                    self.send_header("Location", parent.redirect_to)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if auth != f"Bearer {parent.expected_token}":
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", "24")
                    self.end_headers()
                    self.wfile.write(b'{"error":"unauthorized"}')
                    return
                if parent.status_code != 200:
                    self.send_response(parent.status_code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", "20")
                    self.end_headers()
                    self.wfile.write(b'{"error":"upstream"}')
                    return

                if self.path.startswith("/api/accounts/matrix"):
                    if parent.override_matrix is not None:
                        body = parent.override_matrix
                    else:
                        body = {
                        "tenantId": parent.tenant_id,
                        "vaultBackends": [
                            {
                                "backendId": "infisical-dev",
                                "driver": "infisical",
                                "label": "Infisical Primary Vault",
                                "status": "active",
                                "capabilities": ["read", "write", "*"],
                                "config": {"projectId": "should-be-stripped", "secretLeak": "never-expose"},
                            },
                            {
                                "backendId": "onepassword-ops",
                                "driver": "onepassword_connect",
                                "label": "1Password Standby",
                                "status": "disabled",
                                "capabilities": ["read"],
                            },
                        ],
                        "accounts": [
                            {
                                "accountId": "acct:bing:huw-quoteotter",
                                "provider": "bing_webmaster",
                                "label": "Bing — huw@quoteotter.com",
                                "ownerPrincipalId": "person:huw",
                                "environment": "prod",
                                "status": "active",
                                "metadata": {"internalNote": "stripped"},
                            }
                        ],
                        "assets": [
                            {
                                "asset": {
                                    "assetId": "site:quoteotter.com",
                                    "assetKind": "site",
                                    "canonicalName": "quoteotter.com",
                                    "brandGroup": "quoteotter",
                                    "lifecycleStatus": "active",
                                },
                                "bindingsByProvider": {
                                    "bing_webmaster": {
                                        "count": 2,
                                        "hasOverlap": True,
                                        "canonical": {
                                            "accountId": "acct:bing:huw-quoteotter",
                                            "accountLabel": "Bing — huw@quoteotter.com",
                                            "ownerEmail": "huw@quoteotter.com",
                                            "externalResourceId": "https://quoteotter.com/",
                                            "connectionId": "conn:bing:huw-quoteotter",
                                            "vaultBackendId": "infisical-dev",
                                            "vaultDriver": "infisical",
                                            "vaultUri": "vault://infisical-dev/measurement-pod/BING_API_KEY_HUW_QUOTEOTTER",
                                            "connectionStatus": "healthy",
                                            "discoveryState": "verified",
                                        },
                                    }
                                },
                            }
                        ],
                        "summary": {
                            "totalAssets": 1,
                            "totalAccounts": 1,
                            "totalBindings": 2,
                            "overlapCount": 1,
                            "unboundAssets": 0,
                        },
                    }
                else:
                    body = {
                        "tenantId": parent.tenant_id,
                        "overlaps": [
                            {
                                "assetId": "site:quoteotter.com",
                                "provider": "bing_webmaster",
                                "accounts": ["acct:bing:huw-quoteotter", "acct:bing:walterhudson462"],
                                "canonicalAccountId": "acct:bing:huw-quoteotter",
                            }
                        ],
                        "gaps": [{"assetId": "site:quoteotter.com", "missingProviders": ["gsc"]}],
                    }
                encoded = json.dumps(body).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class AccountsPodIntegrationTests(unittest.TestCase):
    def test_config_from_env_validation(self):
        self.assertIsNone(AccountsPodConfig.from_env({}))
        with self.assertRaises(AccountsPodConfigError):
            AccountsPodConfig.from_env({"ORRERY_ACCOUNTS_POD_URL": "https://accounts-pod.example"})
        with self.assertRaises(AccountsPodConfigError):
            AccountsPodConfig.from_env({
                "ORRERY_ACCOUNTS_POD_URL": "http://accounts-pod.example",
                "ORRERY_ACCOUNTS_POD_TOKEN": "tok",
            })
        with self.assertRaises(AccountsPodConfigError):
            AccountsPodConfig.from_env({
                "ORRERY_ACCOUNTS_POD_URL": "https://user:pass@accounts-pod.example",
                "ORRERY_ACCOUNTS_POD_TOKEN": "tok",
            })
        cfg = AccountsPodConfig.from_env({
            "ORRERY_ACCOUNTS_POD_URL": "http://127.0.0.1:8792",
            "ORRERY_ACCOUNTS_POD_TOKEN": "tok",
            "ORRERY_ACCOUNTS_ALLOW_LOOPBACK": "1",
            "ORRERY_ACCOUNTS_TENANT_ID": "orrery",
        })
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg.base_url, "http://127.0.0.1:8792")
        # Direct construction also enforces HTTPS fail-closed when allow_loopback_http=False
        with self.assertRaises(AccountsPodConfigError):
            AccountsPodConfig(base_url="http://127.0.0.1:8792", token="tok", allow_loopback_http=False)
        with self.assertRaises(AccountsPodConfigError):
            AccountsPodConfig(base_url="http://accounts-pod.example", token="tok", allow_loopback_http=True)
        with self.assertRaises(AccountsPodConfigError):
            AccountsPodConfig(base_url="https://accounts-pod.example", token="   ")

    def test_client_reads_matrix_strips_config_and_enforces_security(self):
        fake = FakeAccountsPod()
        try:
            client = AccountsPodClient(AccountsPodConfig(base_url=fake.url, token="acc_orr_test_tok", tenant_id="orrery", allow_loopback_http=True))
            data = client.read_matrix(asset_kind="site")
            self.assertTrue(data["available"])
            self.assertEqual(data["authority"], "accounts-pod")
            self.assertEqual(len(data["vault_backends"]), 2)
            # Ensure vault backend config & wildcard capabilities are stripped
            self.assertNotIn("config", data["vault_backends"][0])
            self.assertEqual(data["vault_backends"][0]["capabilities"], ["read", "write"])
            self.assertNotIn("metadata", data["accounts"][0])
            self.assertEqual(data["summary"]["overlap_count"], 1)
            self.assertIn("quoteotter.com", data["sites_by_domain"])

            # Wrong token -> AccountsPodAuthError
            bad_auth = AccountsPodClient(AccountsPodConfig(base_url=fake.url, token="wrong", tenant_id="orrery", allow_loopback_http=True))
            with self.assertRaises(AccountsPodAuthError):
                bad_auth.read_matrix()

            # Tenant mismatch -> AccountsPodUnavailableError
            wrong_tenant = AccountsPodClient(AccountsPodConfig(base_url=fake.url, token="acc_orr_test_tok", tenant_id="other", allow_loopback_http=True))
            with self.assertRaises(AccountsPodUnavailableError):
                wrong_tenant.read_matrix()
        finally:
            fake.close()

        # Redirects are blocked fail-closed
        redir = FakeAccountsPod(redirect_to="https://evil.example/")
        try:
            client = AccountsPodClient(AccountsPodConfig(base_url=redir.url, token="acc_orr_test_tok", tenant_id="orrery", allow_loopback_http=True))
            with self.assertRaises(AccountsPodUnavailableError):
                client.read_matrix()
        finally:
            redir.close()

    def test_orrery_http_endpoints_and_collector_enrichment(self):
        fake = FakeAccountsPod()
        tmpdir = tempfile.TemporaryDirectory()
        old_env = {k: os.environ.get(k) for k in ("ORRERY_ACCOUNTS_POD_URL", "ORRERY_ACCOUNTS_POD_TOKEN", "ORRERY_ACCOUNTS_ALLOW_LOOPBACK", "ORRERY_ACCOUNTS_TENANT_ID")}
        server = None
        try:
            os.environ["ORRERY_ACCOUNTS_POD_URL"] = fake.url
            os.environ["ORRERY_ACCOUNTS_POD_TOKEN"] = "acc_orr_test_tok"
            os.environ["ORRERY_ACCOUNTS_ALLOW_LOOPBACK"] = "1"
            os.environ["ORRERY_ACCOUNTS_TENANT_ID"] = "orrery"

            store = MissionStore(Path(tmpdir.name))
            config = ProcessConfig()
            runner = MissionRunner(store, config)
            server = OrreryHTTPServer(("127.0.0.1", 0), Handler, store=store, runner=runner, config=config)
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()

            def get_json(path: str):
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))

            status, boot = get_json("/api/bootstrap")
            self.assertEqual(status, 200)
            self.assertTrue(boot["capabilities"]["accounts_pod_configured"])

            status, mat = get_json("/api/accounts/matrix?asset_kind=site")
            self.assertEqual(status, 200)
            self.assertTrue(mat["available"])
            self.assertEqual(mat["summary"]["active_vault_backends"], 1)
            self.assertEqual(mat["overlaps"][0]["asset_id"], "site:quoteotter.com")

            # Invalid asset_kind fails closed with 400
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/accounts/matrix?asset_kind=bogus", timeout=5)
            try:
                self.assertEqual(ctx.exception.code, 400)
            finally:
                ctx.exception.close()

            # Collector matrix is enriched with accounts_pod & quoteotter.com ownership even in local mode
            status, collectors = get_json("/api/measurement/collectors")
            self.assertEqual(status, 200)
            self.assertTrue(collectors["accounts_pod"]["available"])
            qo = next(s for s in collectors["sites"] if s["domain"] == "quoteotter.com")
            self.assertEqual(qo["accounts_ownership"]["bing"]["canonical"]["owner_email"], "huw@quoteotter.com")
            self.assertTrue(qo["accounts_ownership"]["bing"]["has_overlap"])

            # Graceful degradation when accounts-pod goes down (collector_matrix still returns 200!)
            fake.status_code = 500
            status, degraded = get_json("/api/measurement/collectors")
            self.assertEqual(status, 200)
            self.assertFalse(degraded["accounts_pod"]["available"])

            # Regression: malformed upstream payloads (unhashable driver dict, non-list assets) must never HTTP 500!
            fake.status_code = 200
            fake.override_matrix = {
                "tenantId": "orrery",
                "vaultBackends": [{"backendId": "vb1", "driver": {"bad": 1}, "status": ["bad"], "capabilities": "not-a-list"}],
                "accounts": [],
                "assets": [],
            }
            status, mat_bad_driver = get_json("/api/accounts/matrix")
            self.assertEqual(status, 200)
            self.assertIsNone(mat_bad_driver["vault_backends"][0]["driver"])
            self.assertEqual(mat_bad_driver["vault_backends"][0]["status"], "disabled")

            fake.override_matrix = {"tenantId": "orrery", "assets": 1}
            with self.assertRaises(urllib.error.HTTPError) as ctx_bad:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/accounts/matrix", timeout=5)
            try:
                self.assertEqual(ctx_bad.exception.code, 503)
            finally:
                ctx_bad.exception.close()
            status, degraded_malformed = get_json("/api/measurement/collectors")
            self.assertEqual(status, 200)
            self.assertFalse(degraded_malformed["accounts_pod"]["available"])

            # Regression: truncated chunked HTTP response (IncompleteRead) translates to 503 / graceful collector 200
            fake.override_matrix = None
            fake.truncated_chunked = True
            with self.assertRaises(urllib.error.HTTPError) as ctx_trunc:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/accounts/matrix", timeout=5)
            try:
                self.assertEqual(ctx_trunc.exception.code, 503)
            finally:
                ctx_trunc.exception.close()
            status, degraded_trunc = get_json("/api/measurement/collectors")
            self.assertEqual(status, 200)
            self.assertFalse(degraded_trunc["accounts_pod"]["available"])
        finally:
            if server is not None:
                server.shutdown()
                server.server_close()
            fake.close()
            tmpdir.cleanup()
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
