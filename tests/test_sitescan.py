import unittest

import sitescan


class FakeFetcher:
    def __init__(self, documents):
        self.documents = documents
        self.requests = []

    def __call__(self, url, timeout_seconds=6, max_redirects=3, on_request=None):
        self.requests.append(url)
        if on_request:
            on_request(url)
        document = self.documents[url]
        if isinstance(document, Exception):
            raise document
        if "redirect_to" in document:
            target = document["redirect_to"]
            if on_request:
                on_request(target)
            redirected = dict(self.documents[target])
            redirected.setdefault("requested_url", url)
            redirected["url"] = target
            return redirected
        return dict(document)


def html_doc(url, html, status_code=200, content_type="text/html; charset=utf-8"):
    return {
        "url": url,
        "requested_url": url,
        "status_code": status_code,
        "headers": {"content-type": content_type},
        "content_type": content_type,
        "html": html,
        "text": html,
        "title": "",
    }


class SiteScanUrlTests(unittest.TestCase):
    def test_normalize_scan_url_strips_query_fragment_and_rejects_unsafe_hosts(self):
        self.assertEqual(
            sitescan.normalize_scan_url("https://Example.com/path?utm=1#section"),
            "https://example.com/path",
        )

        for value in [
            "https://user:pass@example.com",
            "http://localhost:8080",
            "http://127.0.0.1",
            "http://10.0.0.5/private",
            "ftp://example.com",
        ]:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    sitescan.normalize_scan_url(value)


class SiteScannerFixtureTests(unittest.TestCase):
    def test_scan_extracts_metadata_schema_findings_and_grounded_questions(self):
        root = "https://example.com/"
        fetcher = FakeFetcher(
            {
                "https://example.com/robots.txt": html_doc(
                    "https://example.com/robots.txt",
                    "",
                    status_code=404,
                    content_type="text/plain",
                ),
                root: html_doc(
                    root,
                    """
                    <html><head>
                      <title>Example Brand | Field Service Software</title>
                      <meta name="description" content="Dispatch planning for field teams.">
                      <meta name="robots" content="index,follow">
                      <link rel="canonical" href="https://example.com/">
                      <script type="application/ld+json">{"@context":"https://schema.org","@type":"SoftwareApplication","name":"Example Brand"}</script>
                    </head><body>
                      <h1>Dispatch planning for field teams</h1>
                      <h2>Automated scheduling</h2>
                      <p>Example Brand helps field teams plan routes and explain service windows.</p>
                      <a href="/pricing">Pricing</a>
                    </body></html>
                    """,
                ),
                "https://example.com/pricing": html_doc(
                    "https://example.com/pricing",
                    "<title>Pricing</title><h1>Pricing</h1><p>Plans for Example Brand.</p>",
                ),
            }
        )

        result = sitescan.SiteScanner(fetcher=fetcher).scan(
            root,
            {"max_pages": 3, "max_requests": 10, "max_seconds": 30},
        )
        page = next(page for page in result["pages"] if page["url"] == root)

        self.assertEqual(result["status"], "completed")
        self.assertEqual(page["title"], "Example Brand | Field Service Software")
        self.assertEqual(page["meta_description"], "Dispatch planning for field teams.")
        self.assertEqual(page["canonical"], "https://example.com/")
        self.assertIn("SoftwareApplication", page["schema_types"])
        self.assertEqual(page["raw_html_only"], True)
        self.assertNotIn("html", page)
        self.assertGreater(page["word_count"], 5)
        self.assertTrue(page["content_hash"])
        self.assertGreater(len(result["findings"]), 0)
        for finding in result["findings"]:
            self.assertEqual(finding["status"], "verified_observation")
            self.assertEqual(finding["impact_status"], "unmeasured")
            self.assertGreater(len(finding["evidence"]), 0)
        self.assertGreater(len(result["buyer_questions"]), 0)
        page_urls = {item["url"] for item in result["pages"]}
        for question in result["buyer_questions"]:
            self.assertTrue(set(question["evidence_urls"]).issubset(page_urls))

    def test_robots_disallow_is_respected_for_orrery_bot(self):
        root = "https://example.com/"
        fetcher = FakeFetcher(
            {
                "https://example.com/robots.txt": html_doc(
                    "https://example.com/robots.txt",
                    "User-agent: OrreryMVP\nDisallow: /private\n\nUser-agent: *\nDisallow:",
                    content_type="text/plain",
                ),
                root: html_doc(
                    root,
                    '<title>Home</title><h1>Home</h1><a href="/private">Private</a><a href="/allowed">Allowed</a>',
                ),
                "https://example.com/allowed": html_doc(
                    "https://example.com/allowed",
                    "<title>Allowed</title><h1>Allowed page</h1>",
                ),
                "https://example.com/private": html_doc(
                    "https://example.com/private",
                    "<title>Private</title><h1>Private page</h1>",
                ),
            }
        )

        result = sitescan.SiteScanner(fetcher=fetcher).scan(
            root,
            {"max_pages": 5, "max_requests": 10, "max_seconds": 30},
        )
        urls = {page["url"] for page in result["pages"]}

        self.assertIn("https://example.com/allowed", urls)
        self.assertNotIn("https://example.com/private", urls)
        self.assertTrue(any("robots" in warning.lower() for warning in result["warnings"]))

    def test_unavailable_robots_yields_incomplete_result_without_bypass(self):
        root = "https://example.com/"
        fetcher = FakeFetcher(
            {
                "https://example.com/robots.txt": html_doc(
                    "https://example.com/robots.txt",
                    "temporarily unavailable",
                    status_code=503,
                    content_type="text/plain",
                ),
                root: html_doc(root, "<title>Home</title><h1>Home</h1>"),
            }
        )

        result = sitescan.SiteScanner(fetcher=fetcher).scan(
            root,
            {"max_pages": 5, "max_requests": 10, "max_seconds": 30},
        )

        self.assertIn(result["status"], {"partial", "failed"})
        self.assertTrue(any("robots" in warning.lower() for warning in result["warnings"]))
        self.assertEqual(result["progress"]["pages_scanned"], 0)

    def test_cross_site_links_and_redirect_destinations_are_not_crawled(self):
        root = "https://example.com/"
        fetcher = FakeFetcher(
            {
                "https://example.com/robots.txt": html_doc(
                    "https://example.com/robots.txt",
                    "",
                    status_code=404,
                    content_type="text/plain",
                ),
                root: html_doc(
                    root,
                    '<title>Home</title><h1>Home</h1><a href="/about">About</a><a href="https://other.example/page">Other</a><a href="/old">Old</a>',
                ),
                "https://example.com/about": html_doc(
                    "https://example.com/about",
                    "<title>About</title><h1>About</h1>",
                ),
                "https://example.com/old": {"redirect_to": "https://other.example/landing"},
                "https://other.example/landing": html_doc(
                    "https://other.example/landing",
                    "<title>Other</title><h1>Other</h1>",
                ),
            }
        )

        result = sitescan.SiteScanner(fetcher=fetcher).scan(
            root,
            {"max_pages": 5, "max_requests": 10, "max_seconds": 30},
        )
        urls = {page["url"] for page in result["pages"]}

        self.assertIn("https://example.com/about", urls)
        self.assertNotIn("https://other.example/page", urls)
        self.assertNotIn("https://other.example/landing", urls)
        self.assertTrue(any("redirect" in warning.lower() or "cross-site" in warning.lower() for warning in result["warnings"]))

    def test_page_limit_and_cancel_stop_new_requests(self):
        root = "https://example.com/"
        fetcher = FakeFetcher(
            {
                "https://example.com/robots.txt": html_doc(
                    "https://example.com/robots.txt",
                    "",
                    status_code=404,
                    content_type="text/plain",
                ),
                root: html_doc(
                    root,
                    '<title>Home</title><h1>Home</h1><a href="/one">One</a><a href="/two">Two</a>',
                ),
                "https://example.com/one": html_doc("https://example.com/one", "<title>One</title>"),
                "https://example.com/two": html_doc("https://example.com/two", "<title>Two</title>"),
            }
        )

        limited = sitescan.SiteScanner(fetcher=fetcher).scan(
            root,
            {"max_pages": 1, "max_requests": 10, "max_seconds": 30},
        )
        self.assertEqual(limited["progress"]["pages_scanned"], 1)
        self.assertIn(limited["status"], {"completed", "partial"})
        self.assertIn(limited["stopping_reason"], {"page_limit", "completed"})

        updates = []

        def cancelled():
            return bool(updates)

        cancelled_result = sitescan.SiteScanner(fetcher=fetcher).scan(
            root,
            {"max_pages": 5, "max_requests": 10, "max_seconds": 30},
            update=updates.append,
            cancelled=cancelled,
        )
        self.assertIn(cancelled_result["status"], {"cancelled", "partial"})
        self.assertLessEqual(cancelled_result["progress"]["pages_scanned"], 1)


