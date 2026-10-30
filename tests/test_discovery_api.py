"""External opportunities use existing HTTP guards and temporary SQLite only."""
import json
import unittest
from unittest.mock import patch

from tests.test_ui_freshness import InProcessUiVersionServer


class DiscoveryApiTests(unittest.TestCase):
    def setUp(self):
        self.http = InProcessUiVersionServer(self)
        self.http.start()
        self.addCleanup(self.http.cleanup)
        self.project = self.http.server.store.create_project({
            "name": "Discovery fixture", "brand": "Fixture", "domain": "fixture.example", "scenario": "software"})
        self.path = f"/api/projects/{self.project['id']}/discovery"

    def test_queries_catalog_and_reopening_do_not_fetch_or_call_a_model(self):
        with patch("providers.fetch_public_document", side_effect=AssertionError("unexpected fetch")):
            queries = self.http.post(self.path + "/queries", {"topic": "home insurance", "market": "US"})
            self.assertEqual(queries.status, 200, queries.body)
            self.assertEqual(queries.json["scope"], "search_queries_only")
            self.assertGreaterEqual(len(queries.json["queries"]), 3)
            catalog = self.http.get(self.path + "/catalog?q=producthunt")
            self.assertEqual(catalog.status, 200, catalog.body)
            self.assertEqual(catalog.json["status"], "historical_unverified")
            self.assertTrue(any("producthunt.com" in row["domain"] for row in catalog.json["candidates"]))
            overview = self.http.get(self.path)
            self.assertEqual(overview.status, 200, overview.body)
            self.assertFalse(overview.json["capabilities"]["automatic_submission"])
            self.assertFalse(overview.json["capabilities"]["columbus_connected"])

    def test_csrf_unknown_project_and_export_guards(self):
        denied = self.http.post(self.path + "/prospects", {"url": "https://directory.example/submit", "kind": "directory", "client_request_id": "csrf"}, csrf=False)
        self.assertEqual(denied.status, 403)
        self.assertEqual(self.http.get("/api/projects/unknown/discovery").status, 404)
        self.assertEqual(self.http.get("/api/projects/unknown/discovery/catalog").status, 404)
        saved = self.http.post(self.path + "/prospects", {"url": "https://directory.example/submit", "kind": "directory", "client_request_id": "save"})
        self.assertEqual(saved.status, 200, saved.body)
        exported = self.http.get(self.path + "/export?format=json")
        self.assertEqual(exported.status, 200, exported.body)
        self.assertEqual(exported.json["prospects"][0]["id"], saved.json["id"])
        markdown = self.http.get(self.path + "/export?format=markdown")
        self.assertEqual(markdown.status, 200, markdown.body)
        self.assertIn(b"directory.example", markdown.body)
        self.assertEqual(self.http.get(self.path + "/export?format=html").status, 400)

    def test_gate_approval_and_outcome_round_trip(self):
        prospect = self.http.post(self.path + "/prospects", {"url": "https://directory.example/submit", "kind": "directory", "client_request_id": "roundtrip"}).json
        overview = self.http.get(self.path).json
        gates = {key: {"status": "pass", "evidence_url": "https://directory.example/rules", "note": "Reviewer inspected published rules and relevant audience."} for key in overview["gate_fields"]}
        reviewed = self.http.post(self.path + f"/prospects/{prospect['id']}/review", {"expected_version": prospect["version"], "reviewer": "Fixture reviewer", "gates": gates})
        self.assertEqual(reviewed.status, 200, reviewed.body)
        approved = self.http.post(self.path + "/approve", {"items": [{"id": prospect["id"], "expected_version": reviewed.json["version"]}], "reviewer": "Fixture reviewer", "acknowledge": True})
        self.assertEqual(approved.status, 200, approved.body)
        record = approved.json["prospects"][0]
        self.assertEqual(record["status"], "approved_for_manual_submission")
        stale = self.http.post(self.path + f"/prospects/{prospect['id']}/outcome", {"expected_version": prospect["version"], "status": "submitted", "evidence_url": "https://directory.example/receipt", "note": "Manual receipt"})
        self.assertEqual(stale.status, 400, stale.body)
        outcome = self.http.post(self.path + f"/prospects/{prospect['id']}/outcome", {"expected_version": record["version"], "status": "outcome_unknown", "evidence_url": "https://directory.example/account", "note": "No conclusive receipt; do not resubmit."})
        self.assertEqual(outcome.status, 200, outcome.body)
        self.assertEqual(outcome.json["status"], "outcome_unknown")

    def test_snapshot_endpoint_preserves_estimate_provenance_and_missing_baseline(self):
        payload = {"client_request_id": "estimate-1", "source_url": "https://columbus.tools/", "observed_at": "2026-10-01", "metric_kind": "payment_intent_visits", "csv_text": "domain,value\ncompetitor.example,40\n"}
        result = self.http.post(self.path + "/snapshots", payload)
        self.assertEqual(result.status, 200, result.body)
        serialized = json.dumps(result.json).lower()
        self.assertIn("estimate", serialized)
        self.assertNotIn('"revenue":', serialized)
        replay = self.http.post(self.path + "/snapshots", payload)
        self.assertEqual(replay.json["id"], result.json["id"])
        self.assertEqual(len(self.http.get(self.path).json["snapshots"]), 1)


if __name__ == "__main__":
    unittest.main()
