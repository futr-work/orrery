import unittest

from portfolio_audit import build_portfolio_audit


def property_record(name="MediWells", domain="mediwells.example", repository="owner/mediwells"):
    return {"name": name, "canonical_domain": domain, "owning_repository": repository,
            "priority_queries": ["best care navigation"], "competitors": ["Example Competitor"],
            "scan": {"id": "scan_mediwells", "url": "https://" + domain + "/",
                     "created_at": "2026-11-09T12:00:00Z", "status": "completed",
                     "collection_mode": "public-html", "coverage": {"complete": True},
                     "findings": [{"title": "Missing canonical", "category": "technical",
                                   "severity": "high", "status": "verified_observation",
                                   "impact_status": "unmeasured",
                                   "evidence": [{"url": "https://" + domain + "/care", "field": "canonical", "observed": ""}],
                                   "proposed_action": "Add a self-referencing canonical.",
                                   "verification_plan": "Re-crawl and render-check the page."}]}}


class PortfolioAuditTests(unittest.TestCase):
    def test_builds_ranked_pod_packet_and_keeps_access_gaps_explicit(self):
        unresolved = property_record("CallFinix", "callfinix.example", repository="")
        unresolved["owner_status"] = "unresolved"
        unresolved["scan"]["id"] = "scan_callfinix"
        report = build_portfolio_audit({"properties": [property_record(), unresolved]})
        self.assertEqual(report["target_pod"], "authority-seo-pod")
        self.assertEqual(report["evidence_ids"], ["scan_mediwells", "scan_callfinix"])
        self.assertEqual(report["priority_matrix"][0]["priority_class"], "blocking_defect")
        callfinix = next(a for a in report["priority_matrix"] if a["canonical_domain"] == "callfinix.example")
        self.assertEqual(callfinix["issue_draft_status"], "blocked_unresolved_repository")
        self.assertEqual(report["properties"][0]["assessment_gaps"]["rendered_structured_data"], "unknown_without_browser_or_rich_results_evidence")
        self.assertEqual(report["properties"][0]["assessment_gaps"]["ai_bot_access"], "unknown_without_explicit_user_agent_fetch_evidence")
        self.assertEqual(report["properties"][0]["ai_query_coverage"]["unobserved"], ["best care navigation"])

    def test_requires_matching_scan_and_explicit_repository_status(self):
        item = property_record(repository="")
        with self.assertRaisesRegex(ValueError, "owning_repository"):
            build_portfolio_audit({"properties": [item]})
        item["owner_status"] = "unresolved"
        item["scan"]["url"] = "https://other.example/"
        with self.assertRaisesRegex(ValueError, "does not match"):
            build_portfolio_audit({"properties": [item]})

    def test_ai_observations_are_bounded_and_require_receipt_fields(self):
        item = property_record()
        item["ai_observations"] = [{"query": "best care navigation", "surface": "consumer-chat",
                                    "observed_at": "2026-11-09T12:10:00Z",
                                    "evidence_urls": ["https://evidence.example/receipt"]}]
        report = build_portfolio_audit({"properties": [item]})
        self.assertEqual(report["properties"][0]["ai_query_coverage"]["unobserved"], [])
        item["ai_observations"] = [{"query": "best care navigation"}]
        with self.assertRaisesRegex(ValueError, "AI observations require"):
            build_portfolio_audit({"properties": [item]})


if __name__ == "__main__":
    unittest.main()
