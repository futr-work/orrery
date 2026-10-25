import unittest

import sitescan
from citation_classifier import classify_citation_source, analyze_citation_gaps


class FakeFetcher:
    def __init__(self, documents):
        self.documents = documents
        self.requests = []

    def __call__(self, url, timeout_seconds=6, max_redirects=3, on_request=None):
        self.requests.append(url)
        if on_request:
            on_request(url)
        document = self.documents.get(url)
        if document is None:
            return {
                "url": url,
                "requested_url": url,
                "status_code": 404,
                "headers": {"content-type": "text/html; charset=utf-8"},
                "content_type": "text/html; charset=utf-8",
                "html": "<html><body><h1>Not Found</h1></body></html>",
                "text": "Not Found",
                "title": "Not Found",
            }
        if isinstance(document, Exception):
            raise document
        return dict(document)


def html_doc(url, body_html, status_code=200, content_type="text/html; charset=utf-8"):
    full_html = f"<!DOCTYPE html><html><head></head><body>{body_html}</body></html>" if "<html" not in body_html else body_html
    return {
        "url": url,
        "requested_url": url,
        "status_code": status_code,
        "headers": {"content-type": content_type},
        "content_type": content_type,
        "html": full_html,
        "text": full_html,
        "title": "",
    }


class OpenSeoAuditEngineTests(unittest.TestCase):
    def test_multiple_h1_and_images_missing_alt(self):
        root = "https://example.com/"
        fetcher = FakeFetcher({
            "https://example.com/robots.txt": html_doc("https://example.com/robots.txt", "", 404, "text/plain"),
            root: html_doc(
                root,
                """
                <title>Example Page With Valid Length Title Tag</title>
                <meta name="description" content="This is an accurate meta description that has between seventy and one hundred sixty characters.">
                <h1>First Headline</h1>
                <h1>Second Headline (Duplicate H1)</h1>
                <img src="/logo.png">
                <img src="/photo.jpg" alt="A valid descriptive photo">
                <a href="/pricing">Pricing</a>
                """
            ),
            "https://example.com/pricing": html_doc(
                "https://example.com/pricing",
                """
                <title>Pricing Plans For Teams and Enterprises</title>
                <meta name="description" content="Clear pricing tiers for small teams and expanding enterprises everywhere.">
                <h1>Pricing Plans</h1>
                <p>Detailed overview of software pricing packages and options.</p>
                <a href="/">Home</a>
                """
            ),
        })
        result = sitescan.SiteScanner(fetcher=fetcher).scan(root, {"max_pages": 3, "max_requests": 10})
        self.assertEqual(result["status"], "completed")

        finding_titles = [f["title"] for f in result["findings"]]
        self.assertIn("Multiple H1 headings observed", finding_titles)
        self.assertIn("Images missing alt text observed", finding_titles)

        h1_finding = next(f for f in result["findings"] if f["title"] == "Multiple H1 headings observed")
        self.assertEqual(h1_finding["category"], "content")
        self.assertEqual(h1_finding["severity"], "low")
        self.assertEqual(h1_finding["evidence"][0]["url"], root)

        alt_finding = next(f for f in result["findings"] if f["title"] == "Images missing alt text observed")
        self.assertEqual(alt_finding["category"], "content")
        self.assertEqual(alt_finding["severity"], "low")

    def test_heading_order_skips(self):
        root = "https://example.com/"
        fetcher = FakeFetcher({
            "https://example.com/robots.txt": html_doc("https://example.com/robots.txt", "", 404, "text/plain"),
            root: html_doc(
                root,
                """
                <title>Heading Hierarchy Test Page Example</title>
                <meta name="description" content="A comprehensive guide to understanding semantic HTML heading structures in depth.">
                <h1>Top Level Headline</h1>
                <h3>Skipped H2 To H3 Directly</h3>
                <p>Testing semantic structure skips across elements.</p>
                """
            ),
        })
        result = sitescan.SiteScanner(fetcher=fetcher).scan(root, {"max_pages": 2, "max_requests": 5})
        finding_titles = [f["title"] for f in result["findings"]]
        self.assertIn("Heading hierarchy order skips observed", finding_titles)
        skip_finding = next(f for f in result["findings"] if f["title"] == "Heading hierarchy order skips observed")
        self.assertIn("H1->H3", str(skip_finding["evidence"][0]["observed"]))

    def test_title_and_description_length_boundaries(self):
        root = "https://example.com/"
        fetcher = FakeFetcher({
            "https://example.com/robots.txt": html_doc("https://example.com/robots.txt", "", 404, "text/plain"),
            root: html_doc(
                root,
                """
                <title>This Title Is Way Too Long And Exceeds The Sixty Character Maximum Recommended Boundary For Search Engine Snippets</title>
                <meta name="description" content="Too short">
                <h1>Main Heading</h1>
                <p>Body paragraph with enough words to satisfy content length standards.</p>
                <a href="/short">Short</a>
                """
            ),
            "https://example.com/short": html_doc(
                "https://example.com/short",
                """
                <title>Tiny</title>
                <meta name="description" content="This is an extremely long meta description that goes on and on without stopping, easily exceeding one hundred and sixty characters in total length which guarantees search engine truncation in practical SERPs across desktop and mobile screens.">
                <h1>Short Title Page</h1>
                <p>Content for the short title page.</p>
                <a href="/">Home</a>
                """
            ),
        })
        result = sitescan.SiteScanner(fetcher=fetcher).scan(root, {"max_pages": 3, "max_requests": 10})
        finding_titles = [f["title"] for f in result["findings"]]
        self.assertIn("Page titles exceed recommended length", finding_titles)
        self.assertIn("Page titles shorter than recommended length", finding_titles)
        self.assertIn("Meta descriptions exceed recommended length", finding_titles)
        self.assertIn("Meta descriptions shorter than recommended length", finding_titles)

    def test_duplicate_meta_descriptions_and_duplicate_content(self):
        root = "https://example.com/"
        shared_desc = "Standard template description for all products across our entire enterprise catalog."
        shared_body = "<p>" + " ".join(["Identical visible body paragraph repeated word for word."] * 5) + "</p>"
        fetcher = FakeFetcher({
            "https://example.com/robots.txt": html_doc("https://example.com/robots.txt", "", 404, "text/plain"),
            root: html_doc(
                root,
                f"""
                <title>Shared Product Title For Catalog Page</title>
                <meta name="description" content="{shared_desc}">
                <h1>Shared Product Header</h1>
                {shared_body}
                <a href="/page-two">View Details</a>
                """
            ),
            "https://example.com/page-two": html_doc(
                "https://example.com/page-two",
                f"""
                <title>Shared Product Title For Catalog Page</title>
                <meta name="description" content="{shared_desc}">
                <h1>Shared Product Header</h1>
                {shared_body}
                <a href="/page-two">View Details</a>
                """
            ),
        })
        result = sitescan.SiteScanner(fetcher=fetcher).scan(root, {"max_pages": 3, "max_requests": 10})
        finding_titles = [f["title"] for f in result["findings"]]
        self.assertIn("Duplicate meta descriptions observed", finding_titles)
        self.assertIn("Duplicate page content observed", finding_titles)

    def test_broken_internal_links_and_server_error(self):
        root = "https://example.com/"
        fetcher = FakeFetcher({
            "https://example.com/robots.txt": html_doc("https://example.com/robots.txt", "", 404, "text/plain"),
            root: html_doc(
                root,
                """
                <title>Home Page With Links</title>
                <meta name="description" content="Valid meta description providing an accurate overview of service capabilities.">
                <h1>Homepage</h1>
                <a href="/broken-404">Broken Link</a>
                <a href="/error-500">Crashing Link</a>
                """
            ),
            "https://example.com/broken-404": html_doc("https://example.com/broken-404", "<h1>404 Not Found</h1>", 404),
            "https://example.com/error-500": html_doc("https://example.com/error-500", "<h1>500 Server Error</h1>", 500),
        })
        result = sitescan.SiteScanner(fetcher=fetcher).scan(root, {"max_pages": 4, "max_requests": 10})
        finding_titles = [f["title"] for f in result["findings"]]
        self.assertIn("Broken internal links observed", finding_titles)
        self.assertIn("Server error responses (5xx) observed", finding_titles)

    def test_javascript_rendering_suspected(self):
        root = "https://example.com/"
        fetcher = FakeFetcher({
            "https://example.com/robots.txt": html_doc("https://example.com/robots.txt", "", 404, "text/plain"),
            root: html_doc(
                root,
                """
                <title>React Single Page Application</title>
                <div id="root"></div>
                <noscript>You need JavaScript enabled to run this app.</noscript>
                """
            ),
        })
        result = sitescan.SiteScanner(fetcher=fetcher).scan(root, {"max_pages": 2, "max_requests": 5})
        finding_titles = [f["title"] for f in result["findings"]]
        self.assertIn("JavaScript rendering suspected on client-side container pages", finding_titles)

    def test_blocked_page_detection(self):
        root = "https://example.com/"
        fetcher = FakeFetcher({
            "https://example.com/robots.txt": html_doc("https://example.com/robots.txt", "", 404, "text/plain"),
            root: html_doc(
                root,
                """
                <title>Just a moment...</title>
                <div class="cf-browser-verification">Checking your browser before accessing example.com.</div>
                """,
                status_code=403,
            ),
        })
        result = sitescan.SiteScanner(fetcher=fetcher).scan(root, {"max_pages": 2, "max_requests": 5})
        finding_titles = [f["title"] for f in result["findings"]]
        self.assertIn("Crawler was blocked or rate limited", finding_titles)


