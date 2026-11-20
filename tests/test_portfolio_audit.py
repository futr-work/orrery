import unittest
import json
from pathlib import Path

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

    def test_timestamped_public_observations_create_review_only_issue_drafts(self):
        item = property_record()
        item["scan"]["findings"] = []
        item["observations"] = [{
            "title": "No organization identity page in captured navigation",
            "category": "authority", "severity": "medium", "status": "supported_observation",
            "observed_at": "2026-11-09T13:00:00Z", "evidence_kind": "rendered_browser",
            "evidence": [{"url": "https://mediwells.example/", "observed": "Captured navigation"}],
            "proposed_action": "Add an organization identity page.",
            "verification_plan": "Render the page and inspect navigation.",
        }]
        report = build_portfolio_audit({"properties": [item]})
        self.assertEqual(report["priority_matrix"][0]["evidence_kind"], "rendered_browser")
        self.assertEqual(report["priority_matrix"][0]["observation_timestamp"], "2026-11-09T13:00:00Z")
        self.assertEqual(report["issue_drafts"][0]["repository"], "owner/mediwells")
        self.assertEqual(report["issue_drafts"][0]["status"], "draft_for_operator_review")

    def test_rejects_unreceipted_supplemental_observations(self):
        item = property_record()
        item["observations"] = [{"title": "Speculation"}]
        with self.assertRaisesRegex(ValueError, "observations require observed_at and evidence"):
            build_portfolio_audit({"properties": [item]})

    def test_checked_in_portfolio_receipts_and_handoff_are_bounded_and_complete(self):
        root = Path(__file__).resolve().parents[1]
        receipts = json.loads((root / "docs/audits/evidence-receipts-2026-11-09.json").read_text())
        report = (root / "docs/audits/portfolio-authority-audit-2026-11-09.md").read_text()
        self.assertEqual(len(receipts["receipts"]), 6)
        self.assertEqual({item["id"] for item in receipts["receipts"]}, {
            "scan_b7081fe33616922c", "scan_f215fdf6209e3eaf", "scan_37c5fc3ce688e052",
            "scan_aa7e1e32d80c6419", "scan_5cf13bca74ebbbed", "scan_236a5b50b0899208",
        })
        self.assertTrue(all(item["status"] == "partial" for item in receipts["receipts"]))
        callfinix = next(item for item in receipts["receipts"] if item["property"].startswith("CallFinix"))
        self.assertIsNone(callfinix["canonical_domain"])
        self.assertIn("not evidence", callfinix["identity_warning"])
        for domain in ("mediwells.com", "quoteotter.com", "assuredfinalexpense.com", "callexchange.io", "birthverse.com"):
            self.assertIn(domain, report)
        for section in ("Cross-portfolio priority matrix", "Bounded AI-answer and citation check",
                        "Site-specific follow-up issue drafts", "CallFinix"):
            self.assertIn(section, report)
        self.assertIn("unresolved: registry", report)
        self.assertIn("no GitHub issues were opened", report)


if __name__ == "__main__":
    unittest.main()
