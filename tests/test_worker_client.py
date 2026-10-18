import importlib.util
from pathlib import Path
import unittest
import orrery
import io
import json
from email.message import Message
import urllib.error
import urllib.request
import urllib.response
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import Mock, patch

from tests.test_growth_api import InProcessGrowthServer, QUOTE_DOMAIN, HOME_INSURANCE_URL, completed_scan

spec = importlib.util.spec_from_file_location("orrery_worker", Path(__file__).resolve().parents[1] / "scripts" / "orrery_worker.py")
client_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client_module)


class WorkerClientTests(unittest.TestCase):
    def setUp(self):
        self.server = InProcessGrowthServer(self)
        self.server.start()
        store = self.server.server.store
        self.project = store.create_project({"name": "Worker fixture", "brand": "QuoteOtter", "domain": QUOTE_DOMAIN, "scenario": "local"})
        scan, _ = store.create_site_scan({"url": f"https://{QUOTE_DOMAIN}/read/", "client_request_id": "worker-scan", "crawl_mode": "full"})
        store.update_site_scan(scan["id"], completed_scan(scan["url"]))
        self.base = f"/api/projects/{self.project['id']}/workers"
        self.client = client_module.WorkerClient(self.server.base_url, self.project["id"])

    def tearDown(self):
        self.server.cleanup()

    def brief(self):
        result = self.server.post(self.base + "/briefs", {"target_url": HOME_INSURANCE_URL, "buyer_intent": "Compare home insurance coverage before requesting quotes", "client_request_id": "worker-brief"})
        self.assertEqual(result.status, 200, result.json)
        return result.json

    def test_worker_client_creates_and_reopens_idempotent_component_brief(self):
        payload = {"target_url": HOME_INSURANCE_URL, "buyer_intent": "Compare home insurance coverage", "client_request_id": "client-brief"}
        first = self.client.run("brief", payload)
        second = self.client.run("brief", payload)
        self.assertEqual(first["id"], second["id"])
        self.assertTrue(first["component_plan"])
        self.assertTrue(first["evidence"])
        self.assertEqual(self.client.run("show", brief_id=first["id"])["source_hash"], first["source_hash"])
        self.assertEqual(len(self.client.run("list")["briefs"]), 1)

    def test_csrf_and_cross_project_access_are_enforced(self):
        self.assertEqual(self.server.post(self.base + "/briefs", {}, csrf=False).status, 403)
        brief = self.brief()
        other = self.server.server.store.create_project({"name": "Other", "brand": "Other", "domain": "other.example", "scenario": "local"})
        self.assertEqual(self.server.get(f"/api/projects/{other['id']}/workers/briefs/{brief['id']}").status, 404)

    def test_cli_refuses_remote_admin_api_or_credential_urls(self):
        for url in ["http://example.com", "https://orrery.example", "http://user:password@localhost:8787", "file:///tmp/a", "http://localhost:8787?token=x", "http://localhost:8787/api"]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                client_module.WorkerClient(url, "project")

    def test_bad_payloads_and_stale_drafts_return_readable_errors(self):
        brief = self.brief()
        response = self.server.post(self.base + f"/briefs/{brief['id']}/draft", {"text": "Unsupported prices are $999.", "evidence_refs": [], "expected_source_hash": "wrong"})
        self.assertEqual(response.status, 400, response.json)
        self.assertIn("error", response.json)
        self.assertEqual(self.server.post(self.base + f"/briefs/{brief['id']}/verify-publication", {"url": "http://127.0.0.1/private"}).status, 400)

    def test_capability_is_advertised_without_model_key(self):
        bootstrap = self.server.get("/api/bootstrap").json
        self.assertTrue(bootstrap["capabilities"]["worker_handoff_available"])
        self.assertFalse(bootstrap["capabilities"]["nvidia_available"])

    def test_occupied_port_reports_bind_failure_without_cleanup_attribute_error(self):
        with self.assertRaises(OSError):
            orrery.build_server(self.server.server.server_address[1], Path(self.server.data_dir.name))

    def test_worker_handoff_freezes_and_updates_existing_measurement_journal(self):
        import_root = f"/api/projects/{self.project['id']}/growth/import"
        baseline = self.server.post(import_root, {"source_kind": "gsc", "start_date": "2026-09-01", "end_date": "2026-09-07", "client_request_id": "worker-baseline", "csv": f"Top pages,Clicks,Impressions,CTR,Position\n{HOME_INSURANCE_URL},10,100,10%,8\n"}).json
        brief = self.client.run("brief", {"target_url": HOME_INSURANCE_URL, "buyer_intent": "Compare coverage", "client_request_id": "measurement-brief", "component_plan": [{"type": "answer", "title": "Direct answer", "purpose": "Answer the coverage question"}]})
        self.assertIn(baseline["id"], brief["measurement"]["baseline_import_ids"])
        evidence = brief["evidence"][0]
        text = "Direct answer: Compare coverage limits and exclusions before choosing a policy."
        brief = self.client.run("draft", {"expected_source_hash": brief["source_hash"], "text": text, "evidence_refs": [{"id": evidence["id"], "supporting_quote": evidence["quote"]}]}, brief["id"])
        expected = {"expected_hash": brief["draft"]["hash"], "expected_version": brief["draft"]["version"], "expected_source_hash": brief["source_hash"]}
        packet = {**expected, "url": HOME_INSURANCE_URL, "viewports": [{"name": name, "width": width, "height": 900, "final_url": HOME_INSURANCE_URL, "visible_text": text, "headings": [{"level": 1, "text": "Direct answer"}], "tables": [], "forms": [], "links": [], "buttons": [], "images": [], "console_errors": [], "horizontal_overflow_px": 0} for name, width in [("desktop", 1440), ("mobile", 390)]]}
        brief = self.client.run("render", packet, brief["id"])
        brief = self.client.run("approve", {**expected, "reviewer": "tester", "adequacy_review": {"buyer_task_satisfied": True, "evidence_matches_claims": True, "cta_matches_goal": True}}, brief["id"])
        self.assertEqual(brief["measurement"]["status"], "approved")
        self.server.server.workers.fetcher = lambda url: {"url": url, "status_code": 200, "html": f"<main><h1>Direct answer</h1><p>{text}</p></main>", "content_type": "text/html"}
        brief = self.client.run("verify-publication", {**expected, "url": HOME_INSURANCE_URL, "published_date": "2026-09-21"}, brief["id"])
        self.assertEqual(brief["publication"]["status"], "verified")
        cycle_id = brief["measurement"]["cycle_id"]
        cycle = self.server.get(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}").json
        self.assertEqual(cycle["versions"][-1]["text"], text)
        self.assertEqual(cycle["budget"]["actual_calls"], 0)
        self.assertEqual(cycle["publication"]["published_date"], "2026-09-21")
        followup = self.server.post(import_root, {"source_kind": "gsc", "start_date": "2026-09-22", "end_date": "2026-09-28", "client_request_id": "worker-followup", "csv": f"Top pages,Clicks,Impressions,CTR,Position\n{HOME_INSURANCE_URL},15,100,15%,7\n"}).json
        result = self.server.post(brief["measurement"]["evaluation_url"], {"followup_import_ids": [followup["id"]]})
        self.assertEqual(result.status, 200, result.json)
        self.assertIn(baseline["id"], result.json["source_import_ids"])
        self.assertEqual(result.json["evaluation"]["status"], "observed")
        self.assertEqual(result.json["evaluation"]["deltas"][0]["observed_deltas"]["clicks"], 5)
        self.assertEqual(result.json["evaluation"]["causality"], "not_claimed")


