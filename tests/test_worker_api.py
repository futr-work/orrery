import json
import html
import threading
import tempfile
import unittest
import urllib.parse
from pathlib import Path

import orrery
from tests.test_growth_api import HOME_INSURANCE_URL, completed_scan, request_safe_id
from tests.test_scan_api import JsonResponse


class WorkerApiTests(unittest.TestCase):
    def setUp(self):
        self.data_dir = tempfile.TemporaryDirectory()
        self.server = orrery.build_server(0, Path(self.data_dir.name))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address
        self.base_url = f"http://{host}:{port}"
        self.csrf_token = self.get("/api/bootstrap").json["csrf_token"]
        self.project = self.server.store.create_project({"name": "QuoteOtter Fixture", "brand": "QuoteOtter", "domain": "quoteotter.example", "scenario": "local"})
        scan, created = self.server.store.create_site_scan({"url": "https://quoteotter.example/read/", "client_request_id": "worker-scan", "crawl_mode": "full"})
        self.assertTrue(created)
        self.server.store.update_site_scan(scan["id"], completed_scan(scan["url"]))
        self.server.workers.fetcher = lambda url: {
            "status_code": 200,
            "url": url,
            "html": '<main><h1>Direct answer</h1><p>' + html.escape(getattr(self, "published_text", "")) + '</p><h2>Comparison table</h2><table><tr><th>Coverage</th></tr><tr><td>Compare limits</td></tr></table><a href="' + HOME_INSURANCE_URL + '">Source</a><a href="https://quoteotter.example/quotes">Request a quote</a></main>',
        }

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.data_dir.cleanup()

    def request(self, method, path, payload=None):
        import urllib.error
        import urllib.request

        body = None
        headers = {"Accept": "application/json", "Host": urllib.parse.urlparse(self.base_url).netloc}
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
            headers["X-CSRF-Token"] = self.csrf_token
        req = urllib.request.Request(self.base_url + path, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=6) as response:
                return JsonResponse(response.status, dict(response.headers.items()), response.read())
        except urllib.error.HTTPError as exc:
            try:
                return JsonResponse(exc.code, dict(exc.headers.items()), exc.read())
            finally:
                exc.close()

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, payload):
        return self.request("POST", path, payload)

    def create_fact(self, project=None):
        project = project or self.project
        response = self.post(f"/api/projects/{project['id']}/workers/facts", {
            "claim": "QuoteOtter compares home insurance quotes from licensed carriers.",
            "source_url": "https://quoteotter.example/about",
            "supporting_quote": "QuoteOtter compares home insurance quotes from licensed carriers.",
            "availability": "released",
            "reviewer": "api-test",
        })
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        return response.json

    def create_brief(self, project=None):
        project = project or self.project
        response = self.post(f"/api/projects/{project['id']}/workers/briefs", {
            "target_url": HOME_INSURANCE_URL,
            "buyer_intent": "Compare home insurance quotes apples to apples",
            "client_request_id": "brief-" + request_safe_id(project["domain"]),
        })
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        return response.json

    def submit_good_draft(self, brief):
        evidence = brief["evidence"][0]
        response = self.post(f"/api/projects/{self.project['id']}/workers/briefs/{brief['id']}/draft", {
            "expected_source_hash": brief["source_hash"],
            "text": "Add a buyer answer and comparison table explaining dwelling limits, deductibles, exclusions and licensed carrier checks.",
            "evidence_refs": [{"id": evidence["id"], "supporting_quote": evidence["quote"]}],
        })
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        self.assertEqual(response.json["draft"]["status"], "needs_render_review")
        return response.json

    def render_good_draft(self, brief, drafted):
        visible = (
            drafted["draft"]["text"]
            + " Direct answer Comparison table Proof block Buyer checklist Next step"
        )
        return self.post(f"/api/projects/{brief['project_id']}/workers/briefs/{brief['id']}/render", {
            "expected_source_hash": brief["source_hash"],
            "expected_hash": drafted["draft"]["hash"],
            "expected_version": drafted["draft"]["version"],
            "collector": "api-test",
            "viewports": [
                {"name": "desktop", "width": 1440, "height": 900, "final_url": brief["target_url"], "visible_text": visible, "tables": [{"rows": 2}], "links": [{"text": "Source", "url": HOME_INSURANCE_URL}, {"text": "Request a quote", "url": "https://quoteotter.example/quotes"}], "horizontal_overflow_px": 0, "console_errors": []},
                {"name": "mobile", "width": 390, "height": 844, "final_url": brief["target_url"], "visible_text": visible, "tables": [{"rows": 2}], "links": [{"text": "Source", "url": HOME_INSURANCE_URL}, {"text": "Request a quote", "url": "https://quoteotter.example/quotes"}], "horizontal_overflow_px": 0, "console_errors": []},
            ],
        })

    def test_worker_handoff_creates_fact_brief_draft_render_approval_and_verified_publication(self):
        fact = self.create_fact()
        overview = self.get(f"/api/projects/{self.project['id']}/workers")
        brief = self.create_brief()
        drafted = self.submit_good_draft(brief)
        render = self.render_good_draft(brief, drafted)
        approve = self.post(f"/api/projects/{self.project['id']}/workers/briefs/{brief['id']}/approve", {
            "expected_source_hash": brief["source_hash"],
            "expected_hash": drafted["draft"]["hash"],
            "expected_version": drafted["draft"]["version"],
            "reviewer": "api-test",
            "adequacy_review": {"buyer_task_satisfied": True, "evidence_matches_claims": True, "cta_matches_goal": True},
        })
        self.published_text = drafted["draft"]["text"] + " Direct answer Comparison table Proof block Buyer checklist Next step"
        publication = self.post(f"/api/projects/{self.project['id']}/workers/briefs/{brief['id']}/verify-publication", {
            "expected_source_hash": brief["source_hash"],
            "expected_hash": drafted["draft"]["hash"],
            "expected_version": drafted["draft"]["version"],
            "url": HOME_INSURANCE_URL,
        })

        self.assertEqual(overview.status, 200, overview.body.decode("utf-8"))
        self.assertEqual(render.status, 200, render.body.decode("utf-8"))
        self.assertEqual(approve.status, 200, approve.body.decode("utf-8"))
        self.assertEqual(publication.status, 200, publication.body.decode("utf-8"))
        self.assertEqual(fact["status"], "approved")
        self.assertEqual(render.json["render_checks"][-1]["status"], "pass")
        self.assertEqual(approve.json["status"], "approved_for_site_worker")
        self.assertEqual(publication.json["publication"]["status"], "verified")
        self.assertRegex(json.dumps(brief), r"component_plan|table|refresh_existing|add_section")

    def test_worker_guards_stale_sources_unsupported_numbers_and_publication_mismatch(self):
        self.create_fact()
        brief = self.create_brief()
        stale = self.post(f"/api/projects/{self.project['id']}/workers/briefs/{brief['id']}/draft", {
            "expected_source_hash": "stale",
            "text": "Draft",
            "evidence_refs": [],
        })
        bad_number = self.post(f"/api/projects/{self.project['id']}/workers/briefs/{brief['id']}/draft", {
            "expected_source_hash": brief["source_hash"],
            "text": "QuoteOtter saves buyers 37% on every home insurance policy.",
            "evidence_refs": [{"id": brief["evidence"][0]["id"], "supporting_quote": brief["evidence"][0]["quote"]}],
        })
        good = self.submit_good_draft(brief)
        render = self.render_good_draft(brief, good)
        approved = self.post(f"/api/projects/{self.project['id']}/workers/briefs/{brief['id']}/approve", {
            "expected_source_hash": brief["source_hash"],
            "expected_hash": good["draft"]["hash"],
            "expected_version": good["draft"]["version"],
            "reviewer": "api-test",
            "adequacy_review": {"buyer_task_satisfied": True, "evidence_matches_claims": True, "cta_matches_goal": True},
        })
        self.published_text = "This live page does not include the approved draft or planned components."
        mismatch = self.post(f"/api/projects/{self.project['id']}/workers/briefs/{brief['id']}/verify-publication", {
            "expected_source_hash": brief["source_hash"],
            "expected_hash": good["draft"]["hash"],
            "expected_version": good["draft"]["version"],
            "url": HOME_INSURANCE_URL,
        })

        self.assertGreaterEqual(stale.status, 400)
        self.assertEqual(bad_number.status, 200, bad_number.body.decode("utf-8"))
        self.assertEqual(bad_number.json["draft"]["status"], "held")
        self.assertRegex(json.dumps(bad_number.json), r"Unsupported numerical")
        self.assertEqual(render.status, 200, render.body.decode("utf-8"))
        self.assertEqual(approved.status, 200, approved.body.decode("utf-8"))
        self.assertEqual(mismatch.status, 200, mismatch.body.decode("utf-8"))
        self.assertEqual(mismatch.json["publication"]["status"], "partial")


if __name__ == "__main__":
    unittest.main()
