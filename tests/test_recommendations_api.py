import copy
import json
import unittest

import sitescan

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


def rich_page_record(page_id, url, title, h1, html_body, *, canonical=None, meta=""):
    html = f"""
    <html>
      <head>
        <title>{title}</title>
        <meta name="description" content="{meta or title}">
        <link rel="canonical" href="{canonical or url}">
      </head>
      <body><main>{html_body}</main></body>
    </html>
    """
    record = sitescan.page_from_document({"html": html, "status_code": 200, "content_type": "text/html"}, url, 0, {QUOTE_DOMAIN}, {443})
    record["id"] = page_id
    return record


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
        local_url = f"https://{QUOTE_DOMAIN}/read/local-service-quotes/"
        roofing_url = f"https://{QUOTE_DOMAIN}/read/roofing-estimates/"
        newest = self.seed_scan(
            f"https://{QUOTE_DOMAIN}/read/",
            "quote-newest",
            completed_scan(
                f"https://{QUOTE_DOMAIN}/read/",
                [
                    rich_page_record(
                        "local_quotes",
                        local_url,
                        "Quote Comparison Guide | QuoteOtter",
                        "Compare Local Service Quotes by ZIP",
                        """
                        <h1>Compare Local Service Quotes by ZIP</h1>
                        <p>Compare local service quote options before sharing contact details.</p>
                        """,
                        canonical=f"https://{QUOTE_DOMAIN}/",
                        meta="Compare local service quotes by ZIP code before requesting help.",
                    ),
                    page_record(
                        "privacy",
                        f"https://{QUOTE_DOMAIN}/privacy/",
                        "Privacy Policy | QuoteOtter",
                        h1=["Privacy Policy"],
                        field_text="Legal and privacy route should not drive buyer investigations.",
                    ),
                    rich_page_record(
                        "roofing",
                        roofing_url,
                        "Quote Comparison Guide | QuoteOtter",
                        "Roofing Estimate Comparison Guide",
                        """
                        <h1>Roofing Estimate Comparison Guide</h1>
                        <p>Compare roofing estimates by scope, materials, warranty, insurance and timeline before calling contractors.</p>
                        <ul><li>Scope of work</li><li>Material grade</li><li>Warranty length</li><li>Start date</li></ul>
                        <table><tr><th>Criterion</th><th>What to verify</th></tr><tr><td>Warranty</td><td>Labor and manufacturer terms</td></tr></table>
                        <p>Confirm licensing with the <a href="https://licensing.example/roofing">state licensing board</a>.</p>
                        """,
                        meta="Compare roofing estimate terms, timelines and contractor fit.",
                    ),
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
        self.assertGreaterEqual(len(payload["actions"]), 2)

        action_blob = json.dumps(payload["actions"], sort_keys=True)
        self.assertIn(f"https://{QUOTE_DOMAIN}/read/local-service-quotes/", action_blob)
        self.assertIn("canonical", action_blob.lower())
        self.assertIn("duplicate", action_blob.lower())
        self.assertRegex(action_blob, r"(?i)(table|list|source|citation|evidence)")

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
        self.assertNotEqual(action["title"].strip().lower(), "compare local service quotes by zip")

        after_scan = self.server.server.store.get_site_scan(newest["id"])
        self.assertEqual(after_scan, before_scan)
        self.assertEqual(self.runner.dispatches, before_dispatches)


    def test_site_scan_get_derives_recommendations_on_read_only_copy(self):
        _old, newest = self.seed_quote_scans()
        before_scan = copy.deepcopy(self.server.server.store.get_site_scan(newest["id"]))
        self.assertNotIn("recommendations", before_scan)

        response = self.server.get(f"/api/site-scans/{newest['id']}")

        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        payload = response.json
        self.assertEqual(payload["id"], newest["id"])
        self.assertIn("recommendations", payload)
        self.assertEqual(payload["recommendations"]["source_scan_id"], newest["id"])
        self.assertEqual(payload["recommendations"]["domain"], QUOTE_DOMAIN)
        self.assertGreaterEqual(len(payload["recommendations"]["actions"]), 2)
        self.assertEqual(self.server.server.store.get_site_scan(newest["id"]), before_scan)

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
