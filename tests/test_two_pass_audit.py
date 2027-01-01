from __future__ import annotations

import unittest

from sitescan import build_findings, page_from_document, url_key
from two_pass_audit import (
    classify_probe_surface,
    format_markdown_report,
    run_pass2_semantic,
)


def _page(url: str, html: str, index: int = 1, status: int = 200) -> dict:
    doc = {
        "url": url,
        "final_url": url,
        "status_code": status,
        "content_type": "text/html; charset=utf-8",
        "html": html,
    }
    return page_from_document(doc, url, index, {"example.com"})


class TwoPassAuditTests(unittest.TestCase):
    def test_build_findings_backward_compatible_two_args(self) -> None:
        html = (
            "<html><head><title>Backflow Testing Guide | Example</title>"
            "<meta property='og:image' content='https://example.com/hero.png'></head>"
            "<body><h1>Backflow Testing Guide</h1><p>" + ("word " * 320) + "</p></body></html>"
        )
        page = _page("https://example.com/guide/", html, 1)
        findings = build_findings([page], [])
        self.assertIsInstance(findings, list)
        self.assertEqual(page["og_image"], "https://example.com/hero.png")
        self.assertFalse(page["has_search_action"])

    def test_pass1_sitemap_noindex_and_canonical_mismatch(self) -> None:
        thank_you = _page(
            "https://example.com/thank-you",
            "<html><head><title>Thank You | Example</title><meta name='robots' content='noindex, follow'></head><body><h1>Thanks</h1><p>Done.</p></body></html>",
            1,
        )
        activity = _page(
            "https://example.com/activity",
            "<html><head><title>Activity | Example</title><link rel='canonical' href='https://example.com/'></head><body><h1>Activity</h1><p>" + ("log " * 20) + "</p></body></html>",
            2,
        )
        sitemap_keys = {url_key(thank_you["url"]), url_key(activity["url"])}
        findings = build_findings([thank_you, activity], [], sitemap_keys)
        titles = {f["title"]: f["severity"] for f in findings}
        self.assertEqual(titles.get("Sitemap URLs marked noindex"), "high")
        self.assertEqual(titles.get("Sitemap URLs canonicalize elsewhere"), "medium")

    def test_pass1_svg_og_image_search_action_and_thin_page(self) -> None:
        html = """
        <html>
          <head>
            <title>HVAC Services | Example</title>
            <meta property="og:image" content="/icon.svg">
            <script type="application/ld+json">
              {"@context":"https://schema.org","@type":"WebSite","name":"Example","potentialAction":{"@type":"SearchAction","target":"https://example.com/?q={s}"}}
            </script>
          </head>
          <body><h1>HVAC Services</h1><p>Short page description for testing thin content detection.</p></body>
        </html>
        """
        page = _page("https://example.com/hvac/", html, 1)
        self.assertTrue(page["has_search_action"])
        self.assertEqual(page["og_image"], "https://example.com/icon.svg")
        findings = build_findings([page], [])
        titles = {f["title"] for f in findings}
        self.assertIn("Non-raster SVG og:image observed", titles)
        self.assertIn("Retired SearchAction schema observed", titles)
        self.assertIn("Thin indexable pages observed (<300 words)", titles)

    def test_pass2_pricing_contradiction_detected(self) -> None:
        home = _page(
            "https://example.com/",
            "<html><head><title>AI Receptionist | Example</title></head><body><h1>AI Receptionist</h1><p>Starter is $49/mo and Business is $199/mo with a 7-day free trial.</p></body></html>",
            1,
        )
        pricing = _page(
            "https://example.com/terms",
            "<html><head><title>Terms | Example</title></head><body><h1>Terms</h1><p>Single part is $99/mo and full system is $349/mo after a 14-day free trial.</p></body></html>",
            2,
        )
        findings = run_pass2_semantic({"scan": {"url": "https://example.com/", "pages": [home, pricing]}})
        ids = {f["id"] for f in findings}
        self.assertIn("pricing-contradiction", ids)
        self.assertIn("trial-contradiction", ids)

    def test_pass2_review_gating_positive_and_negative(self) -> None:
        gated = _page(
            "https://example.com/review-booster",
            "<html><head><title>Review Booster | Example</title></head><body><h1>Review Booster</h1><p>Routes happy customers directly to Google Maps while routing critical feedback to an internal private form.</p></body></html>",
            1,
        )
        clean = _page(
            "https://example.com/review-booster",
            "<html><head><title>Review Booster | Example</title></head><body><h1>Review Booster</h1><p>Every customer receives the same public Google review link after a completed job. Direct SMS replies notify the owner.</p></body></html>",
            1,
        )
        gated_ids = {f["id"] for f in run_pass2_semantic({"scan": {"url": "https://example.com/", "pages": [gated]}})}
        clean_ids = {f["id"] for f in run_pass2_semantic({"scan": {"url": "https://example.com/", "pages": [clean]}})}
        self.assertIn("review-gating-risk", gated_ids)
        self.assertNotIn("review-gating-risk", clean_ids)

    def test_spa_soft_404_classification_and_markdown_report(self) -> None:
        self.assertEqual(
            classify_probe_surface(
                "/api/facts.json",
                {"status": 200, "content_type": "text/html; charset=utf-8", "body": "<!doctype html><html></html>"},
            ),
            "soft_404_html",
        )
        self.assertEqual(
            classify_probe_surface(
                "/api/facts.json",
                {"status": 200, "content_type": "application/json", "body": '{"facts": []}'},
            ),
            "ok_json",
        )
        md = format_markdown_report(
            {
                "url": "https://example.com/",
                "elapsed_seconds": 1.2,
                "pass1": {
                    "status": "completed",
                    "stopping_reason": "completed",
                    "pages_count": 2,
                    "probes": {"/api/facts.json": {"status": 200, "classification": "soft_404_html"}},
                    "ai_bots": {"GPTBot": {"status": 200}},
                    "findings": [{"severity": "high", "title": "Sitemap URLs marked noindex", "summary": "1 hit", "evidence": [{}]}],
                },
                "pass2": {
                    "findings": [{"severity": "high", "title": "Conflicting recurring pricing", "summary": "2 sets", "evidence": [{"url": "https://example.com/", "observed": "$49/mo"}]}],
                },
            }
        )
        self.assertIn("soft_404_html", md)
        self.assertIn("Pass 1 — Deterministic Findings", md)
        self.assertIn("Pass 2 — Semantic & Commercial Findings", md)


if __name__ == "__main__":
    unittest.main()
