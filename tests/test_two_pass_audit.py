from __future__ import annotations

import unittest

from sitescan import build_findings, page_from_document, url_key
from two_pass_audit import (
    classify_probe_surface,
    format_markdown_report,
    run_pass1_deterministic,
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
        by_id = {f["id"]: f for f in findings}
        self.assertIn("pricing-divergence", by_id)
        self.assertEqual(by_id["pricing-divergence"]["severity"], "medium")
        self.assertIn("trial-divergence", by_id)
        self.assertEqual(by_id["trial-divergence"]["severity"], "medium")

    def test_pass2_pricing_and_trial_subset_no_false_positive(self) -> None:
        home = _page(
            "https://example.com/",
            "<html><head><title>AI Receptionist | Example</title></head><body><h1>AI Receptionist</h1><p>Starter starts at $49/mo with a 7-day free trial.</p></body></html>",
            1,
        )
        pricing = _page(
            "https://example.com/pricing",
            "<html><head><title>Pricing | Example</title></head><body><h1>Pricing</h1><p>Starter is $49/mo and Business is $199/mo. Choose a 7-day free trial or 14-day free trial.</p></body></html>",
            2,
        )
        findings = run_pass2_semantic({"scan": {"url": "https://example.com/", "pages": [home, pricing]}})
        ids = {f["id"] for f in findings}
        self.assertNotIn("pricing-divergence", ids)
        self.assertNotIn("trial-divergence", ids)

    def test_pass2_review_gating_positive_negated_and_clean(self) -> None:
        gated = _page(
            "https://example.com/review-booster",
            "<html><head><title>Review Booster | Example</title></head><body><h1>Review Booster</h1><p>Routes happy customers directly to Google Maps while routing critical feedback to an internal private form.</p></body></html>",
            1,
        )
        negated = _page(
            "https://example.com/policy",
            "<html><head><title>Review Policy | Example</title></head><body><h1>Review Policy</h1><p>We never route happy customers to Google Maps or avoid sending critical feedback to a private form.</p></body></html>",
            2,
        )
        clean = _page(
            "https://example.com/review-booster",
            "<html><head><title>Review Booster | Example</title></head><body><h1>Review Booster</h1><p>Every customer receives the same public Google review link after a completed job. Direct SMS replies notify the owner.</p></body></html>",
            3,
        )
        gated_findings = run_pass2_semantic({"scan": {"url": "https://example.com/", "pages": [gated]}})
        gated_by_id = {f["id"]: f for f in gated_findings}
        self.assertIn("review-gating-risk", gated_by_id)
        observed = gated_by_id["review-gating-risk"]["evidence"][0]["observed"]
        self.assertIn("happy customers directly to Google Maps", observed)
        self.assertIn("critical feedback to an internal private", observed)
        self.assertNotIn("co-occurs positive->Google", observed)

        negated_ids = {f["id"] for f in run_pass2_semantic({"scan": {"url": "https://example.com/", "pages": [negated]}})}
        clean_ids = {f["id"] for f in run_pass2_semantic({"scan": {"url": "https://example.com/", "pages": [clean]}})}
        self.assertNotIn("review-gating-risk", negated_ids)
        self.assertNotIn("review-gating-risk", clean_ids)

    def test_malformed_og_image_does_not_crash(self) -> None:
        html = (
            "<html><head><title>Safe Page | Example</title>"
            "<meta property='og:image' content='http://[invalid-ipv6'></head>"
            "<body><h1>Safe Page</h1><p>" + ("word " * 310) + "</p></body></html>"
        )
        page = _page("https://example.com/safe/", html, 1)
        self.assertEqual(page["og_image"], "")

    def test_missing_og_image_and_thin_page_boundary_and_exemption(self) -> None:
        p_299 = _page(
            "https://example.com/short-service",
            "<html><head><title>Short Service | Example</title></head><body><h1>Short Service</h1><p>"
            + ("word " * 294)
            + "</p></body></html>",
            1,
        )
        p_300 = _page(
            "https://example.com/full-service",
            "<html><head><title>Full Service | Example</title></head><body><h1>Full Service</h1><p>"
            + ("word " * 295)
            + "</p></body></html>",
            2,
        )
        privacy = _page(
            "https://example.com/privacy",
            "<html><head><title>Privacy | Example</title></head><body><h1>Privacy</h1><p>Short privacy note.</p></body></html>",
            3,
        )
        # Assert exact word counts around the 300-word boundary
        self.assertEqual(p_299["word_count"], 299)
        self.assertEqual(p_300["word_count"], 300)
        findings = build_findings([p_299, p_300, privacy], [])
        by_title = {f["title"]: f for f in findings}
        self.assertIn("Pages missing og:image metadata", by_title)
        self.assertIn("Thin indexable pages observed (<300 words)", by_title)
        thin_urls = {ev["url"] for ev in by_title["Thin indexable pages observed (<300 words)"]["evidence"]}
        self.assertEqual(thin_urls, {"https://example.com/short-service"})

    def test_classify_probe_surface_strict_checks(self) -> None:
        # /robots.txt
        self.assertEqual(
            classify_probe_surface("/robots.txt", {"status": 200, "content_type": "text/plain", "body": "User-agent: *\nAllow: /"}),
            "ok_text",
        )
        self.assertEqual(
            classify_probe_surface("/robots.txt", {"status": 200, "content_type": "text/plain", "body": "   \n"}),
            "empty",
        )
        self.assertEqual(
            classify_probe_surface("/robots.txt", {"status": 200, "content_type": "text/html", "body": "<!doctype html><html></html>"}),
            "soft_404_html",
        )
        # /sitemap.xml
        self.assertEqual(
            classify_probe_surface("/sitemap.xml", {"status": 200, "content_type": "application/xml", "body": "<urlset></urlset>"}),
            "ok_xml",
        )
        self.assertEqual(
            classify_probe_surface("/sitemap.xml", {"status": 200, "content_type": "application/xml", "body": "<sitemapindex></sitemapindex>"}),
            "ok_xml",
        )
        self.assertEqual(
            classify_probe_surface("/sitemap.xml", {"status": 200, "content_type": "text/html", "body": "<!doctype html><html></html>"}),
            "soft_404_html",
        )
        self.assertEqual(
            classify_probe_surface("/sitemap.xml", {"status": 200, "content_type": "application/xml", "body": "not xml"}),
            "invalid_xml",
        )
        # /llms.txt
        self.assertEqual(
            classify_probe_surface("/llms.txt", {"status": 200, "content_type": "text/plain", "body": "  "}),
            "empty",
        )
        self.assertEqual(
            classify_probe_surface("/llms.txt", {"status": 200, "content_type": "text/html", "body": "<!doctype html><html></html>"}),
            "soft_404_html",
        )
        self.assertEqual(
            classify_probe_surface("/llms.txt", {"status": 200, "content_type": "text/plain", "body": "# Example\n> Summary"}),
            "ok_text",
        )
        # /api/facts.json
        self.assertEqual(
            classify_probe_surface(
                "/api/facts.json",
                {"status": 200, "content_type": "application/json", "body": '{"facts": [', "truncated": True},
            ),
            "truncated_json",
        )
        self.assertEqual(
            classify_probe_surface(
                "/api/facts.json",
                {"status": 200, "content_type": "application/json", "body": '{"facts": [', "truncated": False},
            ),
            "invalid_json",
        )
        # /llm-info/
        self.assertEqual(
            classify_probe_surface(
                "/llm-info/",
                {"status": 200, "content_type": "text/html", "body": "<!doctype html><html><body><h1>Home</h1><p>Just some facts.</p></body></html>"},
            ),
            "possible_spa_fallback",
        )
        self.assertEqual(
            classify_probe_surface(
                "/llm-info/",
                {"status": 200, "content_type": "text/html", "body": "<!doctype html><html><body><h1>Acme LLM Facts</h1></body></html>"},
            ),
            "ok_html",
        )
        self.assertEqual(
            classify_probe_surface(
                "/llm-info/",
                {
                    "status": 200,
                    "content_type": "text/html",
                    "body": '<!doctype html><html><head><script type="application/ld+json">{"name":"Acme LLM Info"}</script></head><body></body></html>',
                },
            ),
            "ok_html",
        )
        self.assertEqual(
            classify_probe_surface(
                "/llm-info/",
                {"status": 200, "content_type": "text/html", "body": "<script>window.location.href='/lander';</script>"},
            ),
            "parked_redirect",
        )

    def test_exhausted_budget_skips_probes_cleanly(self) -> None:
        class _FakeScanner:
            def scan(self, start_url: str, limits: dict) -> dict:
                return {
                    "url": start_url,
                    "status": "partial",
                    "stopping_reason": "max_requests",
                    "progress": {"requests": limits["max_requests"]},
                    "pages": [],
                    "findings": [],
                }

        probe_calls: list[str] = []

        def _fake_probe(url: str, **kwargs) -> dict:
            probe_calls.append(url)
            return {"status": 200, "content_type": "text/plain", "body": "ok", "error": ""}

        pass1, _aux = run_pass1_deterministic(
            "https://example.com/",
            max_requests=5,
            max_seconds=30,
            scanner=_FakeScanner(),  # type: ignore[arg-type]
            probe_fn=_fake_probe,
        )
        self.assertEqual(probe_calls, [])
        self.assertTrue(all(info["classification"] == "skipped_budget" for info in pass1["probes"].values()))
        self.assertTrue(all(info["classification"] == "skipped_budget" for info in pass1["ai_bots"].values()))

    def test_exhausted_deadline_skips_probes_cleanly(self) -> None:
        class _FakeScanner:
            def scan(self, start_url: str, limits: dict) -> dict:
                return {
                    "url": start_url,
                    "status": "completed",
                    "stopping_reason": "completed",
                    "progress": {"requests": 1},
                    "pages": [],
                    "findings": [],
                }

        probe_calls: list[str] = []

        def _fake_probe(url: str, **kwargs) -> dict:
            probe_calls.append(url)
            return {"status": 200, "content_type": "text/plain", "body": "ok", "error": ""}

        pass1, _aux = run_pass1_deterministic(
            "https://example.com/",
            max_requests=20,
            max_seconds=0,
            scanner=_FakeScanner(),  # type: ignore[arg-type]
            probe_fn=_fake_probe,
        )
        self.assertEqual(probe_calls, [])
        self.assertTrue(all(info["classification"] == "skipped_budget" for info in pass1["probes"].values()))
        self.assertTrue(all(info["classification"] == "skipped_budget" for info in pass1["ai_bots"].values()))

    def test_robots_none_token_skipped_in_pass1_and_pass2(self) -> None:
        none_page = _page(
            "https://example.com/hidden-page",
            "<html><head><title>Example</title><meta name='robots' content='none'></head><body><h1>Hidden</h1><p>Short.</p></body></html>",
            1,
        )
        p1_findings = build_findings([none_page], [])
        p1_by_title = {f["title"]: f for f in p1_findings}
        self.assertIn("Noindex meta robots observed", p1_by_title)
        self.assertNotIn("Thin indexable pages observed (<300 words)", p1_by_title)
        self.assertNotIn("Pages missing og:image metadata", p1_by_title)

        p2_findings = run_pass2_semantic({"scan": {"url": "https://example.com/", "pages": [none_page]}})
        p2_ids = {f["id"] for f in p2_findings}
        self.assertNotIn("generic-titles", p2_ids)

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