class SiteScanComparisonTests(unittest.TestCase):
    def test_compare_scans_reports_changed_matching_urls_without_uncrawled_removals(self):
        previous = {
            "id": "scan_old",
            "pages": [
                {"url": "https://example.com/", "title": "Old title", "meta_description": "Old description"},
                {"url": "https://example.com/uncrawled-now", "title": "Old page", "meta_description": "Old page"},
            ],
        }
        current = {
            "id": "scan_new",
            "pages": [
                {"url": "https://example.com/", "title": "New title", "meta_description": "Old description"},
            ],
        }

        changes = sitescan.compare_scans(previous, current)

        self.assertEqual(changes["baseline_id"], "scan_old")
        self.assertEqual(changes["pages_compared"], 1)
        self.assertIn(
            {"url": "https://example.com/", "field": "title", "before": "Old title", "after": "New title"},
            changes["items"],
        )
        self.assertFalse(
            any(item["url"] == "https://example.com/uncrawled-now" for item in changes["items"])
        )


class FullCrawlCoverageBoundaryTests(unittest.TestCase):
    def test_tracking_only_link_discovers_its_canonical_destination(self):
        root = "https://example.com/"
        tracked, canonical = root + "offer?utm_source=article&utm_campaign=buyer", root + "offer"
        fetcher = FakeFetcher({
            root + "robots.txt": html_doc(root + "robots.txt", "", 404, "text/plain"),
            root + "sitemap.xml": html_doc(root + "sitemap.xml", "", 404, "application/xml"),
            root: html_doc(root, f'<title>Home</title><h1>Home</h1><a href="{tracked}">Offer</a>'),
            canonical: html_doc(canonical, "<title>Offer</title><h1>Offer</h1>"),
        })
        result = sitescan.SiteScanner(fetcher).scan(root, {"crawl_mode": "full"})
        self.assertIn(canonical, fetcher.requests)
        self.assertNotIn(tracked, fetcher.requests)
        self.assertEqual(result["coverage"]["checked"], 2)
        self.assertTrue(result["coverage"]["complete"])
        self.assertIn(tracked, result["coverage"]["skipped_urls"])

    def test_exact_request_budget_can_complete_an_exhausted_frontier(self):
        root = "https://example.com/"
        fetcher = FakeFetcher({
            root + "robots.txt": html_doc(root + "robots.txt", "", 404, "text/plain"),
            root + "sitemap.xml": html_doc(root + "sitemap.xml", "", 404, "application/xml"),
            root: html_doc(root, "<title>Home</title><h1>Home</h1>"),
        })
        result = sitescan.SiteScanner(fetcher).scan(root, {"crawl_mode": "full", "max_requests": 3})
        self.assertEqual(result["progress"]["requests"], 3)
        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["coverage"]["complete"])
        self.assertEqual(result["coverage"]["remaining"], 0)

    def test_request_admission_stop_keeps_the_unchecked_url_pending(self):
        root = "https://example.com/"
        fetcher = FakeFetcher({
            root + "robots.txt": html_doc(root + "robots.txt", "", 404, "text/plain"),
            root + "sitemap.xml": html_doc(root + "sitemap.xml", "", 404, "application/xml"),
            root: html_doc(root, "<title>Home</title><h1>Home</h1>"),
        })
        result = sitescan.SiteScanner(fetcher).scan(root, {"crawl_mode": "full", "max_requests": 2})
        self.assertEqual(result["stopping_reason"], "request_limit")
        self.assertEqual(result["coverage"]["pending_urls"], [root])
        self.assertEqual(result["coverage"]["remaining"], 1)
        self.assertFalse(result["coverage"]["complete"])

    def test_sitemap_query_urls_obey_query_specific_robots_rules(self):
        root = "https://example.com/"
        catalog = root + "catalog?id=7"
        fetcher = FakeFetcher({
            root + "robots.txt": html_doc(root + "robots.txt", "User-agent: *\nDisallow: /*?*\nSitemap: https://example.com/sitemap.xml", content_type="text/plain"),
            root + "sitemap.xml": html_doc(root + "sitemap.xml", f"<urlset><url><loc>{catalog}</loc></url></urlset>", content_type="application/xml"),
            root: html_doc(root, "<title>Home</title><h1>Home</h1>"),
        })
        result = sitescan.SiteScanner(fetcher).scan(root, {"crawl_mode": "full"})
        self.assertNotIn(catalog, fetcher.requests)
        self.assertIn(catalog, result["coverage"]["blocked_urls"])
        self.assertEqual(result["coverage"]["blocked"], 1)

    def test_http_error_is_recorded_and_does_not_claim_complete_coverage(self):
        root = "https://example.com/"
        broken, healthy = root + "broken", root + "healthy"
        fetcher = FakeFetcher({
            root + "robots.txt": html_doc(root + "robots.txt", "", 404, "text/plain"),
            root + "sitemap.xml": html_doc(root + "sitemap.xml", f"<urlset><url><loc>{broken}</loc></url><url><loc>{healthy}</loc></url></urlset>", content_type="application/xml"),
            root: html_doc(root, "<title>Home</title><h1>Home</h1>"),
            broken: html_doc(broken, "<title>Not found</title><h1>Not found</h1>", 404),
            healthy: html_doc(healthy, "<title>Healthy</title><h1>Healthy</h1>"),
        })
        result = sitescan.SiteScanner(fetcher).scan(root, {"crawl_mode": "full"})
        self.assertEqual(result["coverage"]["checked"], 2)
        self.assertEqual(result["coverage"]["failed"], 1)
        self.assertEqual(result["coverage"]["remaining"], 0)
        self.assertFalse(result["coverage"]["complete"])
        self.assertEqual(result["status"], "partial")
        self.assertTrue(any(page["url"] == broken and page["status_code"] == 404 for page in result["pages"]))


