import importlib.util
from pathlib import Path
import unittest
import orrery
import io
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import patch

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
        for url in ["http://example.com", "http://user:password@localhost:8787", "file:///tmp/a", "http://localhost:8787?token=x", "http://localhost:8787/api"]:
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


if __name__ == "__main__":
    unittest.main()