class WorkerCliApprovalTests(unittest.TestCase):
    def test_approval_never_supplies_implicit_adequacy_attestation(self):
        with patch.object(client_module, 'WorkerClient') as client, redirect_stderr(io.StringIO()):
            result = client_module.main(['--project', 'p', 'approve', '--brief', 'b', '--reviewer', 'tester'])
        self.assertEqual(result, 1)
        client.assert_not_called()

    def test_explicit_approval_flags_preserve_source_and_review_identity(self):
        with patch.object(client_module, 'WorkerClient') as client, redirect_stdout(io.StringIO()):
            client.return_value.run.return_value = {'status': 'approved'}
            result = client_module.main(['--project', 'p', 'approve', '--brief', 'b', '--hash', 'draft', '--source-hash', 'source', '--version', '2', '--reviewer', 'tester', '--attest-buyer-task', '--attest-evidence', '--attest-cta'])
        self.assertEqual(result, 0)
        payload = client.return_value.run.call_args.args[1]
        self.assertEqual(payload['expected_source_hash'], 'source')
        self.assertEqual(payload['expected_version'], 2)
        self.assertEqual(payload['reviewer'], 'tester')
        self.assertTrue(all(payload['adequacy_review'].values()))


class HostedWorkerClientTests(unittest.TestCase):
    # These fixed fixture values are never sent to a real service.
    credentials = {"access_client_id": "fixture-client-id", "access_client_secret": "fixture-client-secret"}

    def client(self, url="https://orrery.example", **kwargs):
        return client_module.WorkerClient(url, "project", allow_hosted=True, **{**self.credentials, **kwargs})

    def response(self, payload):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = json.dumps(payload).encode()
        return response

    def test_hosted_requires_both_cloudflare_access_credentials(self):
        for kwargs in ({}, {"access_client_id": "fixture-client-id"}, {"access_client_secret": "fixture-client-secret"},
                       {**self.credentials, "access_client_secret": ""},
                       {**self.credentials, "access_client_secret": "fixture\r\nInjected: invalid"}):
            with self.subTest(fields=list(kwargs)), self.assertRaisesRegex(ValueError, "Cloudflare Access"):
                client_module.WorkerClient("https://orrery.example", "project", allow_hosted=True, **kwargs)

    def test_credentials_do_not_enable_hosted_access_without_opt_in(self):
        with self.assertRaisesRegex(ValueError, "--allow-hosted"):
            client_module.WorkerClient("https://orrery.example", "project", **self.credentials)

    def test_hosted_rejects_insecure_or_nonroot_urls_and_nonstandard_ports(self):
        urls = ["http://orrery.example", "https://user:password@orrery.example", "https://@orrery.example", "https://orrery.example/api",
                "https://orrery.example?token=x", "https://orrery.example#fragment", "https://orrery.example:8443",
                "https://orrery.example:80", "https://orrery.example:bad", "https://orrery.example:", "https:///missing-host",
                "https://orrery.example?", "https://orrery.example#",
                "file:///tmp/a", "https://orrery.example\\@foreign.example", "https://orrery.example \n"]
        for url in urls:
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.client(url)
        self.assertEqual(self.client("https://orrery.example:443/").base_url, "https://orrery.example:443")

    def test_hosted_bootstrap_and_post_receive_access_headers_and_csrf(self):
        client = self.client()
        client.opener.open = Mock(side_effect=[self.response({"csrf_token": "fixture-csrf"}), self.response({"id": "brief-fixture"})])
        result = client.run("brief", {"client_request_id": "fixture"})
        self.assertEqual(result["id"], "brief-fixture")
        calls = client.opener.open.call_args_list
        self.assertEqual(len(calls), 2)
        for call in calls:
            request = call.args[0]
            headers = {name.lower(): value for name, value in request.header_items()}
            self.assertTrue(request.full_url.startswith("https://orrery.example/api/"))
            self.assertEqual(headers["cf-access-client-id"], "fixture-client-id")
            self.assertEqual(headers["cf-access-client-secret"], "fixture-client-secret")
            self.assertEqual(headers["user-agent"], "Orrery-Worker/1.0")
            self.assertEqual(call.kwargs["timeout"], 150)
        self.assertEqual(calls[0].args[0].get_method(), "GET")
        self.assertNotIn("X-csrf-token", calls[0].args[0].headers)
        self.assertEqual(calls[1].args[0].get_method(), "POST")
        self.assertEqual(calls[1].args[0].get_header("X-csrf-token"), "fixture-csrf")
        self.assertEqual(json.loads(calls[1].args[0].data), {"client_request_id": "fixture"})

    def test_paths_cannot_forward_credentials_outside_configured_origin(self):
        client = self.client()
        client.opener.open = Mock()
        for path in ("https://foreign.example/api", "//foreign.example/api", "@foreign.example/api", "\\foreign.example/api", "/api#fragment", "/api\r\nHost: foreign.example"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                client.request(path)
        client.opener.open.assert_not_called()

    def test_redirect_is_not_followed_and_access_credentials_never_reach_target(self):
        client = self.client()
        requests = []

        class FixtureHTTPS(urllib.request.HTTPSHandler):
            handler_order = 100

            def https_open(self, request):
                requests.append(request)
                headers = Message()
                headers["Location"] = "https://foreign.example/collect"
                response = urllib.response.addinfourl(io.BytesIO(b"redirect"), headers, request.full_url, code=302)
                response.msg = "Found"
                return response

        client.opener.add_handler(FixtureHTTPS())
        with self.assertRaisesRegex(ValueError, "HTTP 302"):
            client.run("list")
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].host, "orrery.example")
        self.assertEqual(requests[0].get_header("Cf-access-client-secret"), "fixture-client-secret")
        self.assertFalse(any(isinstance(handler, urllib.request.ProxyHandler) and handler.proxies for handler in client.opener.handlers))

    def test_loopback_never_receives_access_headers_even_when_supplied(self):
        for opt_in in (False, True):
            client = client_module.WorkerClient("http://127.0.0.1:8787", "project", allow_hosted=opt_in, **self.credentials)
            client.opener.open = Mock(return_value=self.response({"briefs": []}))
            client.run("list")
            headers = {name.lower(): value for name, value in client.opener.open.call_args.args[0].header_items()}
            self.assertNotIn("cf-access-client-id", headers)
            self.assertNotIn("cf-access-client-secret", headers)
            self.assertEqual(client.opener.open.call_args.kwargs["timeout"], 20)

    def test_cli_reads_access_environment_only_with_explicit_hosted_flag(self):
        environment = {"ORRERY_ACCESS_CLIENT_ID": "fixture-client-id", "ORRERY_ACCESS_CLIENT_SECRET": "fixture-client-secret"}
        for opt_in in (False, True):
            with patch.dict(client_module.os.environ, environment, clear=True), patch.object(client_module, "WorkerClient") as client, redirect_stdout(io.StringIO()) as output:
                client.return_value.run.return_value = {"briefs": []}
                argv = ["--project", "p", "list"]
                if opt_in:
                    argv += ["--allow-hosted", "--base-url", "https://orrery.example"]
                self.assertEqual(client_module.main(argv), 0)
            kwargs = client.call_args.kwargs
            self.assertEqual(kwargs["allow_hosted"], opt_in)
            self.assertEqual("access_client_secret" in kwargs, opt_in)
            if opt_in:
                self.assertEqual(kwargs["access_client_id"], "fixture-client-id")
                self.assertEqual(kwargs["access_client_secret"], "fixture-client-secret")
            self.assertNotIn("fixture-client", output.getvalue())

    def test_cli_hosted_missing_credentials_reports_access_configuration(self):
        with patch.dict(client_module.os.environ, {}, clear=True), redirect_stderr(io.StringIO()) as error:
            result = client_module.main(["--project", "p", "--allow-hosted", "--base-url", "https://orrery.example", "list"])
        self.assertEqual(result, 1)
        self.assertIn("ORRERY_ACCESS_CLIENT_ID", error.getvalue())
        self.assertIn("ORRERY_ACCESS_CLIENT_SECRET", error.getvalue())
        self.assertNotIn("expose the admin API", error.getvalue())


if __name__ == "__main__":
    unittest.main()