if __name__ == "__main__":
    unittest.main()


class SiteScannerRegressionTests(unittest.TestCase):
    def test_fetch_timeout_is_bounded_by_remaining_scan_time(self):
        root = "https://example.com/"
        fetcher = FakeFetcher(
            {
                "https://example.com/robots.txt": html_doc(
                    "https://example.com/robots.txt",
                    "",
                    status_code=404,
                    content_type="text/plain",
                ),
                root: html_doc(root, "<title>Home</title><h1>Home</h1>"),
                "https://example.com/sitemap.xml": html_doc(
                    "https://example.com/sitemap.xml",
                    "",
                    status_code=404,
                    content_type="application/xml",
                ),
            }
        )
        fetcher.timeouts = []
        original_call = fetcher.__call__

        def recording_fetch(url, timeout_seconds=6, max_redirects=3, on_request=None):
            fetcher.timeouts.append(timeout_seconds)
            return original_call(url, timeout_seconds, max_redirects, on_request)

        sitescan.SiteScanner(fetcher=recording_fetch).scan(
            root,
            {"max_pages": 1, "max_requests": 5, "max_seconds": 1},
        )

        self.assertGreater(len(fetcher.timeouts), 0)
        self.assertLessEqual(max(fetcher.timeouts), 1.0)

    def test_robots_disallowed_redirect_target_is_blocked_before_fetch(self):
        root = "https://example.com/"
        private_url = "https://example.com/private"

        class RedirectFetcher(FakeFetcher):
            def __init__(self):
                super().__init__(
                    {
                        "https://example.com/robots.txt": html_doc(
                            "https://example.com/robots.txt",
                            "User-agent: OrreryMVP\nDisallow: /private",
                            content_type="text/plain",
                        ),
                        root: html_doc(
                            root,
                            '<title>Home</title><h1>Home</h1><a href="/old">Old</a>',
                        ),
                        "https://example.com/old": {"redirect_to": private_url},
                        private_url: html_doc(private_url, "<title>Private</title><h1>Private</h1>"),
                    }
                )
                self.redirect_target_fetch_attempted = False

            def __call__(self, url, timeout_seconds=6, max_redirects=3, on_request=None):
                self.requests.append(url)
                if on_request:
                    on_request(url)
                if url == "https://example.com/old":
                    if on_request:
                        on_request(private_url)
                    self.redirect_target_fetch_attempted = True
                    return dict(self.documents[private_url])
                return dict(self.documents[url])

        fetcher = RedirectFetcher()
        result = sitescan.SiteScanner(fetcher=fetcher).scan(
            root,
            {"max_pages": 5, "max_requests": 10, "max_seconds": 30},
        )
        urls = {page["url"] for page in result["pages"]}

        self.assertNotIn(private_url, urls)
        self.assertFalse(fetcher.redirect_target_fetch_attempted)

    def test_generic_title_without_buyer_intent_does_not_invent_a_question(self):
        root = "https://example.com/"
        fetcher = FakeFetcher(
            {
                "https://example.com/robots.txt": html_doc(
                    "https://example.com/robots.txt",
                    "",
                    status_code=404,
                    content_type="text/plain",
                ),
                root: html_doc(root, "<title>Buyer Guide</title><p>No heading here.</p>"),
            }
        )

        result = sitescan.SiteScanner(fetcher=fetcher).scan(
            root,
            {"max_pages": 1, "max_requests": 5, "max_seconds": 30},
        )

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["buyer_questions"], [])

    def test_absent_html_title_is_not_masked_by_fetcher_title_fallback(self):
        root = "https://example.com/"
        document = html_doc(root, "<h1>Heading only</h1><p>No title element.</p>")
        document["title"] = "Example.com"
        fetcher = FakeFetcher(
            {
                "https://example.com/robots.txt": html_doc(
                    "https://example.com/robots.txt",
                    "",
                    status_code=404,
                    content_type="text/plain",
                ),
                root: document,
            }
        )

        result = sitescan.SiteScanner(fetcher=fetcher).scan(
            root,
            {"max_pages": 1, "max_requests": 5, "max_seconds": 30},
        )
        page = result["pages"][0]

        self.assertEqual(page["title"], "")
        self.assertTrue(any(finding["title"] == "Pages without HTML title" for finding in result["findings"]))

    def test_links_with_queries_are_not_crawled_after_normalization(self):
        root = "https://example.com/"
        query_url = "https://example.com/search"
        fetcher = FakeFetcher(
            {
                "https://example.com/robots.txt": html_doc(
                    "https://example.com/robots.txt",
                    "",
                    status_code=404,
                    content_type="text/plain",
                ),
                root: html_doc(
                    root,
                    '<title>Home</title><h1>Home</h1><a href="/search?q=buyer">Search</a><a href="/about">About</a>',
                ),
                query_url: html_doc(query_url, "<title>Search</title><h1>Search</h1>"),
                "https://example.com/about": html_doc(
                    "https://example.com/about",
                    "<title>About</title><h1>About</h1>",
                ),
            }
        )

        result = sitescan.SiteScanner(fetcher=fetcher).scan(
            root,
            {"max_pages": 5, "max_requests": 10, "max_seconds": 30},
        )
        urls = {page["url"] for page in result["pages"]}

        self.assertIn("https://example.com/about", urls)
        self.assertNotIn(query_url, urls)
        self.assertNotIn(query_url, fetcher.requests)

    def test_external_or_query_canonical_observation_is_preserved(self):
        root = "https://example.com/"
        canonical = "https://other.example/canonical?from=example"
        fetcher = FakeFetcher(
            {
                "https://example.com/robots.txt": html_doc(
                    "https://example.com/robots.txt",
                    "",
                    status_code=404,
                    content_type="text/plain",
                ),
                root: html_doc(
                    root,
                    f'<title>Home</title><h1>Home</h1><link rel="canonical" href="{canonical}">',
                ),
            }
        )

        result = sitescan.SiteScanner(fetcher=fetcher).scan(
            root,
            {"max_pages": 1, "max_requests": 5, "max_seconds": 30},
        )

        self.assertEqual(result["pages"][0]["canonical"], canonical)

    def test_completed_raw_html_scan_does_not_create_coverage_failure_finding(self):
        root = "https://example.com/"
        fetcher = FakeFetcher(
            {
                "https://example.com/robots.txt": html_doc(
                    "https://example.com/robots.txt",
                    "",
                    status_code=404,
                    content_type="text/plain",
                ),
                root: html_doc(root, "<title>Home</title><h1>Home</h1><p>Useful copy for buyers.</p>"),
            }
        )

        result = sitescan.SiteScanner(fetcher=fetcher).scan(
            root,
            {"max_pages": 1, "max_requests": 5, "max_seconds": 30},
        )

        self.assertEqual(result["status"], "completed")
        self.assertFalse(any(finding["title"] == "Scan coverage was incomplete" for finding in result["findings"]))

    def test_robots_allow_and_wildcards_choose_specific_orrery_rules(self):
        robots = sitescan.parse_robots(
            """
            User-agent: OtherBot
            User-agent: OrreryMVP
            Disallow: /private/*
            Allow: /private/public

            User-agent: *
            Disallow: /
            """,
            "https://example.com/robots.txt",
        )

        self.assertFalse(sitescan.path_disallowed("/private/public", robots.disallow))
        self.assertTrue(sitescan.path_disallowed("/private/secret", robots.disallow))
        self.assertFalse(sitescan.path_disallowed("/anything-else", robots.disallow))

    def test_repeated_equally_specific_robots_groups_are_merged(self):
        robots = sitescan.parse_robots(
            """
            User-agent: OrreryMVP
            Disallow: /private

            User-agent: *
            Disallow: /

            User-agent: OrreryMVP
            Allow: /private/public
            Disallow: /tmp
            """,
            "https://example.com/robots.txt",
        )

        self.assertTrue(sitescan.path_disallowed("/private/secret", robots.disallow))
        self.assertFalse(sitescan.path_disallowed("/private/public", robots.disallow))
        self.assertTrue(sitescan.path_disallowed("/tmp/file", robots.disallow))
        self.assertFalse(sitescan.path_disallowed("/wildcard-should-not-win", robots.disallow))


