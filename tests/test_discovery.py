import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import orrery
from discovery import DiscoveryService, GATE_FIELDS, normalize_url


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = orrery.MissionStore(Path(self.tmp.name))
        self.project = self.store.create_project({"name": "Test", "brand": "Test", "domain": "test.example", "scenario": "software"})
        self.pid = self.project["id"]
        self.service = DiscoveryService(self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def prospect(self, name="directory", **extra):
        return self.service.save_prospect(self.pid, {"url": "https://" + name + ".example/submit", "kind": "directory", **extra})

    def gates(self):
        return {k: {"status": "pass", "evidence_url": "https://directory.example/policy", "note": "Reviewed relevant evidence for " + k} for k in GATE_FIELDS}

    def review(self, item, gates=None):
        return self.service.review(self.pid, item["id"], {"expected_version": item["version"], "reviewer": "Owner", "gates": self.gates() if gates is None else gates})

    def approved(self):
        item = self.review(self.prospect())
        return self.service.approve(self.pid, {"items": [{"id": item["id"], "expected_version": item["version"]}], "reviewer": "Owner", "acknowledge": True})["prospects"][0]

    def snapshot(self, request, date="2026-10-01", value="10", **extra):
        return self.service.import_snapshot(self.pid, {"client_request_id": request, "observed_at": date, "source_url": "https://columbus.tools/", "metric_kind": "estimated_visits", "csv_text": "domain,value\ndirectory.example," + value + "\n", **extra})

    def test_normalization_and_cross_project_idempotency(self):
        a = self.prospect(url="https://DIRECTORY.example:443/submit?utm_source=x&b=2&a=1#frag")
        b = self.prospect(url="https://directory.example/submit?a=1&b=2")
        self.assertEqual(a, b)
        self.assertEqual(a["url"], "https://directory.example/submit?a=1&b=2")
        self.assertEqual(normalize_url("https://directory.example/x?gclid=123&fbclid=a&msclkid=b"), "https://directory.example/x")
        other = self.store.create_project({"name": "Other", "brand": "Other", "domain": "other.example", "scenario": "software"})
        c = self.service.save_prospect(other["id"], {"url": b["url"]})
        self.assertNotEqual(a["id"], c["id"])
        self.assertNotEqual(a["id"], self.prospect(account_alias="other-account")["id"])

    def test_unsafe_urls_and_secrets_rejected_without_fetching(self):
        bad = ["http://localhost/", "http://127.0.0.1/", "https://192.168.1.1/", "https://1.1.1.1/", "http://[::1]/", "https://foo.local/", "file:///tmp/a", "javascript:alert(1)", "https://user:pass@directory.example/", "https://directory.example/?access_token=abc", "https://directory.example/?email=private", "https://2130706433/"]
        for url in bad:
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.prospect(url=url)
        with self.assertRaises(ValueError):
            self.prospect(notes="password=secret")
        self.assertEqual(self.service.overview(self.pid)["prospects"], [])

    def test_queries_are_explicit_not_executed_and_comments_optional(self):
        query = self.service.queries(self.pid, {"topic": "insurance quotes", "market": "US"})
        self.assertEqual(query["executed_searches"], 0)
        self.assertEqual(len(query["queries"]), 5)
        self.assertTrue(all(x["url"].startswith("https://www.google.com/search?q=") for x in query["queries"]))
        comments = self.service.queries(self.pid, {"topic": "AI", "include_comments": True})["queries"][-1]
        self.assertTrue(comments["manual_only"])
        self.assertIn("not permission", comments["caveat"])

    def test_unknown_checks_cannot_be_approved(self):
        item = self.prospect()
        self.assertEqual(item["eligibility"]["status"], "requires_review")
        with self.assertRaises(ValueError):
            self.service.approve(self.pid, {"items": [{"id": item["id"], "expected_version": 1}], "reviewer": "Owner", "acknowledge": True})
        self.assertIsNone(self.service.overview(self.pid)["prospects"][0]["approval"])

    def test_gate_evidence_and_complete_shape_required(self):
        item = self.prospect()
        for gates in [{}, {**self.gates(), "extra": {}}, {**self.gates(), "relevance": {"status": "pass", "note": "No evidence"}}]:
            with self.assertRaises(ValueError):
                self.review(item, gates)
        self.assertEqual(self.service.overview(self.pid)["prospects"][0]["version"], 1)

    def test_failed_and_manual_only_gate_states(self):
        item = self.prospect()
        gates = self.gates();gates["reciprocal"]["status"] = "fail"
        item = self.review(item, gates)
        self.assertEqual(item["eligibility"]["status"], "ineligible")
        gates = self.gates();gates["automation"]["status"] = "manual_only"
        item = self.review(item, gates)
        self.assertEqual(item["eligibility"]["status"], "requires_manual")

    def test_approval_is_manual_only_version_bound_and_review_invalidates(self):
        item = self.approved()
        self.assertEqual(item["status"], "approved_for_manual_submission")
        self.assertEqual(item["approval"]["scope"], "manual_handoff_only")
        with self.assertRaises(ValueError):
            self.service.review(self.pid, item["id"], {"expected_version": 1, "reviewer": "Owner", "gates": self.gates()})
        reviewed = self.review(item)
        self.assertIsNone(reviewed["approval"])
        self.assertEqual(reviewed["events"][-2]["detail"]["approval"]["reviewer"], "Owner")
        self.assertEqual(reviewed["events"][-1]["detail"]["gates"], self.gates())

    def test_batch_limit_and_atomic_stale_rejection(self):
        a = self.review(self.prospect("one"));b = self.review(self.prospect("two"))
        with self.assertRaises(ValueError):
            self.service.approve(self.pid, {"items": [{"id": a["id"], "expected_version": a["version"]}, {"id": b["id"], "expected_version": 1}], "reviewer": "Owner", "acknowledge": True})
        self.assertTrue(all(x["approval"] is None for x in self.service.overview(self.pid)["prospects"]))
        with self.assertRaises(ValueError):
            self.service.approve(self.pid, {"items": [{"id": str(x), "expected_version": 1} for x in range(11)], "reviewer": "Owner", "acknowledge": True})
        with self.assertRaises(ValueError):
            self.service.approve(self.pid, {"items": [{"id": a["id"], "expected_version": a["version"]}], "reviewer": "Owner", "acknowledge": "true"})

    def test_outcome_requires_approval_and_published_evidence(self):
        item = self.prospect()
        with self.assertRaises(ValueError):
            self.service.outcome(self.pid, item["id"], {"expected_version": 1, "status": "submitted", "evidence_url": item["url"], "note": "Receipt"})
        item = self.approved()
        with self.assertRaises(ValueError):
            self.service.outcome(self.pid, item["id"], {"expected_version": item["version"], "status": "published", "evidence_url": item["url"], "note": "Live"})

    def test_unknown_outcome_cannot_be_resubmitted_but_can_be_resolved(self):
        item = self.approved()
        item = self.service.outcome(self.pid, item["id"], {"expected_version": item["version"], "status": "outcome_unknown", "evidence_url": item["url"], "note": "No receipt"})
        with self.assertRaises(ValueError):
            self.service.outcome(self.pid, item["id"], {"expected_version": item["version"], "status": "submitted", "evidence_url": item["url"], "note": "Click again"})
        with self.assertRaises(ValueError):
            self.service.outcome(self.pid, item["id"], {"expected_version": item["version"], "status": "awaiting_approval", "evidence_url": item["url"], "note": "No receipt"})
        item = self.service.outcome(self.pid, item["id"], {"expected_version": item["version"], "status": "published", "evidence_url": "https://directory.example/product/test", "public_url": "https://directory.example/product/test", "note": "Found public listing", "anchor": "Test", "rel": "nofollow"})
        self.assertEqual(item["status"], "published")
        self.assertEqual(item["outcome"]["provenance"], "operator_reported_not_independently_verified")
        item = self.review(item)
        self.assertIsNone(item["approval"])
        with self.assertRaises(ValueError):
            self.service.approve(self.pid, {"items": [{"id": item["id"], "expected_version": item["version"]}], "reviewer": "Owner", "acknowledge": True})

    def test_product_identity_change_blocks_new_outcomes(self):
        item = self.approved()
        self.store.update_project(self.pid, {**self.project, "brand": "Changed"})
        with self.assertRaises(ValueError):
            self.service.outcome(self.pid, item["id"], {"expected_version": item["version"], "status": "submitted", "evidence_url": item["url"], "note": "Receipt"})

    def test_inspect_is_explicit_bounded_and_does_not_infer_quality(self):
        item = self.review(self.prospect())
        calls = []
        def fetch(url, **kwargs):
            calls.append((url, kwargs));return {"url": url, "status_code": 200}
        self.service.fetcher = fetch
        item = self.service.inspect(self.pid, {"items": [{"id": item["id"], "expected_version": item["version"]}]})["prospects"][0]
        self.assertEqual(len(calls), 1)
        self.assertEqual(item["inspection"]["status"], "reachable")
        self.assertFalse(item["inspection"]["quality_verified"])
        self.assertEqual(item["eligibility"]["status"], "requires_review")
        self.assertLessEqual(calls[0][1]["on_request"](item["url"]), 6)
        self.service.overview(self.pid)
        self.assertEqual(len(calls), 1)

    def test_inspect_manual_redirect_block_and_failure_classes(self):
        for status, final, expected in [(403, "https://directory.example/submit", "requires_manual"), (200, "https://changed.example/", "requires_manual"), (404, "https://directory.example/submit", "unavailable")]:
            item = self.prospect(str(status) + expected.replace("_", "-"))
            self.service.fetcher = lambda url, **kwargs: {"url": final if status == 200 else url, "status_code": status}
            result = self.service.inspect(self.pid, {"items": [{"id": item["id"], "expected_version": 1}]})["prospects"][0]
            self.assertEqual(result["inspection"]["status"], expected)
        self.service.fetcher = lambda *a, **kw: (_ for _ in ()).throw(ValueError("credentials=do not echo"))
        item = self.prospect("failed")
        result = self.service.inspect(self.pid, {"items": [{"id": item["id"], "expected_version": 1}]})["prospects"][0]
        self.assertEqual(result["inspection"]["status"], "unknown")
        self.assertNotIn("credentials=", str(result))

    def test_network_does_not_hold_lock_and_stale_response_cannot_overwrite(self):
        item = self.prospect()
        def fetch(url, **kwargs):
            self.assertFalse(self.store._lock._is_owned())
            self.review(item)
            return {"url": url, "status_code": 200}
        self.service.fetcher = fetch
        result = self.service.inspect(self.pid, {"items": [{"id": item["id"], "expected_version": 1}]})["prospects"][0]
        self.assertEqual(result["version"], 2)
        self.assertEqual(result["eligibility"]["status"], "eligible")
        self.assertIsNone(result["inspection"])

    def test_estimate_snapshot_comparison_and_zero_baseline(self):
        base = self.snapshot("base", value="0")
        follow = self.snapshot("next", "2026-10-02", "20")
        self.assertEqual(follow["comparison"]["baseline_id"], base["id"])
        self.assertEqual(follow["comparison"]["items"][0]["delta"], 20)
        self.assertIsNone(follow["comparison"]["items"][0]["percent_change"])
        self.assertEqual(follow["provenance"], "user_imported_estimate")
        self.assertFalse(follow["revenue_verified"])
        self.assertEqual(self.snapshot("next", value="999"), follow)

    def test_incompatible_or_earlier_snapshot_is_not_compared(self):
        self.snapshot("a", "2026-10-10")
        self.assertIsNone(self.snapshot("b", "2026-10-01")["comparison"]["baseline_id"])
        self.assertIsNone(self.snapshot("c", "2026-10-11", metric_kind="payment_intent_visits")["comparison"]["baseline_id"])
        self.assertIsNone(self.snapshot("d", "2026-10-11", source_url="https://other.example/")["comparison"]["baseline_id"])

    def test_invalid_snapshot_rejected_atomically(self):
        for value in ["nan", "inf", "-1", "text", "1e999"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.snapshot(value, value=value)
        for csv_text in ["domain,value\na.example,10\na.example,20", "domain,value\na.example,10,extra", "domain,value\na.example", "domain,value\n", "domain,value\n" + "a.example,1\n"*201]:
            with self.assertRaises(ValueError):
                self.snapshot("invalid", csv_text=csv_text)
        self.assertEqual(self.service.overview(self.pid)["snapshots"], [])

    def test_redirects_share_the_ten_request_budget_and_concurrency_is_bounded(self):
        items = [self.prospect(f"site-{i}") for i in range(5)]
        dispatched = []
        def fetch(url, **kwargs):
            with self.assertRaisesRegex(ValueError, "already running"):
                self.service.inspect(self.pid, {"items": [{"id": items[0]["id"], "expected_version": 1}]})
            for step in range(4):
                kwargs["on_request"](url)
                dispatched.append((url, step))
            return {"url": url, "status_code": 200}
        self.service.fetcher = fetch
        result = self.service.inspect(self.pid, {"items": [{"id": x["id"], "expected_version": x["version"]} for x in items]})
        self.assertEqual(len(dispatched), 10)
        self.assertEqual(result["requests"], 10)
        self.assertEqual(result["request_cap"], 10)
        self.assertIn("not requested", result["prospects"][-1]["inspection"]["reason"])

    def test_derived_numeric_overflow_rejected_without_writing(self):
        self.snapshot("base-tiny", value="1e-308")
        with self.assertRaisesRegex(ValueError, "finite numeric range"):
            self.snapshot("overflow", "2026-10-02", "1e308")
        self.assertEqual(len(self.service.overview(self.pid)["snapshots"]), 1)

    def test_restart_and_exports_preserve_ledger_and_unknowns(self):
        item = self.approved();snapshot = self.snapshot("a")
        service = DiscoveryService(orrery.MissionStore(Path(self.tmp.name)))
        state = service.overview(self.pid)
        self.assertEqual(state["prospects"][0], item)
        self.assertEqual(state["snapshots"][0], snapshot)
        self.assertFalse(state["capabilities"]["automatic_submission"])
        export = service.export_markdown(self.pid)
        self.assertIn("not revenue", export)
        self.assertIn("manual_handoff_only", export)
        self.assertIn(item["url"], export)


if __name__ == "__main__":
    unittest.main()
