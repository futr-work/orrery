import copy
import json
import unittest

from tests.test_scan_api import FakeSiteScanRunner, InProcessOrreryServer


QUOTE_DOMAIN = "quoteotter.example"
OTHER_DOMAIN = "competitor.example"


def page_record(page_id, url, title, h1=None, field_text=None):
    return {
        "id": page_id,
        "url": url,
        "status_code": 200,
        "collected_at": "2026-10-05T00:00:00Z",
        "title": title,
        "meta_description": field_text or f"{title} page description",
        "canonical": url,
        "meta_robots": "index,follow",
        "h1": h1 or [title],
        "h2": ["Compare options", "Request quotes"],
        "schema_types": ["Organization"],
        "jsonld_errors": [],
        "word_count": 180,
        "content_hash": f"hash-{page_id}",
        "text_excerpt": field_text or f"{title} helps buyers compare local service quote options with evidence.",
        "internal_links": [],
        "content_type": "text/html",
        "raw_html_only": True,
    }


def completed_scan(url, pages, findings=None, buyer_questions=None, suffix="scan"):
    return {
        "status": "completed",
        "completed_at": f"2026-10-05T00:0{suffix}:00Z" if str(suffix).isdigit() else "2026-10-05T00:00:00Z",
        "crawl_mode": "full",
        "coverage": {
            "complete": True,
            "discovered": len(pages),
            "checked": len(pages),
            "remaining": 0,
            "failed": 0,
            "blocked": 0,
            "skipped": 0,
            "sitemaps_checked": 1,
            "pending_urls": [],
            "failed_urls": [],
            "blocked_urls": [],
            "skipped_urls": [],
            "discovery_limited": False,
        },
        "progress": {"pages_scanned": len(pages), "requests": len(pages) + 2, "elapsed_seconds": 0.4},
        "pages": pages,
        "findings": findings or [],
        "buyer_questions": buyer_questions or [],
        "resources": [{"type": "sitemap", "url": url.rstrip("/") + "/sitemap.xml", "status": "http_200"}],
        "roles": [{"role": "Scanner", "status": "completed", "summary": f"Captured {len(pages)} pages."}],
        "warnings": [],
        "stopping_reason": "completed",
        "error": None,
        "project_hint": {"brand": "QuoteOtter", "domain": QUOTE_DOMAIN, "scenario": "local"},
    }


