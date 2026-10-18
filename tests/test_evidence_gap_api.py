import copy
import json
import unittest
from contextlib import closing

from tests import test_worker_api as worker_api
from tests.test_growth_api import HOME_INSURANCE_URL


class EvidenceGapApiTests(unittest.TestCase):
    setUp = worker_api.WorkerApiTests.setUp
    tearDown = worker_api.WorkerApiTests.tearDown
    request = worker_api.WorkerApiTests.request
    get = worker_api.WorkerApiTests.get
    post = worker_api.WorkerApiTests.post

    def endpoint(self, project_id=None):
        return f"/api/projects/{project_id or self.project['id']}/workers/evidence-gaps"

    def payload(self, **updates):
        return {"target_url": HOME_INSURANCE_URL, "buyer_intent": "Compare home insurance options for a local household", "criterion": "Service area", "claim": "Coverage in the requested area", "qualification": "Requires documented geographic scope", "evidence_type": "case_study", "sources": [], "request_id": "api-evidence-gap", **updates}

    def table_state(self):
        with closing(self.server.store._connect()) as conn:
            return {name: [tuple(x) for x in conn.execute(f"SELECT * FROM {name} ORDER BY rowid")] for name in ("worker_evidence_gaps", "worker_briefs", "growth_cycles")}

    def test_saved_gap_reopens_read_only_and_prepares_one_existing_worker_journal(self):
        saved = self.post(self.endpoint(), self.payload())
        self.assertEqual(saved.status, 200, saved.json)
        gap = saved.json
        self.assertEqual(gap["status"], "no_sources")
        before = self.table_state()
        read = self.get(self.endpoint())
        self.assertEqual(read.status, 200, read.json)
        self.assertEqual(read.json["gaps"][0]["id"], gap["id"])
        self.assertEqual(before, self.table_state())
        brief_path = self.endpoint() + f"/{gap['id']}/brief"
        first = self.post(brief_path, {"expected_version": gap["version"]})
        self.assertEqual(first.status, 200, first.json)
        self.assertTrue(first.json["evidence_request"])
        self.assertEqual(first.json["measurement"]["sync_status"], "synced")
        self.assertFalse(first.json.get("approval"))
        self.assertFalse(first.json.get("publication"))
        after = self.table_state()
        second = self.post(brief_path, {"expected_version": gap["version"]})
        self.assertEqual(second.status, 200, second.json)
        self.assertEqual(second.json["id"], first.json["id"])
        self.assertEqual(second.json["measurement"]["cycle_id"], first.json["measurement"]["cycle_id"])
        self.assertEqual(after, self.table_state())
        cycle = self.server.growth.get_cycle(self.project["id"], first.json["measurement"]["cycle_id"])
        self.assertEqual(cycle["budget"]["actual_calls"], 0)

    def test_relevant_edit_invalidates_frozen_brief_without_overwriting_it(self):
        gap = self.post(self.endpoint(), self.payload(sources=[{"source_url": "https://publisher.example/story", "supporting_quote": "The customer documented service in their area.", "relationship": "customer_partner", "stance": "support"}])).json
        first = self.post(self.endpoint() + f"/{gap['id']}/brief", {"expected_version": gap["version"]})
        self.assertEqual(first.status, 200, first.json)
        frozen = copy.deepcopy(first.json["evidence_request"])
        changed = self.post(self.endpoint(), self.payload(id=gap["id"], request_id="api-evidence-gap-edit", expected_version=gap["version"], qualification="Service area must be documented for the current offer.", sources=gap["sources"]))
        self.assertEqual(changed.status, 200, changed.json)
        self.assertGreater(changed.json["version"], gap["version"])
        old = self.get(f"/api/projects/{self.project['id']}/workers/briefs/{first.json['id']}")
        self.assertEqual(old.json["applicability"]["status"], "stale")
        self.assertEqual(old.json["evidence_request"], frozen)
        refused = self.post(self.endpoint() + f"/{gap['id']}/brief", {"expected_version": gap["version"]})
        self.assertEqual(refused.status, 400)
        second = self.post(self.endpoint() + f"/{gap['id']}/brief", {"expected_version": changed.json["version"]})
        self.assertEqual(second.status, 200, second.json)
        self.assertNotEqual(second.json["id"], first.json["id"])

    def test_cross_project_ids_stale_edits_and_csrf_are_rejected(self):
        gap = self.post(self.endpoint(), self.payload()).json
        stale = self.post(self.endpoint(), self.payload(id=gap["id"], expected_version=0, claim="Changed claim"))
        self.assertEqual(stale.status, 400)
        other = self.server.store.create_project({"name": "Other", "brand": "Other", "domain": "otherbrand.example", "scenario": "local"})
        refused = self.post(self.endpoint(other["id"]) + f"/{gap['id']}/brief", {"expected_version": gap["version"]})
        self.assertIn(refused.status, (400, 404))
        no_csrf = self.request("POST", self.endpoint(), None)
        self.assertEqual(no_csrf.status, 403)

    def test_normal_worker_api_cannot_reserve_an_evidence_gap_brief_identity(self):
        gap = self.post(self.endpoint(), self.payload()).json
        response = self.post(f"/api/projects/{self.project['id']}/workers/briefs", {"target_url": HOME_INSURANCE_URL, "buyer_intent": "Unrelated task", "client_request_id": f"evidence-gap:{gap['id']}:v{gap['version']}"})
        self.assertEqual(response.status, 400, response.json)
        prepared = self.post(self.endpoint() + f"/{gap['id']}/brief", {"expected_version": gap['version']})
        self.assertEqual(prepared.status, 200, prepared.json)
        self.assertEqual(prepared.json['evidence_request']['id'], gap['id'])

    def test_private_source_and_unproven_engine_citation_are_not_imported(self):
        private = self.post(self.endpoint(), self.payload(sources=[{"source_url": "http://127.0.0.1/private", "supporting_quote": "local-only"}]))
        self.assertEqual(private.status, 400)
        source = {"source_url": "https://publisher.example/story", "supporting_quote": "Customer reports service availability.", "relationship": "sponsored", "stance": "support", "engine_cited": True}
        saved = self.post(self.endpoint(), self.payload(sources=[source]))
        if saved.status == 400:
            self.assertEqual(self.get(self.endpoint()).json["gaps"], [])
        else:
            self.assertEqual(saved.status, 200, saved.json)
            self.assertFalse(any(x.get("engine_cited") for x in saved.json["sources"]))
            self.assertEqual(saved.json["status"], "needs_independent_evidence")


if __name__ == "__main__":
    unittest.main()
