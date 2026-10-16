import tempfile
import unittest

import orrery
import sitescan
from growth import GrowthService
from worker_integration import WorkerIntegrationService


QUOTE_DOMAIN = "quoteotter.example"
TARGET_URL = f"https://{QUOTE_DOMAIN}/blog/compare-home-insurance-quotes-apples-to-apples"


def page_from_html():
    html = """
    <html>
      <head>
        <title>Compare Home Insurance Quotes Apples to Apples</title>
        <meta name="description" content="Compare dwelling limits, deductibles, exclusions and claim service before choosing a policy.">
        <link rel="canonical" href="https://quoteotter.example/blog/compare-home-insurance-quotes-apples-to-apples">
      </head>
      <body>
        <main>
          <h1>Compare home insurance quotes apples to apples</h1>
          <p>Compare dwelling limits, deductibles, exclusions, endorsements, insurer financial strength and claim service before requesting quotes.</p>
          <table><tr><th>Factor</th><th>What to compare</th></tr><tr><td>Deductible</td><td>Wind, hail and all-peril amounts</td></tr></table>
        </main>
      </body>
    </html>
    """
    return sitescan.page_from_document({"html": html, "status_code": 200, "content_type": "text/html"}, TARGET_URL, 0, {QUOTE_DOMAIN}, {443})


class WorkerIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = orrery.MissionStore(orrery.Path(self.tmp.name))
        self.project = self.store.create_project({"name": "QuoteOtter", "brand": "QuoteOtter", "domain": QUOTE_DOMAIN, "scenario": "local"})
        scan, created = self.store.create_site_scan({"url": f"https://{QUOTE_DOMAIN}/", "client_request_id": "worker-scan", "crawl_mode": "full"})
        self.assertTrue(created)
        self.scan = self.store.update_site_scan(scan["id"], {
            "status": "completed",
            "completed_at": "2026-10-12T00:00:00Z",
            "pages": [page_from_html()],
            "progress": {"pages_scanned": 1, "requests": 1, "elapsed_seconds": 1},
            "coverage": {"complete": True, "checked": 1, "discovered": 1, "remaining": 0},
        })
        self.service = WorkerIntegrationService(self.store, GrowthService(self.store), fetcher=self.fake_fetch)

    def tearDown(self):
        self.tmp.cleanup()

    def fake_fetch(self, url):
        self.assertEqual(url, TARGET_URL)
        return {
            "status_code": 200,
            "html": f"<main><p>Direct answer Comparison table Proof block Next step Buyer checklist</p><table><tr><td>Factor</td></tr></table><a href=\"{TARGET_URL}\">Source</a><a href=\"/quotes\">Request a quote</a></main>",
            "visible_text": "Direct answer Compare home insurance quotes apples to apples by matching dwelling limits, deductibles and claim service. Comparison table Factor What to compare. Proof block QuoteOtter only uses licensed carrier quotes. Next step request a quote. Buyer checklist compare dwelling, deductible and claims service.",
        }

    def make_brief(self):
        fact = self.service.save_fact(self.project["id"], {
            "claim": "QuoteOtter uses licensed carrier quote sources.",
            "source_url": TARGET_URL,
            "supporting_quote": "licensed carrier quote sources",
            "availability": "released",
            "reviewer": "tester",
        })
        self.assertEqual(fact["version"], 1)
        return self.service.create_brief(self.project["id"], {
            "target_url": TARGET_URL,
            "buyer_intent": "Compare home insurance quotes apples to apples before requesting a quote",
            "client_request_id": "brief-1",
            "competitor_topics": [{"topic": "home insurance deductible comparison", "url": "https://competitor.example/home"}],
        })

    def test_fact_and_component_brief_freeze_sources_and_choose_add_section(self):
        brief = self.make_brief()
        self.assertEqual(brief["status"], "brief_ready")
        self.assertEqual(brief["topic_decision"]["decision"], "add_section")
        self.assertEqual(brief["facts"][0]["availability"], "released")
        self.assertTrue(brief["source_hash"])
        self.assertTrue(any(component["type"] == "table" for component in brief["component_plan"]))
        self.assertTrue(brief["evidence"])

        replay = self.service.create_brief(self.project["id"], {
            "target_url": TARGET_URL,
            "buyer_intent": "different request is ignored by idempotence",
            "client_request_id": "brief-1",
        })
        self.assertEqual(replay["id"], brief["id"])
        self.assertEqual(replay["source_hash"], brief["source_hash"])

    def test_draft_render_approval_and_publication_readback(self):
        brief = self.make_brief()
        draft_text = "Direct answer Compare home insurance quotes apples to apples by matching dwelling limits, deductibles and claim service. Comparison table Factor What to compare. Proof block QuoteOtter only uses licensed carrier quotes. Next step request a quote. Buyer checklist compare dwelling, deductible and claims service."
        reviewed = self.service.review_draft(self.project["id"], brief["id"], {
            "expected_source_hash": brief["source_hash"],
            "text": draft_text,
            "evidence_refs": [{"id": "e1", "supporting_quote": brief["evidence"][0]["quote"]}],
        })
        self.assertEqual(reviewed["draft"]["status"], "needs_render_review")
        self.assertFalse(any(check["status"] == "fail" for check in reviewed["draft"]["checks"]))

        render = self.service.record_render(self.project["id"], brief["id"], {
            "expected_source_hash": brief["source_hash"],
            "expected_hash": reviewed["draft"]["hash"],
            "expected_version": reviewed["draft"]["version"],
            "collector": "orrery-playwright",
            "viewports": [
                {"name": "desktop", "width": 1440, "height": 900, "final_url": TARGET_URL, "visible_text": draft_text, "tables": [{"headers": ["Factor", "What to compare"], "rows": [["Deductible", "Wind and hail"]]}], "links": [{"text": "Source", "url": TARGET_URL}, {"text": "request a quote", "url": "https://quoteotter.example/quotes"}], "horizontal_overflow_px": 0, "console_errors": []},
                {"name": "mobile", "width": 390, "height": 844, "final_url": TARGET_URL, "visible_text": draft_text, "tables": [{"headers": ["Factor", "What to compare"], "rows": [["Deductible", "Wind and hail"]]}], "links": [{"text": "Source", "url": TARGET_URL}, {"text": "request a quote", "url": "https://quoteotter.example/quotes"}], "horizontal_overflow_px": 0, "console_errors": []},
            ],
        })
        self.assertEqual(render["render_checks"][-1]["status"], "pass")

        approved = self.service.approve(self.project["id"], brief["id"], {
            "reviewer": "Tester",
            "adequacy_review": {"buyer_task_satisfied": True, "evidence_matches_claims": True, "cta_matches_goal": True},
            "expected_source_hash": brief["source_hash"],
            "expected_hash": reviewed["draft"]["hash"],
            "expected_version": reviewed["draft"]["version"],

        })
        self.assertEqual(approved["status"], "approved_for_site_worker")
        self.assertEqual(approved["approval"]["reviewer"], "Tester")

        published = self.service.verify_publication(self.project["id"], brief["id"], {
            "expected_source_hash": brief["source_hash"],
            "expected_hash": reviewed["draft"]["hash"],
            "expected_version": reviewed["draft"]["version"],
            "url": TARGET_URL,
        })
        self.assertEqual(published["publication"]["status"], "verified")
        self.assertEqual(published["publication"]["basis"], "safe public fetch readback; search ranking and conversion impact not claimed")

    def test_bad_draft_is_held_before_render_or_approval(self):
        brief = self.make_brief()
        held = self.service.review_draft(self.project["id"], brief["id"], {
            "expected_source_hash": brief["source_hash"],
            "text": "We save every homeowner $500 guaranteed.",
            "evidence_refs": [{"id": "e1", "supporting_quote": brief["evidence"][0]["quote"]}],
        })
        self.assertEqual(held["draft"]["status"], "held")
        self.assertTrue(any(check["id"] == "unsupported_numbers" and check["status"] == "fail" for check in held["draft"]["checks"]))
        with self.assertRaisesRegex(ValueError, "held drafts"):
            self.service.approve(self.project["id"], brief["id"], {
                "expected_source_hash": brief["source_hash"],
                "expected_hash": held["draft"]["hash"],
                "expected_version": held["draft"]["version"],
            })

    def test_render_and_publication_are_version_gated(self):
        brief = self.make_brief()
        reviewed = self.service.review_draft(self.project["id"], brief["id"], {
            "expected_source_hash": brief["source_hash"],
            "text": "Direct answer Compare home insurance quotes apples to apples. Comparison table. Proof block. Next step.",
            "evidence_refs": [{"id": "e1", "supporting_quote": brief["evidence"][0]["quote"]}],
        })
        with self.assertRaisesRegex(ValueError, "expected_hash"):
            self.service.record_render(self.project["id"], brief["id"], {
                "expected_source_hash": brief["source_hash"],
                "expected_hash": "wrong",
                "expected_version": reviewed["draft"]["version"],
                "viewports": [
                    {"name": "desktop", "visible_text": reviewed["draft"]["text"]},
                    {"name": "mobile", "visible_text": reviewed["draft"]["text"]},
                ],
            })
        with self.assertRaisesRegex(ValueError, "approved brief"):
            self.service.verify_publication(self.project["id"], brief["id"], {
                "expected_source_hash": brief["source_hash"],
                "expected_hash": reviewed["draft"]["hash"],
                "expected_version": reviewed["draft"]["version"],
                "url": TARGET_URL,
            })

    def test_missing_refs_and_one_viewport_structure_do_not_pass(self):
        brief = self.make_brief()
        missing_refs = self.service.review_draft(self.project["id"], brief["id"], {
            "expected_source_hash": brief["source_hash"],
            "text": "Direct answer with no citation. Comparison table. Proof block. Next step. Buyer checklist.",
        })
        self.assertEqual(missing_refs["draft"]["status"], "held")
        self.assertTrue(any(check["id"] == "evidence_refs" and check["status"] == "fail" for check in missing_refs["draft"]["checks"]))

        reviewed = self.service.review_draft(self.project["id"], brief["id"], {
            "expected_source_hash": brief["source_hash"],
            "text": "Direct answer with evidence. Comparison table. Proof block. Next step. Buyer checklist.",
            "evidence_refs": [{"id": brief["evidence"][0]["id"], "supporting_quote": brief["evidence"][0]["quote"]}],
        })
        partial = self.service.record_render(self.project["id"], brief["id"], {
            "expected_source_hash": brief["source_hash"],
            "expected_hash": reviewed["draft"]["hash"],
            "expected_version": reviewed["draft"]["version"],
            "viewports": [
                {"name": "desktop", "visible_text": reviewed["draft"]["text"], "tables": [{"rows": 1}], "links": [{"text": "Source", "url": TARGET_URL}, {"text": "Request a quote", "url": "https://quoteotter.example/quotes"}]},
                {"name": "mobile", "visible_text": reviewed["draft"]["text"], "links": [{"text": "Source", "url": TARGET_URL}, {"text": "Request a quote", "url": "https://quoteotter.example/quotes"}]},
            ],
        })
        self.assertEqual(partial["render_checks"][-1]["status"], "partial")
        self.assertTrue(any(check["id"].startswith("component_") and check["status"] == "warn" for check in partial["render_checks"][-1]["checks"]))

    def test_new_draft_invalidates_previous_render_approval_and_publication(self):
        brief = self.make_brief()
        first = self.service.review_draft(self.project["id"], brief["id"], {
            "expected_source_hash": brief["source_hash"],
            "text": "Direct answer Compare home insurance quotes apples to apples. Comparison table. Proof block. Next step. Buyer checklist.",
            "evidence_refs": [{"id": brief["evidence"][0]["id"], "supporting_quote": brief["evidence"][0]["quote"]}],
        })
        rendered = self.service.record_render(self.project["id"], brief["id"], {
            "expected_source_hash": brief["source_hash"],
            "expected_hash": first["draft"]["hash"],
            "expected_version": first["draft"]["version"],
            "viewports": [
                {"name": "desktop", "visible_text": first["draft"]["text"], "tables": [{"rows": 1}], "links": [{"text": "Source", "url": TARGET_URL}, {"text": "Request a quote", "url": "https://quoteotter.example/quotes"}]},
                {"name": "mobile", "visible_text": first["draft"]["text"], "tables": [{"rows": 1}], "links": [{"text": "Source", "url": TARGET_URL}, {"text": "Request a quote", "url": "https://quoteotter.example/quotes"}]},
            ],
        })
        self.assertEqual(rendered["render_checks"][-1]["status"], "pass")
        approved = self.service.approve(self.project["id"], brief["id"], {
            "reviewer": "Tester",
            "adequacy_review": {"buyer_task_satisfied": True, "evidence_matches_claims": True, "cta_matches_goal": True},
            "expected_source_hash": brief["source_hash"],
            "expected_hash": first["draft"]["hash"],
            "expected_version": first["draft"]["version"],
        })
        self.assertTrue(approved["approval"])

        second = self.service.review_draft(self.project["id"], brief["id"], {
            "expected_source_hash": brief["source_hash"],
            "text": "Direct answer revised with evidence. Comparison table revised. Proof block. Next step. Buyer checklist.",
            "evidence_refs": [{"id": brief["evidence"][0]["id"], "supporting_quote": brief["evidence"][0]["quote"]}],
        })
        self.assertEqual(second["draft"]["version"], 2)
        self.assertEqual(second["render_checks"], [])
        self.assertIsNone(second["approval"])
        self.assertIsNone(second["publication"])
        self.assertEqual(second["draft_history"][0]["hash"], first["draft"]["hash"])

    def test_publication_readback_does_not_verify_redirect_status_or_missing_raw_structure(self):
        brief = self.make_brief()
        draft_text = "Direct answer Compare home insurance quotes apples to apples. Comparison table. Proof block. Next step. Buyer checklist."
        reviewed = self.service.review_draft(self.project["id"], brief["id"], {
            "expected_source_hash": brief["source_hash"],
            "text": draft_text,
            "evidence_refs": [{"id": brief["evidence"][0]["id"], "supporting_quote": brief["evidence"][0]["quote"]}],
        })
        rendered = self.service.record_render(self.project["id"], brief["id"], {
            "expected_source_hash": brief["source_hash"],
            "expected_hash": reviewed["draft"]["hash"],
            "expected_version": reviewed["draft"]["version"],
            "viewports": [
                {"name": "desktop", "visible_text": draft_text, "tables": [{"rows": 1}], "links": [{"text": "Source", "url": TARGET_URL}, {"text": "Request a quote", "url": "https://quoteotter.example/quotes"}]},
                {"name": "mobile", "visible_text": draft_text, "tables": [{"rows": 1}], "links": [{"text": "Source", "url": TARGET_URL}, {"text": "Request a quote", "url": "https://quoteotter.example/quotes"}]},
            ],
        })
        self.assertEqual(rendered["render_checks"][-1]["status"], "pass")
        approved = self.service.approve(self.project["id"], brief["id"], {
            "reviewer": "Tester",
            "adequacy_review": {"buyer_task_satisfied": True, "evidence_matches_claims": True, "cta_matches_goal": True},
            "expected_source_hash": brief["source_hash"],
            "expected_hash": reviewed["draft"]["hash"],
            "expected_version": reviewed["draft"]["version"],
        })
        self.assertEqual(approved["status"], "approved_for_site_worker")

        self.service.fetcher = lambda url: {"status_code": 200, "url": "https://other.example/page", "html": f"<main><p>{draft_text}</p><table><tr><td>x</td></tr></table><a href='#'>Next step</a></main>"}
        redirected = self.service.verify_publication(self.project["id"], brief["id"], {
            "expected_source_hash": brief["source_hash"],
            "expected_hash": reviewed["draft"]["hash"],
            "expected_version": reviewed["draft"]["version"],
            "url": TARGET_URL,
        })
        self.assertEqual(redirected["publication"]["status"], "partial")
        self.assertFalse(redirected["publication"]["final_url_matches"])

        self.service.fetcher = lambda url: {"status_code": 500, "url": TARGET_URL, "html": f"<main><p>{draft_text}</p><table><tr><td>x</td></tr></table><a href='#'>Next step</a></main>"}
        bad_status = self.service.verify_publication(self.project["id"], brief["id"], {
            "expected_source_hash": brief["source_hash"],
            "expected_hash": reviewed["draft"]["hash"],
            "expected_version": reviewed["draft"]["version"],
            "url": TARGET_URL,
        })
        self.assertEqual(bad_status["publication"]["status"], "partial")
        self.assertEqual(bad_status["publication"]["http_status"], 500)

        self.service.fetcher = lambda url: {"status_code": 200, "url": TARGET_URL, "html": f"<main><p>{draft_text}</p><a href='#'>Next step</a></main>"}
        missing_structure = self.service.verify_publication(self.project["id"], brief["id"], {
            "expected_source_hash": brief["source_hash"],
            "expected_hash": reviewed["draft"]["hash"],
            "expected_version": reviewed["draft"]["version"],
            "url": TARGET_URL,
        })
        self.assertEqual(missing_structure["publication"]["status"], "partial")
        self.assertTrue(any(check["status"] == "warn" for check in missing_structure["publication"]["component_checks"]))

    def test_cross_domain_target_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "target_url"):
            self.service.create_brief(self.project["id"], {
                "target_url": "https://other.example/page",
                "buyer_intent": "compare home insurance quotes",
                "client_request_id": "wrong-domain",
            })

    def test_fact_id_collision_across_projects_is_rejected_and_history_preserves_old_record(self):
        other = self.store.create_project({"name": "Other", "brand": "Other", "domain": "other.example", "scenario": "local"})
        fact = self.service.save_fact(self.project["id"], {
            "id": "brand_fact",
            "claim": "QuoteOtter uses licensed carrier quote sources.",
            "source_url": TARGET_URL,
            "supporting_quote": "licensed carrier quote sources",
            "availability": "released",
            "reviewer": "tester",
        })
        updated = self.service.save_fact(self.project["id"], {
            "id": "brand_fact",
            "claim": "QuoteOtter uses reviewed carrier quote sources.",
            "source_url": TARGET_URL,
            "supporting_quote": "reviewed carrier quote sources",
            "availability": "released",
            "reviewer": "tester-2",
        })
        self.assertEqual(updated["version"], fact["version"] + 1)
        self.assertEqual(updated["history"][0]["claim"], fact["claim"])
        with self.assertRaisesRegex(ValueError, "another project"):
            self.service.save_fact(other["id"], {
                "id": "brand_fact",
                "claim": "Other claim",
                "source_url": "https://other.example/source",
                "supporting_quote": "Other claim",
                "availability": "released",
            })


if __name__ == "__main__":
    unittest.main()