class CitationClassifierTests(unittest.TestCase):
    def test_owned_page_classification(self):
        res = classify_citation_source("https://www.quoteotter.com/quotes", own_domain="quoteotter.com")
        self.assertEqual(res["category"], "owned_page")
        self.assertFalse(res["is_third_party"])
        self.assertFalse(res["is_actionable_gap"])

    def test_competitor_page_classification(self):
        res = classify_citation_source(
            "https://www.competitor-site.com/pricing",
            own_domain="quoteotter.com",
            competitor_domains=["competitor-site.com", "other.com"],
        )
        self.assertEqual(res["category"], "competitor_page")
        self.assertTrue(res["is_third_party"])
        self.assertTrue(res["is_actionable_gap"])

    def test_list_or_review_classification(self):
        # Known domain
        res_g2 = classify_citation_source("https://www.g2.com/categories/insurance-software", own_domain="quoteotter.com")
        self.assertEqual(res_g2["category"], "list_or_review")
        self.assertTrue(res_g2["is_actionable_gap"])

        # Path / title pattern
        res_blog = classify_citation_source(
            "https://someblog.org/best-home-insurance-tools-2026",
            title="The 10 Best Home Insurance Comparison Tools",
            own_domain="quoteotter.com",
        )
        self.assertEqual(res_blog["category"], "list_or_review")
        self.assertTrue(res_blog["is_actionable_gap"])

    def test_forum_or_community_classification(self):
        res_reddit = classify_citation_source("https://www.reddit.com/r/insurance/comments/123", own_domain="quoteotter.com")
        self.assertEqual(res_reddit["category"], "forum_or_community")
        self.assertTrue(res_reddit["is_actionable_gap"])

        res_forum = classify_citation_source("https://forum.insurancetalk.net/threads/1", own_domain="quoteotter.com")
        self.assertEqual(res_forum["category"], "forum_or_community")

    def test_reference_or_editorial_classification(self):
        res_wiki = classify_citation_source("https://en.wikipedia.org/wiki/Insurance", own_domain="quoteotter.com")
        self.assertEqual(res_wiki["category"], "reference_or_editorial")
        self.assertFalse(res_wiki["is_actionable_gap"])

        res_edu = classify_citation_source("https://business.mit.edu/research/pricing", own_domain="quoteotter.com")
        self.assertEqual(res_edu["category"], "reference_or_editorial")

    def test_gap_analysis(self):
        sources = [
            {"url": "https://www.g2.com/products/competitor/reviews", "title": "Competitor Reviews on G2"},
            {"url": "https://www.reddit.com/r/insurance/comments/best_tools", "title": "Best insurance tools discussion"},
            {"url": "https://www.competitor-site.com/home", "title": "Competitor Homepage"},
            {"url": "https://en.wikipedia.org/wiki/Auto_insurance", "title": "Auto Insurance Overview"},
        ]
        gaps = analyze_citation_gaps(sources, own_domain="quoteotter.com", competitor_domains=["competitor-site.com"])
        self.assertEqual(gaps["owned_coverage_status"], "absent")
        self.assertEqual(gaps["competitor_presence_status"], "present")
        self.assertEqual(gaps["breakdown"]["list_or_review"], 1)
        self.assertEqual(gaps["breakdown"]["forum_or_community"], 1)
        self.assertEqual(gaps["breakdown"]["competitor_page"], 1)
        self.assertEqual(len(gaps["gap_opportunities"]), 3)
        self.assertIn("Brand is absent from cited answers", gaps["summary"])


if __name__ == "__main__":
    unittest.main()
