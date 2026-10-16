import copy
import json
import unittest
from contextlib import closing
import test_worker_integration as fixtures
from test_worker_integration import TARGET_URL


class WorkerInvariantTests(unittest.TestCase):
    setUp = fixtures.WorkerIntegrationTests.setUp
    tearDown = fixtures.WorkerIntegrationTests.tearDown
    fake_fetch = fixtures.WorkerIntegrationTests.fake_fetch
    make_brief = fixtures.WorkerIntegrationTests.make_brief

    def prepared(self, calculator=False):
        brief = self.make_brief()
        if calculator:
            brief = self.service.create_brief(self.project["id"], {"target_url": TARGET_URL, "buyer_intent": "Calculate home insurance cost estimate", "client_request_id": "calculator"})
        text = "Direct answer Compare home insurance quotes apples to apples. Comparison table. Proof block. Next step request a quote. Buyer checklist. Estimate helper."
        refs = [{"id": brief["evidence"][0]["id"], "supporting_quote": brief["evidence"][0]["quote"]}]
        reviewed = self.service.review_draft(self.project["id"], brief["id"], {"text": text, "evidence_refs": refs, "expected_source_hash": brief["source_hash"]})
        expected = {"expected_source_hash": brief["source_hash"], "expected_hash": reviewed["draft"]["hash"], "expected_version": reviewed["draft"]["version"]}
        views = [{"name": name, "width": width, "height": 844, "final_url": TARGET_URL, "visible_text": text, "tables": [{"rows": [["Factor", "Value"]]}], "links": [{"text": "Source", "url": TARGET_URL}, {"text": "Request a quote", "url": "https://quoteotter.example/quotes"}], "forms": [{"id": "estimate"}] if calculator else [], "interactions": [{"status": "passed", "assertion_count": 1, "result_observed": True}] if calculator else []} for name, width in (("desktop", 1440), ("mobile", 390))]
        return reviewed, expected, {**expected, "url": TARGET_URL, "viewports": views}, refs

    def approve(self, brief, expected, packet):
        self.service.record_render(self.project["id"], brief["id"], packet)
        return self.service.approve(self.project["id"], brief["id"], {**expected, "reviewer": "Tester", "adequacy_review": {"buyer_task_satisfied": True, "evidence_matches_claims": True, "cta_matches_goal": True}})

    def test_identical_retry_preserves_every_persisted_field(self):
        brief, expected, packet, refs = self.prepared()
        approved = self.approve(brief, expected, packet)
        replay = self.service.review_draft(self.project["id"], brief["id"], {"text": brief["draft"]["text"], "source": "worker", "evidence_refs": refs + refs, "expected_source_hash": brief["source_hash"]})
        self.assertEqual(replay, approved)
        revised = self.service.review_draft(self.project["id"], brief["id"], {"text": brief["draft"]["text"], "evidence_refs": [], "expected_source_hash": brief["source_hash"]})
        self.assertEqual(revised["draft"]["version"], 2)
        self.assertIsNone(revised["approval"])

    def test_source_binding_detects_relevant_changes_without_rewriting_history(self):
        brief, expected, packet, refs = self.prepared()
        original_evidence = copy.deepcopy(brief["evidence"])
        self.service.save_fact(self.project["id"], {"claim": "Unrelated careers policy", "source_url": "https://quoteotter.example/careers", "supporting_quote": "Hiring is paused"})
        self.assertEqual(self.service.get_brief(self.project["id"], brief["id"])["applicability"]["status"], "current")
        scan, _ = self.store.create_site_scan({"url": "https://quoteotter.example/", "client_request_id": "fresh", "crawl_mode": "full"})
        changed_page = copy.deepcopy(self.scan["pages"][0])
        changed_page["title"] = "Changed relevant page"
        self.store.update_site_scan(scan["id"], {"status": "completed", "pages": [changed_page]})
        current = self.service.get_brief(self.project["id"], brief["id"])
        self.assertEqual(current["applicability"]["status"], "stale")
        self.assertEqual(current["evidence"], original_evidence)
        self.assertTrue(current["applicability"]["reasons"])
        with self.assertRaisesRegex(ValueError, "stale"):
            self.service.record_render(self.project["id"], brief["id"], packet)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.service.review_draft(self.project["id"], brief["id"], {"text": brief["draft"]["text"], "evidence_refs": refs})

    def test_project_identity_and_legacy_require_explicit_recapture(self):
        brief, expected, packet, refs = self.prepared()
        self.store.update_project(self.project["id"], {"brand": "Changed Brand"})
        self.assertEqual(self.service.get_brief(self.project["id"], brief["id"])["applicability"]["status"], "stale")
        with closing(self.store._connect()) as conn:
            stored = json.loads(conn.execute("SELECT data_json FROM worker_briefs WHERE id = ?", (brief["id"],)).fetchone()[0])
            stored.pop("source_binding", None)
            conn.execute("UPDATE worker_briefs SET data_json = ? WHERE id = ?", (json.dumps(stored), brief["id"]))
            conn.commit()
        legacy = self.service.get_brief(self.project["id"], brief["id"])
        self.assertEqual(legacy["applicability"]["status"], "legacy")
        with self.assertRaisesRegex(ValueError, "legacy"):
            self.service.record_render(self.project["id"], brief["id"], packet)

    def test_privacy_link_and_prose_are_not_adequacy_proof(self):
        brief, expected, packet, refs = self.prepared()
        for view in packet["viewports"]:
            view["links"] = [{"text": "Privacy", "url": "https://quoteotter.example/privacy"}]
        result = self.service.record_render(self.project["id"], brief["id"], packet)
        self.assertEqual(result["render_checks"][-1]["status"], "partial")
        self.assertEqual(result["render_checks"][-1]["adequacy_status"], "unreviewed")

    def test_approval_requires_explicit_human_attestation(self):
        brief, expected, packet, refs = self.prepared()
        self.service.record_render(self.project["id"], brief["id"], packet)
        with self.assertRaisesRegex(ValueError, "adequacy_review"):
            self.service.approve(self.project["id"], brief["id"], {**expected, "reviewer": "Tester"})
        approved = self.approve(brief, expected, packet)
        self.assertEqual(approved["approval"]["adequacy_review"]["basis"], "operator attestation; not machine-verified semantic adequacy")

    def test_cited_fact_version_changes_invalidate_only_dependent_briefs(self):
        brief, expected, packet, refs = self.prepared()
        fact = brief["facts"][0]
        self.service.review_draft(self.project["id"], brief["id"], {"text": brief["draft"]["text"], "evidence_refs": refs + [{"id": fact["id"], "supporting_quote": fact["supporting_quote"]}]})
        unrelated = self.service.create_brief(self.project["id"], {"target_url": TARGET_URL, "buyer_intent": "Compare home insurance options", "client_request_id": "unrelated"})
        self.service.save_fact(self.project["id"], {**fact, "status": "retired"})
        stale = self.service.get_brief(self.project["id"], brief["id"])
        self.assertEqual(stale["applicability"]["status"], "stale")
        self.assertTrue(any(fact["id"] in reason for reason in stale["applicability"]["reasons"]))
        self.assertEqual(self.service.get_brief(self.project["id"], unrelated["id"])["applicability"]["status"], "current")
        with self.assertRaisesRegex(ValueError, "stale"):
            self.service.review_draft(self.project["id"], unrelated["id"], {"text": brief["draft"]["text"], "evidence_refs": refs + [{"id": fact["id"], "supporting_quote": fact["supporting_quote"]}]})

    def test_unrelated_page_change_and_identical_target_recapture_remain_current(self):
        brief, expected, packet, refs = self.prepared()
        page = copy.deepcopy(self.scan["pages"][0])
        other = {**page, "url": "https://quoteotter.example/about", "title": "Changed unrelated page"}
        scan, _ = self.store.create_site_scan({"url": "https://quoteotter.example/", "client_request_id": "same-target", "crawl_mode": "full"})
        self.store.update_site_scan(scan["id"], {"status": "completed", "pages": [page, other]})
        read = self.service.overview(self.project["id"])["briefs"][0]
        self.assertEqual(read["applicability"]["status"], "current")
        self.assertIsInstance(read["applicability"]["evidence_age_seconds"], int)
        self.assertEqual(read["source_binding"], brief["source_binding"])

    def test_changed_full_content_fingerprint_invalidates_unchanged_excerpt(self):
        brief, expected, packet, refs = self.prepared()
        page = copy.deepcopy(self.scan["pages"][0])
        page["content_hash"] = "changed-beyond-the-excerpt"
        scan, _ = self.store.create_site_scan({"url": "https://quoteotter.example/", "client_request_id": "changed-full-content", "crawl_mode": "full"})
        self.store.update_site_scan(scan["id"], {"status": "completed", "pages": [page]})
        self.assertEqual(self.service.get_brief(self.project["id"], brief["id"])["applicability"]["status"], "stale")

    def test_approval_and_published_draft_retry_are_idempotent_in_sqlite(self):
        brief, expected, packet, refs = self.prepared()
        approved = self.approve(brief, expected, packet)
        again = self.service.approve(self.project["id"], brief["id"], {**expected, "reviewer": "Tester", "adequacy_review": {"buyer_task_satisfied": True, "evidence_matches_claims": True, "cta_matches_goal": True}})
        self.assertEqual(approved["approval"], again["approval"])
        published = self.service.verify_publication(self.project["id"], brief["id"], {**expected, "published_date": "2026-10-15"})
        with closing(self.store._connect()) as conn:
            before = tuple(conn.execute("SELECT updated_at, data_json FROM worker_briefs WHERE id = ?", (brief["id"],)).fetchone())
        replay = self.service.review_draft(self.project["id"], brief["id"], {"text": brief["draft"]["text"], "evidence_refs": refs})
        with closing(self.store._connect()) as conn:
            after = tuple(conn.execute("SELECT updated_at, data_json FROM worker_briefs WHERE id = ?", (brief["id"],)).fetchone())
        self.assertEqual(before, after)
        self.assertEqual(replay["publication"], published["publication"])
        self.assertEqual(replay["render_checks"], published["render_checks"])

    def test_misleading_cta_label_cannot_bind_privacy_destination(self):
        brief, expected, packet, refs = self.prepared()
        for view in packet["viewports"]:
            view["links"] = [{"text": "Source", "url": TARGET_URL}, {"text": "Request a quote", "url": "https://quoteotter.example/privacy"}]
        result = self.service.record_render(self.project["id"], brief["id"], packet)
        cta_id = next(item["id"] for item in brief["component_plan"] if item["type"] == "cta")
        cta = next(item for item in result["render_checks"][-1]["checks"] if item["id"] == "component_" + cta_id)
        self.assertEqual(cta["status"], "warn")

    def test_legacy_interaction_receipt_cannot_verify_calculator_functionality(self):
        brief, expected, packet, refs = self.prepared(calculator=True)
        self.approve(brief, expected, packet)
        for view in packet["viewports"]:
            view["interactions"] = [{"name": "Calculate estimate", "status": "passed"}]
        result = self.service.record_live_render(self.project["id"], brief["id"], packet)
        self.assertEqual(result["live_render_checks"][-1]["status"], "partial")
        self.assertFalse(result["live_render_checks"][-1]["independently_fetched"])
        self.assertEqual(self.service._functionality_status(result, result["draft"], TARGET_URL), "unknown")
        for view in packet["viewports"]:
            view["interactions"] = [{"name": "Calculate estimate", "status": "passed", "assertion_count": 1, "result_observed": False}]
        result = self.service.record_live_render(self.project["id"], brief["id"], packet)
        self.assertEqual(result["live_render_checks"][-1]["status"], "partial")

    def deployed_scan(self, text, request_id="deployed"):
        page = copy.deepcopy(self.scan["pages"][0])
        page["text_excerpt"] = text
        page["content_hash"] = request_id
        scan, _ = self.store.create_site_scan({"url": "https://quoteotter.example/", "client_request_id": request_id, "crawl_mode": "full"})
        self.store.update_site_scan(scan["id"], {"status": "completed", "pages": [page]})

    def delivery_fetch(self, text):
        self.service.fetcher = lambda url: {"url": url, "status_code": 200, "visible_text": text, "html": "<main><p>" + text + "</p><table><tr><td>factor</td></tr></table><a href=\"" + TARGET_URL + "\">Source</a><a href=\"/quotes\">Request a quote</a><form><input></form></main>"}

    def test_explicit_deployment_review_allows_delivery_after_expected_target_scan_change(self):
        brief, expected, packet, refs = self.prepared()
        approved = self.approve(brief, expected, packet)
        self.deployed_scan(brief["draft"]["text"])
        state = self.service.get_brief(self.project["id"], brief["id"])["applicability"]
        self.assertEqual(state["change_types"], ["target_page"])
        self.assertTrue(state["delivery_check_available"])
        self.assertTrue(state["deployment_review_required"])
        self.assertFalse(state["delivery_verified"])
        self.delivery_fetch(brief["draft"]["text"])
        for payload in (expected, {**expected, "accept_deployment_change": True}, {**expected, "reviewer": "Tester"}):
            with self.assertRaisesRegex(ValueError, "stale"):
                self.service.verify_publication(self.project["id"], brief["id"], payload)
        checked = self.service.verify_publication(self.project["id"], brief["id"], {**expected, "accept_deployment_change": True, "reviewer": "Tester"})
        self.assertEqual(checked["publication"]["status"], "verified")
        self.assertTrue(checked["applicability"]["delivery_verified"])
        self.assertFalse(checked["applicability"]["deployment_review_required"])
        review = checked["publication"]["deployment_change_review"]
        self.assertEqual(review["draft_hash"], brief["draft"]["hash"])
        self.assertEqual(review["source_hash"], brief["source_hash"])
        self.assertEqual(review["basis"], "operator attestation")
        self.assertEqual(checked["source_binding"], approved["source_binding"])
        self.assertEqual(checked["evidence"], approved["evidence"])
        with self.assertRaisesRegex(ValueError, "stale"):
            self.service.record_render(self.project["id"], brief["id"], {**packet, "accept_deployment_change": True, "reviewer": "Tester"})
        self.deployed_scan("A subsequent different revision", "later-page-change")
        later = self.service.get_brief(self.project["id"], brief["id"])
        self.assertFalse(later["applicability"]["delivery_verified"])
        self.assertTrue(later["applicability"]["deployment_review_required"])

    def test_deployment_override_cannot_bypass_project_or_cited_fact_changes(self):
        brief, expected, packet, refs = self.prepared()
        fact = brief["facts"][0]
        reviewed = self.service.review_draft(self.project["id"], brief["id"], {"text": brief["draft"]["text"], "evidence_refs": refs + [{"id": fact["id"], "supporting_quote": fact["supporting_quote"]}]})
        expected = {**expected, "expected_version": reviewed["draft"]["version"]}
        packet.update(expected)
        self.approve(reviewed, expected, packet)
        self.deployed_scan(brief["draft"]["text"])
        self.service.save_fact(self.project["id"], {**fact, "status": "retired"})
        state = self.service.get_brief(self.project["id"], brief["id"])["applicability"]
        self.assertIn("fact", state["change_types"])
        self.assertFalse(state["delivery_check_available"])
        with self.assertRaisesRegex(ValueError, "stale"):
            self.service.verify_publication(self.project["id"], brief["id"], {**expected, "accept_deployment_change": True, "reviewer": "Tester"})
        self.store.update_project(self.project["id"], {"brand": "Changed Brand"})
        self.assertIn("project", self.service.get_brief(self.project["id"], brief["id"])["applicability"]["change_types"])
        with self.assertRaisesRegex(ValueError, "stale"):
            self.service.record_live_render(self.project["id"], brief["id"], {**packet, "accept_deployment_change": True, "reviewer": "Tester"})

    def test_deployment_review_never_bypasses_project_only_change_or_missing_page(self):
        brief, expected, packet, refs = self.prepared()
        self.approve(brief, expected, packet)
        self.deployed_scan(brief["draft"]["text"])
        self.store.update_project(self.project["id"], {"brand": "Changed Brand"})
        state = self.service.get_brief(self.project["id"], brief["id"])["applicability"]
        self.assertEqual(set(state["change_types"]), {"target_page", "project"})
        self.assertFalse(state["delivery_check_available"])
        with self.assertRaisesRegex(ValueError, "stale"):
            self.service.verify_publication(self.project["id"], brief["id"], {**expected, "accept_deployment_change": True, "reviewer": "Tester"})
        self.store.update_project(self.project["id"], {"brand": self.project["brand"]})
        other = {**self.scan["pages"][0], "url": "https://quoteotter.example/unrelated"}
        scan, _ = self.store.create_site_scan({"url": "https://quoteotter.example/", "client_request_id": "missing-target", "crawl_mode": "full"})
        self.store.update_site_scan(scan["id"], {"status": "completed", "pages": [other]})
        state = self.service.get_brief(self.project["id"], brief["id"])["applicability"]
        self.assertEqual(state["change_types"], ["target_page"])
        self.assertFalse(state["delivery_check_available"])

    def test_failed_delivery_readback_records_no_deployment_attestation(self):
        brief, expected, packet, refs = self.prepared()
        self.approve(brief, expected, packet)
        self.deployed_scan(brief["draft"]["text"])
        self.service.fetcher = lambda url: {"url": url, "status_code": 200, "html": "<main>Different content</main>"}
        result = self.service.verify_publication(self.project["id"], brief["id"], {**expected, "accept_deployment_change": True, "reviewer": "Tester"})
        self.assertEqual(result["publication"]["status"], "partial")
        self.assertNotIn("deployment_change_review", result["publication"])
        self.assertFalse(result["applicability"]["delivery_verified"])

    def test_calculator_deployment_needs_current_live_packet_and_independent_readback(self):
        brief, expected, packet, refs = self.prepared(calculator=True)
        self.approve(brief, expected, packet)
        self.deployed_scan(brief["draft"]["text"])
        ack = {"accept_deployment_change": True, "reviewer": "Tester"}
        live = self.service.record_live_render(self.project["id"], brief["id"], {**packet, **ack})
        self.assertFalse(live["applicability"]["delivery_verified"])
        self.delivery_fetch(brief["draft"]["text"])
        checked = self.service.verify_publication(self.project["id"], brief["id"], {**expected, **ack})
        self.assertTrue(checked["applicability"]["delivery_verified"])
        self.assertEqual(checked["publication"]["functionality_status"], "verified")
        self.deployed_scan("Later page change", "calculator-later")
        self.assertFalse(self.service.get_brief(self.project["id"], brief["id"])["applicability"]["delivery_verified"])
        self.delivery_fetch(brief["draft"]["text"])
        reread = self.service.verify_publication(self.project["id"], brief["id"], {**expected, **ack})
        self.assertEqual(reread["publication"]["functionality_status"], "unknown")
        self.assertFalse(reread["applicability"]["delivery_verified"])

    def test_calculator_live_packet_and_independent_raw_readback_are_both_required(self):
        brief, expected, packet, refs = self.prepared(calculator=True)
        self.approve(brief, expected, packet)
        text = brief["draft"]["text"]
        self.service.fetcher = lambda url: {"url": url, "status_code": 200, "visible_text": text, "html": "<main><p>" + text + "</p><table><tr><td>factor</td></tr></table><a href=\"" + TARGET_URL + "\">Source</a><a href=\"/quotes\">Request a quote</a><form><input></form></main>"}
        partial = self.service.verify_publication(self.project["id"], brief["id"], {**expected, "url": TARGET_URL, "reported_published_date": "2026-10-15"})
        self.assertEqual(partial["publication"]["content_status"], "verified")
        self.assertEqual(partial["publication"]["structure_status"], "verified")
        self.assertEqual(partial["publication"]["functionality_status"], "unknown")
        self.assertEqual(partial["publication"]["status"], "partial")
        self.assertEqual(partial["publication"]["reported_published_date"], "2026-10-15")
        live = self.service.record_live_render(self.project["id"], brief["id"], packet)
        self.assertEqual(live["live_render_checks"][-1]["status"], "pass")
        verified = self.service.verify_publication(self.project["id"], brief["id"], {**expected, "url": TARGET_URL})
        self.assertEqual(verified["publication"]["status"], "verified")
        self.assertEqual(verified["publication"]["functionality_status"], "verified")
        for view in packet["viewports"]:
            view["interactions"] = []
        self.service.record_live_render(self.project["id"], brief["id"], packet)
        missing = self.service.verify_publication(self.project["id"], brief["id"], {**expected, "url": TARGET_URL})
        self.assertEqual(missing["publication"]["status"], "partial")
        for view in packet["viewports"]:
            view["final_url"] = "https://quoteotter.example/wrong"
        with self.assertRaisesRegex(ValueError, "target"):
            self.service.record_live_render(self.project["id"], brief["id"], packet)


if __name__ == "__main__":
    unittest.main()