class SiteScanFinalRegressionTests(unittest.TestCase):
    def test_compare_scans_skips_fields_absent_from_either_record(self):
        previous = {
            "id": "scan_previous",
            "pages": [
                {"url": "https://example.com/", "title": "Same title", "meta_description": None, "content_hash": "abc"},
            ],
        }
        current = {
            "id": "scan_current",
            "pages": [
                {"url": "https://example.com/", "title": "Same title", "canonical": None, "content_hash": "abc"},
            ],
        }

        changes = sitescan.compare_scans(previous, current)

        self.assertEqual(changes["pages_compared"], 1)
        self.assertEqual(changes["items"], [])

    def test_project_hint_prefers_brand_after_pipe_for_quoteotter_title(self):
        hint = sitescan.infer_project_hint(
            "https://quoteotter.com/",
            [
                {
                    "url": "https://quoteotter.com/",
                    "title": "Compare Local Service Quotes by ZIP | QuoteOtter",
                    "meta_description": "Compare local services.",
                    "h1": ["Compare service quotes"],
                    "h2": [],
                }
            ],
        )

        self.assertEqual(hint["brand"], "QuoteOtter")
        self.assertEqual(hint["domain"], "quoteotter.com")

    def test_buyer_questions_use_neutral_intents_not_full_title_or_schema_wording(self):
        page = {
            "url": "https://quoteotter.com/",
            "title": "Compare Local Service Quotes by ZIP | QuoteOtter",
            "h1": ["Compare service quotes"],
            "schema_types": ["Organization"],
        }

        questions = sitescan.build_buyer_questions([page], "https://quoteotter.com/")
        question_text = "\n".join(item["question"] for item in questions)

        self.assertRegex(question_text.lower(), r"compare.*service quotes")
        self.assertNotIn("customer purpose", question_text.lower())
        self.assertNotRegex(question_text, r"\[[^\]]+\]")
        self.assertTrue(all("https://quoteotter.com/" in item["evidence_urls"] for item in questions))
        self.assertNotIn("Compare Local Service Quotes by ZIP | QuoteOtter", question_text)
        self.assertNotIn("structured facts", question_text.lower())
        self.assertNotIn("answer engines", question_text.lower())

    def test_same_host_outside_seed_port_is_out_of_scope(self):
        allowed_hosts = sitescan.same_site_hosts("example.com")
        root = "https://example.com:8443/"

        self.assertEqual(
            sitescan.normalize_candidate_url("https://example.com:8443/about", root, allowed_hosts, {8443}),
            "https://example.com:8443/about",
        )
        self.assertEqual(sitescan.normalize_candidate_url("https://example.com:9443/about", root, allowed_hosts, {8443}), "")
        self.assertEqual(sitescan.normalize_candidate_url("https://example.com/about", root, allowed_hosts, {8443}), "")
        self.assertEqual(
            sitescan.normalize_candidate_url("https://www.example.com:8443/about", root, allowed_hosts, {8443}),
            "https://www.example.com:8443/about",
        )

    def test_default_http_and_https_ports_are_same_site_scope(self):
        allowed_hosts = sitescan.same_site_hosts("example.com")

        self.assertEqual(
            sitescan.normalize_candidate_url("https://www.example.com/pricing", "https://example.com/", allowed_hosts, {443}),
            "https://www.example.com/pricing",
        )
        self.assertEqual(
            sitescan.normalize_candidate_url("http://www.example.com/pricing", "http://example.com/", allowed_hosts, {80}),
            "http://www.example.com/pricing",
        )