class RecommendationApiTests(unittest.TestCase):
    def setUp(self):
        self.runner = FakeSiteScanRunner(hold=True)
        self.server = InProcessOrreryServer(self, self.runner)
        self.server.start()
        self.quote_project = self.server.server.store.create_project(
            {"name": "QuoteOtter Fixture", "brand": "QuoteOtter", "domain": QUOTE_DOMAIN, "scenario": "local"}
        )
        self.other_project = self.server.server.store.create_project(
            {"name": "Competitor Fixture", "brand": "Competitor", "domain": OTHER_DOMAIN, "scenario": "local"}
        )

    def tearDown(self):
        self.server.cleanup()

    def seed_scan(self, url, request_id, record):
        scan, created = self.server.server.store.create_site_scan({"url": url, "client_request_id": request_id, "crawl_mode": "full"})
        self.assertTrue(created)
        return self.server.server.store.update_site_scan(scan["id"], record)

    def seed_quote_scans(self):
        old = self.seed_scan(
            f"https://{QUOTE_DOMAIN}/",
            "quote-old",
            completed_scan(
                f"https://{QUOTE_DOMAIN}/",
                [page_record("old_home", f"https://{QUOTE_DOMAIN}/", "Old Home Title")],
                suffix="1",
            ),
        )
        evidence = [
            {
                "page_id": "local_quotes",
                "url": f"https://{QUOTE_DOMAIN}/read/local-service-quotes/",
                "field": "h1",
                "observed": "Compare Local Service Quotes by ZIP",
            }
        ]
        newest = self.seed_scan(
            f"https://{QUOTE_DOMAIN}/read/",
            "quote-newest",
            completed_scan(
                f"https://{QUOTE_DOMAIN}/read/",
                [
                    page_record(
                        "local_quotes",
                        f"https://{QUOTE_DOMAIN}/read/local-service-quotes/",
                        "Compare Local Service Quotes by ZIP | QuoteOtter",
                        h1=["Compare Local Service Quotes by ZIP"],
                        field_text="QuoteOtter helps homeowners compare local service quotes by ZIP code before sharing contact details.",
                    ),
                    page_record(
                        "privacy",
                        f"https://{QUOTE_DOMAIN}/privacy/",
                        "Privacy Policy | QuoteOtter",
                        h1=["Privacy Policy"],
                        field_text="Legal and privacy route should not drive buyer investigations.",
                    ),
                    page_record(
                        "roofing",
                        f"https://{QUOTE_DOMAIN}/read/roofing-estimates/",
                        "Roofing Estimate Comparison Guide | QuoteOtter",
                        h1=["Roofing Estimate Comparison Guide"],
                        field_text="A guide to comparing roofing estimates, timelines and contractor fit.",
                    ),
                ],
                findings=[
                    {
                        "id": "finding_h1_quotes",
                        "category": "content",
                        "title": "Local quote comparison topic observed",
                        "severity": "info",
                        "status": "verified_observation",
                        "summary": "The scan captured a local service quote comparison page.",
                        "evidence": evidence,
                        "proposed_action": "Use this page topic as a real buyer investigation.",
                        "verification_plan": "Open the captured URL and compare the H1/title topic.",
                        "impact_status": "unmeasured",
                    }
                ],
                suffix="2",
            ),
        )
        self.seed_scan(
            f"https://{OTHER_DOMAIN}/read/",
            "other-domain",
            completed_scan(
                f"https://{OTHER_DOMAIN}/read/",
                [page_record("competitor_page", f"https://{OTHER_DOMAIN}/read/", "Competitor pricing claims")],
                suffix="3",
            ),
        )
        return old, newest

    def test_recommendations_use_newest_matching_domain_without_mutating_scan_or_dispatching(self):
        _old, newest = self.seed_quote_scans()
        before_scan = copy.deepcopy(self.server.server.store.get_site_scan(newest["id"]))
        before_dispatches = list(self.runner.dispatches)

        response = self.server.get(f"/api/projects/{self.quote_project['id']}/recommendations")

        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        payload = response.json
        self.assertEqual(payload["project_id"], self.quote_project["id"])
        self.assertEqual(payload["domain"], QUOTE_DOMAIN)
        self.assertEqual(payload["status"], "ready")
        self.assertEqual(payload["source_scan_id"], newest["id"])
        self.assertEqual(payload["evidence_mode"], "public-html")
        self.assertGreaterEqual(len(payload["investigations"]), 2)
        self.assertGreaterEqual(len(payload["actions"]), 1)

        first = payload["investigations"][0]
        self.assertRegex(first["question"], r"(?i)(compare|quotes|local|roofing)")
        self.assertNotRegex(first["question"], r"\[[^\]]+\]")
        self.assertIn("reason", first)
        self.assertIn("target_url", first)
        self.assertIn("topic_basis", first)
        self.assertTrue(first["evidence"])
        self.assertTrue({"page_id", "url", "field", "observed"}.issubset(first["evidence"][0]))
        self.assertNotIn("Competitor", json.dumps(payload))
        self.assertNotIn(OTHER_DOMAIN, json.dumps(payload))

        action = payload["actions"][0]
        self.assertTrue({"id", "title", "reason", "proposed_action", "verification_plan", "affected_urls", "evidence"}.issubset(action))
        self.assertTrue(action["affected_urls"])
        self.assertTrue(action["evidence"])

        after_scan = self.server.server.store.get_site_scan(newest["id"])
        self.assertEqual(after_scan, before_scan)
        self.assertEqual(self.runner.dispatches, before_dispatches)

    def test_recommendations_return_scan_needed_and_no_evidence_states(self):
        no_scan = self.server.get(f"/api/projects/{self.quote_project['id']}/recommendations")
        self.assertEqual(no_scan.status, 200, no_scan.body.decode("utf-8"))
        self.assertEqual(no_scan.json["status"], "scan_needed")
        self.assertEqual(no_scan.json["investigations"], [])
        self.assertEqual(no_scan.json["actions"], [])

        empty_scan = self.seed_scan(
            f"https://{QUOTE_DOMAIN}/empty/",
            "quote-empty",
            completed_scan(f"https://{QUOTE_DOMAIN}/empty/", [], suffix="4"),
        )
        no_evidence = self.server.get(f"/api/projects/{self.quote_project['id']}/recommendations")
        self.assertEqual(no_evidence.status, 200, no_evidence.body.decode("utf-8"))
        self.assertEqual(no_evidence.json["status"], "no_evidence")
        self.assertEqual(no_evidence.json["source_scan_id"], empty_scan["id"])
        self.assertEqual(no_evidence.json["investigations"], [])
        self.assertEqual(no_evidence.json["actions"], [])


if __name__ == "__main__":
    unittest.main()
