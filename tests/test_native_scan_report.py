import json
import unittest
from contextlib import closing

from scan_report import render_scan_report
from tests import test_worker_api as worker_api


class NativeScanReportTests(unittest.TestCase):
    setUp = worker_api.WorkerApiTests.setUp
    tearDown = worker_api.WorkerApiTests.tearDown
    request = worker_api.WorkerApiTests.request
    get = worker_api.WorkerApiTests.get
    post = worker_api.WorkerApiTests.post

    def seed_disconnected_scan(self):
        root = "https://quoteotter.example/"
        urls = [root, root + "hub", root + "guides/a", root + "guides/b"]
        links = [[urls[1]], [urls[0]], [urls[3]], [urls[2]]]
        pages = [{"id": f"page{i}", "url": url, "status_code": 200, "title": f"Unique page {i}", "canonical": url, "meta_description": "A clear description.", "h1": [f"Page {i}"], "h2": [], "word_count": 100,
                  "internal_links": links[i], "internal_link_count": len(links[i]), "internal_links_truncated": False,
                  "content_evidence": {"scope": "main_or_article", "coverage": "full", "word_count": 100, "paragraphs": [{"section": "", "excerpt": "A recorded paragraph with a distinct useful purpose.", "scope": "main_or_article"}], "external_source_count": 0, "external_sources_truncated": False, "table_count": 0, "list_item_count": 0}} for i, url in enumerate(urls)]
        scan, _ = self.server.store.create_site_scan({"url": root, "crawl_mode": "full", "client_request_id": "native-review"})
        self.server.store.update_site_scan(scan["id"], {"status": "completed", "completed_at": "2026-10-18T00:00:00Z", "crawl_mode": "full", "pages": pages, "findings": [], "warnings": [], "buyer_questions": [], "resources": [], "roles": [], "coverage": {"complete": True, "checked": 4, "discovered": 4, "remaining": 0, "failed": 0, "blocked": 0, "skipped": 0}, "progress": {"pages_scanned": 4, "requests": 6, "elapsed_seconds": .2}, "stopping_reason": "completed"})
        return scan["id"]

    def raw_records(self):
        with closing(self.server.store._connect()) as conn:
            return [tuple(row) for row in conn.execute("SELECT * FROM site_scans ORDER BY rowid")]

    def test_saved_scan_get_derives_navigation_actions_without_rewriting_evidence(self):
        scan_id = self.seed_disconnected_scan()
        before = self.raw_records()
        result = self.get(f"/api/site-scans/{scan_id}")
        self.assertEqual(result.status, 200, result.json)
        advice = result.json["recommendations"]
        self.assertEqual(advice["analysis_depth"]["navigation"]["reachable"], 2)
        self.assertEqual(advice["analysis_depth"]["navigation"]["disconnected"], 2)
        self.assertTrue(any(item.get("kind") == "navigation_reachability" for item in advice["actions"]))
        self.assertIn("Live answer-engine visibility", advice["analysis_depth"]["not_run"])
        self.assertEqual(before, self.raw_records())
        again = self.get(f"/api/site-scans/{scan_id}").json
        self.assertEqual(advice, again["recommendations"])

    def test_html_and_markdown_exports_use_same_native_analysis_and_remain_read_only(self):
        scan_id = self.seed_disconnected_scan()
        before = self.raw_records()
        html_report = self.get(f"/api/site-scans/{scan_id}/export?format=html")
        self.assertEqual(html_report.status, 200)
        body = html_report.body.decode()
        self.assertIn("What Orrery checked", body)
        self.assertIn("disconnected captured page group", body)
        self.assertIn("2 reachable; 2 without a path", body)
        self.assertIn("default-src 'none'", html_report.headers["Content-Security-Policy"])
        self.assertIn("text/html", html_report.headers["Content-Type"])
        md = self.get(f"/api/site-scans/{scan_id}/export?format=markdown")
        self.assertEqual(md.status, 200)
        self.assertIn("## What Orrery checked", md.body.decode())
        self.assertIn("reachable: 2; disconnected: 2", md.body.decode())
        exported = self.get(f"/api/site-scans/{scan_id}/export?format=json")
        self.assertEqual(exported.json["recommendations"]["analysis_depth"]["navigation"]["disconnected"], 2)
        self.assertEqual(before, self.raw_records())

    def test_unknown_navigation_does_not_become_a_clean_or_complete_report(self):
        body = render_scan_report({"id": "scan", "url": "https://example.com/", "status": "completed", "pages": [], "recommendations": {}})
        self.assertIn("Reachability not established", body)
        self.assertIn("Incomplete or unknown crawl coverage", body)
        self.assertIn("Review the unchecked areas", body)

    def test_active_reports_do_not_claim_completed_findings(self):
        body = render_scan_report({"id": "scan", "url": "https://example.com/", "status": "running", "pages": [], "recommendations": {"actions": [{"title": "Do not show this yet"}]}})
        self.assertIn("Crawl in progress", body)
        self.assertNotIn("Do not show this yet", body)

    def test_site_text_is_escaped_and_non_http_links_are_not_activated(self):
        body = render_scan_report({"id": "scan", "url": "https://example.com/", "status": "completed", "pages": [{"url": "javascript:alert(1)", "title": '<img src=x onerror="alert(1)">'}], "recommendations": {}})
        self.assertNotIn('<img src=x', body)
        self.assertNotIn('href="javascript:', body)
        self.assertIn('&lt;img', body)


if __name__ == "__main__":
    unittest.main()