class SiteScannerFullCrawlTests(unittest.TestCase):
    def test_normalize_scan_limits_defaults_full_and_accepts_explicit_100_cap(self):
        full = sitescan.normalize_scan_limits({})
        self.assertEqual(full["crawl_mode"], "full")
        self.assertIsNone(full["max_pages"])
        self.assertEqual(full["max_requests"], 20_000)
        self.assertEqual(full["max_seconds"], 3_600)

        sample_compat = sitescan.normalize_scan_limits({"max_pages": 100})
        self.assertEqual(sample_compat["crawl_mode"], "sample")
        self.assertEqual(sample_compat["max_pages"], 100)
        self.assertEqual(sample_compat["max_requests"], 24)
        self.assertEqual(sample_compat["max_seconds"], 60)

        explicit_full_cap = sitescan.normalize_scan_limits({"crawl_mode": "full", "max_pages": 100})
        self.assertEqual(explicit_full_cap["crawl_mode"], "full")
        self.assertEqual(explicit_full_cap["max_pages"], 100)
        self.assertEqual(explicit_full_cap["max_requests"], 20_000)

        with self.assertRaises(ValueError):
            sitescan.normalize_scan_limits({"max_requests": 999_999})
        with self.assertRaises(ValueError):
            sitescan.normalize_scan_limits({"max_seconds": 999_999})

        with self.assertRaises(ValueError):
            sitescan.normalize_scan_limits({"max_pages": 0})
        with self.assertRaises(ValueError):
            sitescan.normalize_scan_limits({"max_pages": True})
        with self.assertRaises(ValueError):
            sitescan.normalize_scan_limits({"max_pages": False})

    def test_default_full_crawl_persists_more_than_100_pages_until_frontier_exhausted(self):
        root = "https://example.com/"
        documents = {
            "https://example.com/robots.txt": html_doc(
                "https://example.com/robots.txt",
                "Sitemap: https://example.com/sitemap.xml",
                content_type="text/plain",
            ),
            root: html_doc(root, "<title>Home</title><h1>Home</h1>"),
        }
        locs = ["<loc>https://example.com/</loc>"]
        for i in range(120):
            url = f"https://example.com/page-{i}"
            locs.append(f"<loc>{url}</loc>")
            documents[url] = html_doc(url, f"<title>Page {i}</title><h1>Page {i}</h1>")
        documents["https://example.com/sitemap.xml"] = html_doc(
            "https://example.com/sitemap.xml",
            "<urlset>" + "".join(locs) + "</urlset>",
            content_type="application/xml",
        )
        fetcher = FakeFetcher(documents)

        result = sitescan.SiteScanner(fetcher=fetcher).scan(root, {})

        self.assertEqual(result["crawl_mode"], "full")
        self.assertIsNone(result["limits"]["max_pages"])
        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["coverage"]["complete"])
        self.assertGreater(len(result["pages"]), 100)
        self.assertEqual(result["coverage"]["checked"], len(result["pages"]))
        self.assertEqual(result["coverage"]["remaining"], 0)

    def test_nested_sitemap_indexes_process_all_children_and_cycles_once(self):
        root = "https://example.com/"
        docs = {
            "https://example.com/robots.txt": html_doc(
                "https://example.com/robots.txt",
                "Sitemap: https://example.com/sitemap.xml",
                content_type="text/plain",
            ),
            root: html_doc(root, "<title>Home</title><h1>Home</h1>"),
            "https://example.com/sitemap.xml": html_doc(
                "https://example.com/sitemap.xml",
                """
                <sitemapindex>
                  <loc>https://example.com/child-a.xml</loc>
                  <loc>https://example.com/child-b.xml</loc>
                  <loc>https://example.com/child-c.xml</loc>
                  <loc>https://example.com/sitemap.xml</loc>
                </sitemapindex>
                """,
                content_type="application/xml",
            ),
            "https://example.com/child-a.xml": html_doc(
                "https://example.com/child-a.xml",
                "<urlset><loc>https://example.com/a</loc></urlset>",
                content_type="application/xml",
            ),
            "https://example.com/child-b.xml": html_doc(
                "https://example.com/child-b.xml",
                "<sitemapindex><loc>https://example.com/nested-b.xml</loc></sitemapindex>",
                content_type="application/xml",
            ),
            "https://example.com/nested-b.xml": html_doc(
                "https://example.com/nested-b.xml",
                "<urlset><loc>https://example.com/b</loc></urlset>",
                content_type="application/xml",
            ),
            "https://example.com/child-c.xml": html_doc(
                "https://example.com/child-c.xml",
                "<urlset><loc>https://example.com/c</loc></urlset>",
                content_type="application/xml",
            ),
            "https://example.com/a": html_doc("https://example.com/a", "<title>A</title><h1>A</h1>"),
            "https://example.com/b": html_doc("https://example.com/b", "<title>B</title><h1>B</h1>"),
            "https://example.com/c": html_doc("https://example.com/c", "<title>C</title><h1>C</h1>"),
        }

        result = sitescan.SiteScanner(fetcher=FakeFetcher(docs)).scan(root, {})
        urls = {page["url"] for page in result["pages"]}

        self.assertTrue({root, "https://example.com/a", "https://example.com/b", "https://example.com/c"}.issubset(urls))
        self.assertEqual(result["coverage"]["sitemaps_checked"], 5)
        self.assertEqual(result["status"], "completed")

    def test_wide_links_over_80_are_discovered_but_persisted_as_bounded_sample(self):
        root = "https://example.com/"
        links = "".join(f'<a href="/wide-{i}">Wide {i}</a>' for i in range(150))
        docs = {
            "https://example.com/robots.txt": html_doc("https://example.com/robots.txt", "", status_code=404, content_type="text/plain"),
            root: html_doc(root, f"<title>Home</title><h1>Home</h1>{links}"),
        }
        for i in range(150):
            docs[f"https://example.com/wide-{i}"] = html_doc(f"https://example.com/wide-{i}", f"<title>Wide {i}</title><h1>Wide {i}</h1>")

        result = sitescan.SiteScanner(fetcher=FakeFetcher(docs)).scan(root, {})
        urls = {page["url"] for page in result["pages"]}
        home = next(page for page in result["pages"] if page["url"] == root)

        self.assertIn("https://example.com/wide-149", urls)
        self.assertEqual(len(result["pages"]), 151)
        self.assertEqual(home["internal_link_count"], 150)
        self.assertEqual(len(home["internal_links"]), 100)
        self.assertTrue(home["internal_links_truncated"])

    def test_failed_page_fetch_continues_and_records_partial_coverage(self):
        root = "https://example.com/"
        fetcher = FakeFetcher(
            {
                "https://example.com/robots.txt": html_doc("https://example.com/robots.txt", "", status_code=404, content_type="text/plain"),
                root: html_doc(root, '<title>Home</title><h1>Home</h1><a href="/ok">OK</a><a href="/fail">Fail</a>'),
                "https://example.com/ok": html_doc("https://example.com/ok", "<title>OK</title><h1>OK</h1>"),
                "https://example.com/fail": RuntimeError("boom"),
            }
        )

        result = sitescan.SiteScanner(fetcher=fetcher).scan(root, {})
        urls = {page["url"] for page in result["pages"]}

        self.assertIn("https://example.com/ok", urls)
        self.assertEqual(result["status"], "partial")
        self.assertFalse(result["coverage"]["complete"])
        self.assertEqual(result["coverage"]["failed"], 1)
        self.assertIn("https://example.com/fail", result["coverage"]["failed_urls"])

    def test_optional_page_cap_100_is_respected_without_hard_20_ceiling(self):
        root = "https://example.com/"
        docs = {
            "https://example.com/robots.txt": html_doc("https://example.com/robots.txt", "Sitemap: https://example.com/sitemap.xml", content_type="text/plain"),
            root: html_doc(root, "<title>Home</title><h1>Home</h1>"),
        }
        locs = ["<loc>https://example.com/</loc>"]
        for i in range(130):
            url = f"https://example.com/capped-{i}"
            locs.append(f"<loc>{url}</loc>")
            docs[url] = html_doc(url, f"<title>Capped {i}</title><h1>Capped {i}</h1>")
        docs["https://example.com/sitemap.xml"] = html_doc(
            "https://example.com/sitemap.xml",
            "<urlset>" + "".join(locs) + "</urlset>",
            content_type="application/xml",
        )

        result = sitescan.SiteScanner(fetcher=FakeFetcher(docs)).scan(root, {"crawl_mode": "full", "max_pages": 100})

        self.assertEqual(result["crawl_mode"], "full")
        self.assertEqual(result["limits"]["max_pages"], 100)
        self.assertEqual(len(result["pages"]), 100)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["stopping_reason"], "page_limit")
        self.assertGreater(result["coverage"]["remaining"], 0)

    def test_sitemap_query_urls_keep_identity_while_anchor_queries_are_excluded(self):
        root = "https://example.com/"
        docs = {
            "https://example.com/robots.txt": html_doc("https://example.com/robots.txt", "Sitemap: https://example.com/sitemap.xml", content_type="text/plain"),
            "https://example.com/sitemap.xml": html_doc(
                "https://example.com/sitemap.xml",
                """
                <urlset>
                  <loc>https://example.com/catalog?item=12</loc>
                  <loc>https://example.com/catalog?item=13</loc>
                </urlset>
                """,
                content_type="application/xml",
            ),
            root: html_doc(root, '<title>Home</title><h1>Home</h1><a href="/search?q=trap">Search</a>'),
            "https://example.com/catalog?item=12": html_doc("https://example.com/catalog?item=12", "<title>Item 12</title><h1>Item 12</h1>"),
            "https://example.com/catalog?item=13": html_doc("https://example.com/catalog?item=13", "<title>Item 13</title><h1>Item 13</h1>"),
            "https://example.com/search?q=trap": html_doc("https://example.com/search?q=trap", "<title>Trap</title><h1>Trap</h1>"),
        }

        result = sitescan.SiteScanner(fetcher=FakeFetcher(docs)).scan(root, {})
        urls = {page["url"] for page in result["pages"]}

        self.assertIn("https://example.com/catalog?item=12", urls)
        self.assertIn("https://example.com/catalog?item=13", urls)
        self.assertNotIn("https://example.com/search?trap", urls)
        self.assertNotIn("https://example.com/search?q=trap", [page["url"] for page in result["pages"]])
        self.assertIn("https://example.com/search?q=trap", result["coverage"]["skipped_urls"])

    def test_full_crawl_persists_bounded_link_graph_with_sitemap_orphan_candidate(self):
        root = "https://example.com/"
        linked = root + "linked"
        sitemap_only = root + "sitemap-only"
        docs = {
            "https://example.com/robots.txt": html_doc("https://example.com/robots.txt", "Sitemap: https://example.com/sitemap.xml", content_type="text/plain"),
            "https://example.com/sitemap.xml": html_doc(
                "https://example.com/sitemap.xml",
                f"<urlset><url><loc>{root}</loc></url><url><loc>{linked}</loc></url><url><loc>{sitemap_only}</loc></url></urlset>",
                content_type="application/xml",
            ),
            root: html_doc(root, '<title>Home</title><h1>Home</h1><a href="/linked">Helpful linked page</a>'),
            linked: html_doc(linked, "<title>Linked</title><h1>Linked</h1>"),
            sitemap_only: html_doc(sitemap_only, "<title>Sitemap only</title><h1>Sitemap only</h1>"),
        }

        result = sitescan.SiteScanner(fetcher=FakeFetcher(docs)).scan(root, {})
        graph = result["link_graph"]
        by_url = {page["url"]: page for page in graph["pages"]}

        self.assertEqual(graph["status"], "complete")
        self.assertTrue(graph["complete"])
        self.assertFalse(graph["truncated"])
        self.assertIn(
            {"source_url": root, "destination_url": linked, "anchor_text": "Helpful linked page"},
            graph["edges"],
        )
        self.assertEqual(by_url[root]["click_depth"], 0)
        self.assertEqual(by_url[linked]["inlink_count"], 1)
        self.assertEqual(by_url[linked]["click_depth"], 1)
        self.assertEqual(by_url[sitemap_only]["inlink_count"], 0)
        self.assertTrue(by_url[sitemap_only]["sitemap_discovered"])
        self.assertEqual(graph["orphan_candidates"]["status"], "known_within_complete_graph")
        self.assertEqual(graph["orphan_candidates"]["urls"], [sitemap_only])

    def test_progress_updates_keep_link_graph_lightweight_until_terminal_publication(self):
        root = "https://example.com/"
        linked = root + "linked"
        docs = {
            "https://example.com/robots.txt": html_doc("https://example.com/robots.txt", "Sitemap: https://example.com/sitemap.xml", content_type="text/plain"),
            "https://example.com/sitemap.xml": html_doc(
                "https://example.com/sitemap.xml",
                f"<urlset><url><loc>{root}</loc></url><url><loc>{linked}</loc></url></urlset>",
                content_type="application/xml",
            ),
            root: html_doc(root, '<title>Home</title><h1>Home</h1><a href="/linked">Helpful linked page</a>'),
            linked: html_doc(linked, "<title>Linked</title><h1>Linked</h1>"),
        }
        updates = []

        result = sitescan.SiteScanner(fetcher=FakeFetcher(docs)).scan(root, {}, update=updates.append)

        nonterminal_updates = [item for item in updates if item.get("completed_at") is None]
        self.assertTrue(nonterminal_updates)
        self.assertTrue(all(item["link_graph"]["status"] == "unknown" for item in nonterminal_updates))
        self.assertTrue(all(item["link_graph"]["edge_count"] == 0 for item in nonterminal_updates))
        self.assertEqual(result["link_graph"]["status"], "complete")
        self.assertIn(
            {"source_url": root, "destination_url": linked, "anchor_text": "Helpful linked page"},
            updates[-1]["link_graph"]["edges"],
        )

    def test_incomplete_graph_does_not_claim_absolute_orphans(self):
        root = "https://example.com/"
        orphan = root + "maybe-orphan"
        docs = {
            "https://example.com/robots.txt": html_doc("https://example.com/robots.txt", "Sitemap: https://example.com/sitemap.xml", content_type="text/plain"),
            "https://example.com/sitemap.xml": html_doc(
                "https://example.com/sitemap.xml",
                f"<urlset><url><loc>{root}</loc></url><url><loc>{orphan}</loc></url></urlset>",
                content_type="application/xml",
            ),
            root: html_doc(root, "<title>Home</title><h1>Home</h1>"),
            orphan: html_doc(orphan, "<title>Maybe orphan</title><h1>Maybe orphan</h1>"),
        }

        result = sitescan.SiteScanner(fetcher=FakeFetcher(docs)).scan(root, {"crawl_mode": "full", "max_pages": 1})
        graph = result["link_graph"]

        self.assertEqual(graph["status"], "incomplete")
        self.assertFalse(graph["complete"])
        self.assertEqual(graph["orphan_candidates"]["status"], "unknown_due_to_incomplete_graph")
        self.assertEqual(graph["orphan_candidates"]["urls"], [])

    def test_legacy_public_page_records_do_not_claim_complete_zero_edge_graph(self):
        root = "https://example.com/"
        linked = root + "linked"
        public_pages = [
            {"url": root, "internal_links": [linked], "internal_link_count": 1, "internal_links_truncated": False},
            {"url": linked, "internal_links": [], "internal_link_count": 0, "internal_links_truncated": False},
        ]

        graph = sitescan.build_link_graph(
            public_pages,
            root,
            {"complete": True},
            {sitescan.url_key(root), sitescan.url_key(linked)},
        )

        self.assertEqual(graph["status"], "unknown")
        self.assertFalse(graph["complete"])
        self.assertEqual(graph["reason"], "link_edges_unavailable")
        self.assertEqual(graph["edge_count"], 0)
        self.assertEqual(graph["orphan_candidates"]["status"], "unknown")
        self.assertEqual(graph["orphan_candidates"]["urls"], [])
