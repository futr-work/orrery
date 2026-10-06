import unittest

import recommendations
import sitescan


def page(page_id, url, title="", h1=None, meta="", **extra):
    record = {
        "id": page_id,
        "url": url,
        "title": title,
        "h1": h1 if h1 is not None else [],
        "h2": [],
        "meta_description": meta,
    }
    record.update(extra)
    return record


def json_dump(value):
    import json
    return json.dumps(value, sort_keys=True)


def html_page(page_id, url, raw_html):
    record = sitescan.page_from_document({"html": raw_html, "status_code": 200}, url, 0, {"example.com"}, {443})
    record["id"] = page_id
    return record


class RecommendationBuilderTests(unittest.TestCase):
    def test_quoteotter_comparison_h1_becomes_first_ready_question_with_provenance(self):
        scan = {
            "id": "scan_quoteotter",
            "url": "https://quoteotter.com/",
            "completed_at": "2026-10-05T12:00:00Z",
            "pages": [
                page(
                    "page_move",
                    "https://quoteotter.com/moving/full-service-moving-estimates/",
                    "Moving estimates | QuoteOtter",
                    ["How to compare full-service moving estimates and fees"],
                    "Compare hourly rates, binding estimates, valuation coverage, access fees, and move dates before requesting a quote.",
                ),
                page(
                    "page_insurance",
                    "https://quoteotter.com/insurance/home-insurance-quotes/",
                    "Home insurance quotes | QuoteOtter",
                    ["How to compare home insurance quotes apples to apples"],
                    "Compare deductibles, replacement cost, exclusions, endorsements, and carrier terms.",
                ),
                page(
                    "page_plumbing",
                    "https://quoteotter.com/home-services/plumbing-repair-estimates/",
                    "Plumbing repair estimates | QuoteOtter",
                    ["How to compare plumbing repair estimates before booking"],
                    "Compare trip fees, diagnostic fees, parts, labor, warranty, and emergency timing.",
                ),
            ],
        }

        result = recommendations.build_scan_recommendations(scan, {"id": "proj_qo", "domain": "quoteotter.com", "brand": "QuoteOtter"})
        first = result["investigations"][0]

        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["source_scan_id"], "scan_quoteotter")
        self.assertEqual(result["source_scan_at"], "2026-10-05T12:00:00Z")
        self.assertEqual(result["evidence_mode"], "public-html")
        moving = next(item for item in result["investigations"] if item["target_url"] == "https://quoteotter.com/moving/full-service-moving-estimates/")
        self.assertEqual(moving["question"], "Which moving companies should buyers compare for cost, service and reliability?")
        self.assertNotIn("QuoteOtter", moving["question"])
        self.assertNotRegex(moving["question"], r"[\[\]]")
        self.assertEqual(moving["topic_basis"], "url_path_inferred")
        self.assertRegex(moving["title"], r"(?i)provider choice test")
        self.assertEqual(moving["evidence"][0]["field"], "url")
        self.assertEqual(moving["evidence"][0]["url"], moving["target_url"])
        self.assertNotRegex(json_dump(moving), r"(?i)traffic|ranking|competitor|measured impact")
        self.assertTrue(first["question"])

    def test_cross_domain_pages_are_not_trusted_for_project_recommendations(self):
        scan = {
            "id": "scan_wrong",
            "url": "https://quoteotter.com/",
            "pages": [page("page_other", "https://other.example/guide", "Compare quotes", ["How to compare vendor quotes"], "Useful criteria.")],
        }

        result = recommendations.build_scan_recommendations(scan, {"id": "proj_qo", "domain": "quoteotter.com", "brand": "QuoteOtter"})

        self.assertEqual(result["status"], "no_evidence")
        self.assertEqual(result["investigations"], [])
        self.assertEqual(result["actions"], [])

    def test_generic_duplicate_titles_create_specific_action_with_inferred_drafts(self):
        scan = {
            "id": "scan_dup",
            "url": "https://example.com/",
            "pages": [
                page("page_a", "https://example.com/plumbing-repair-estimates", "Home", ["Plumbing repair estimates"], ""),
                page("page_b", "https://example.com/home-insurance-quotes", "Home", ["Home insurance quotes"], ""),
            ],
        }

        result = recommendations.build_scan_recommendations(scan, {"domain": "example.com", "brand": "Example"})
        action = next(action for action in result["actions"] if "duplicate" in action["title"].lower())

        self.assertEqual(len(action["affected_urls"]), 2)
        self.assertTrue(action["suggested_titles"])
        self.assertEqual(action["suggested_titles"][0]["basis"], "inferred_from_path")
        self.assertEqual(action["suggested_titles"][0]["impact"], "not_measured")
        self.assertIn("not a measured visibility result", action["reason"])

    def test_missing_h1_action_requires_rendered_heading_check_before_adding(self):
        scan = {
            "id": "scan_h1",
            "url": "https://example.com/",
            "pages": [page("page_no_h1", "https://example.com/moving-estimates", "Moving estimates", [], "Compare moving estimate criteria.")],
        }

        result = recommendations.build_scan_recommendations(scan, {"domain": "example.com", "brand": "Example"})
        action = next(action for action in result["actions"] if "H1" in action["title"])

        self.assertIn("rendered page heading", action["proposed_action"])
        self.assertIn("raw HTML", action["verification_plan"])
        self.assertIn("https://example.com/moving-estimates", action["affected_urls"])
        self.assertEqual(action["evidence"][0]["observed"], "empty")

    def test_general_article_read_path_without_service_provider_intent_is_not_forced_into_investigation(self):
        scan = {
            "id": "scan_read",
            "url": "https://example.com/",
            "completed_at": "2026-10-05T12:30:00Z",
            "pages": [
                page(
                    "page_auto",
                    "https://example.com/read/auto-insurance-declarations-page/",
                    "How to read an auto insurance declarations page | Example",
                    ["How to read an auto insurance declarations page"],
                    "Review limits, deductibles, named insureds, covered vehicles, exclusions, and endorsements.",
                    text_excerpt="Policyholders can review limits, deductibles, named insureds, covered vehicles, exclusions, and endorsements.",
                    body_text="Policyholders can review limits, deductibles, named insureds, covered vehicles, exclusions, and endorsements.",
                )
            ],
        }

        result = recommendations.build_scan_recommendations(scan, {"domain": "example.com", "brand": "Example"})

        self.assertFalse(any("auto insurance declarations" in item["question"].lower() for item in result["investigations"]))

    def test_service_provider_buyer_question_is_neutral_and_unmeasured(self):
        scan = {
            "id": "scan_service",
            "url": "https://example.com/",
            "pages": [
                page(
                    "page_service",
                    "https://example.com/home-services/plumbing-repair-estimates/",
                    "Plumbing repair estimates | Example",
                    ["How to compare plumbing repair estimates before booking"],
                    "Compare diagnostic fees, parts, labor, warranty and emergency timing before requesting service.",
                )
            ],
        }

        result = recommendations.build_scan_recommendations(scan, {"domain": "example.com", "brand": "Example"})
        first = result["investigations"][0]

        self.assertRegex(first["question"], r"(?i)(compare|plumbing|repair|service)")
        self.assertNotIn("Example", first["question"])
        self.assertNotRegex(json_dump(first), r"(?i)(measured impact|visibility lift|traffic|ranking)")

    def test_known_scan_findings_do_not_duplicate_specialized_actions_or_info_observations(self):
        scan = {
            "id": "scan_actions",
            "url": "https://example.com/",
            "pages": [
                page("page_a", "https://example.com/plumbing-repair-estimates", "Home", [], ""),
                page("page_b", "https://example.com/home-insurance-quotes", "Home", ["Home insurance quotes"], ""),
            ],
            "findings": [
                {
                    "id": "finding_h1",
                    "category": "content",
                    "title": "Pages without H1 headings",
                    "severity": "low",
                    "summary": "One page lacked an H1 in raw HTML.",
                    "evidence": [{"page_id": "page_a", "url": "https://example.com/plumbing-repair-estimates", "field": "h1", "observed": "empty"}],
                    "proposed_action": "Add one factual primary heading where the page has visible main content.",
                    "verification_plan": "Re-scan and confirm H1 text.",
                },
                {
                    "id": "finding_canonical",
                    "category": "technical",
                    "title": "Canonical URLs observed",
                    "severity": "info",
                    "summary": "Canonical fields were observed.",
                    "evidence": [{"page_id": "page_a", "url": "https://example.com/plumbing-repair-estimates", "field": "canonical", "observed": "https://example.com/plumbing-repair-estimates"}],
                    "proposed_action": "Verify canonical targets are intentional.",
                    "verification_plan": "Re-scan and compare canonical fields.",
                },
                {
                    "id": "finding_titles",
                    "category": "content",
                    "title": "Duplicate page titles observed",
                    "severity": "low",
                    "summary": "Two pages shared a title.",
                    "evidence": [
                        {"page_id": "page_a", "url": "https://example.com/plumbing-repair-estimates", "field": "title", "observed": "Home"},
                        {"page_id": "page_b", "url": "https://example.com/home-insurance-quotes", "field": "title", "observed": "Home"},
                    ],
                    "proposed_action": "Make titles specific.",
                    "verification_plan": "Re-scan titles.",
                },
                {
                    "id": "finding_jsonld",
                    "category": "schema",
                    "title": "Invalid JSON-LD observed",
                    "severity": "medium",
                    "summary": "Malformed JSON-LD was captured.",
                    "evidence": [{"page_id": "page_a", "url": "https://example.com/plumbing-repair-estimates", "field": "jsonld_errors", "observed": "unexpected token"}],
                    "proposed_action": "Fix malformed JSON-LD before using it as structured evidence.",
                    "verification_plan": "Validate JSON-LD and re-scan the affected URL.",
                },
            ],
        }

        result = recommendations.build_scan_recommendations(scan, {"domain": "example.com", "brand": "Example"})
        titles = [action["title"] for action in result["actions"]]

        self.assertEqual(titles.count("Verify server-delivered H1 headings where raw HTML lacks them"), 1)
        self.assertEqual(titles.count("Make duplicate raw HTML titles specific"), 1)
        self.assertNotIn("Canonical URLs observed", titles)
        self.assertNotIn("Pages without H1 headings", titles)
        self.assertNotIn("Duplicate page titles observed", titles)
        jsonld_action = next(action for action in result["actions"] if action["title"] == "Invalid JSON-LD observed")
        self.assertEqual(jsonld_action["evidence"][0]["url"], "https://example.com/plumbing-repair-estimates")
        self.assertEqual(jsonld_action["evidence"][0]["field"], "jsonld_errors")
        self.assertEqual(result["source_scan_id"], "scan_actions")

    def test_http_error_pages_do_not_seed_buyer_investigations_but_keep_actions(self):
        scan = {
            "id": "scan_error_pages",
            "url": "https://example.com/",
            "pages": [
                page(
                    "page_404",
                    "https://example.com/read/missing-comparison-guide",
                    "404 Not Found",
                    ["How to compare missing service quotes"],
                    "Error page body should not become a buyer query.",
                    status_code=404,
                ),
                page(
                    "page_denied",
                    "https://example.com/read/private-guide",
                    "Access denied",
                    ["Access denied"],
                    "Restricted page body should not become a buyer query.",
                    status_code=200,
                ),
                page(
                    "page_good",
                    "https://example.com/read/home-insurance-quotes",
                    "Home insurance quotes",
                    ["How to compare home insurance quotes apples to apples"],
                    "Compare deductibles, replacement cost, exclusions, and endorsements.",
                    status_code=200,
                ),
            ],
            "findings": [
                {
                    "id": "finding_http",
                    "category": "technical",
                    "title": "HTTP error pages captured",
                    "severity": "high",
                    "summary": "One captured page returned HTTP error status.",
                    "evidence": [{"page_id": "page_404", "url": "https://example.com/read/missing-comparison-guide", "field": "status_code", "observed": "404"}],
                    "proposed_action": "Review the affected public URLs and fix unintended error responses.",
                    "verification_plan": "Re-scan and confirm the affected URLs return expected public HTML status codes.",
                }
            ],
        }

        result = recommendations.build_scan_recommendations(scan, {"domain": "example.com", "brand": "Example"})

        self.assertEqual([item["target_url"] for item in result["investigations"]], ["https://example.com/read/home-insurance-quotes"])
        self.assertIn("compare home insurance quotes", result["investigations"][0]["question"].lower())
        self.assertFalse(any("missing service quotes" in item["question"].lower() for item in result["investigations"]))
        http_action = next(action for action in result["actions"] if action["title"] == "HTTP error pages captured")
        self.assertEqual(http_action["evidence"][0]["url"], "https://example.com/read/missing-comparison-guide")
        self.assertEqual(http_action["evidence"][0]["field"], "status_code")

    def test_unsafe_html_text_is_cleaned_and_does_not_create_claims(self):
        scan = {
            "id": "scan_html",
            "url": "https://example.com/",
            "pages": [
                page(
                    "page_html",
                    "https://example.com/compare-services",
                    "<b>Example</b> Compare Services",
                    ["How to <em>compare</em> service quotes"],
                    "<script>alert(1)</script>Compare criteria, fees, and response windows.",
                )
            ],
        }

        result = recommendations.build_scan_recommendations(scan, {"domain": "example.com", "brand": "Example"})
        item = result["investigations"][0]
        joined = " ".join([item["question"], item["title"], item["reason"], item["evidence"][0]["observed"]])

        self.assertNotIn("<", joined)
        self.assertNotIn(">", joined)
        self.assertNotRegex(joined.lower(), r"ranking|traffic|guarantee")




    def test_content_evidence_parser_self_closing_head_and_nav_void_tags_do_not_leak_or_hide_main(self):
        raw_html = """
        <html>
          <head>
            <meta name="description" content="Head secret should be excluded"/>
            <link rel="canonical" href="https://example.com/roofing/guide"/>
            <title>Head title should be excluded</title>
          </head>
          <body>
            <nav><img src="/logo.png"/><input type="search" value="nav secret"/></nav>
            <main><p>Main buyer text survives after self-closing head and nav tags.</p></main>
          </body>
        </html>
        """

        evidence = sitescan.extract_content_evidence(raw_html, "https://example.com/roofing/guide")
        evidence_text = json_dump(evidence)

        self.assertEqual(evidence["scope"], "main_or_article")
        self.assertIn("Main buyer text survives", evidence_text)
        self.assertNotIn("Head secret", evidence_text)
        self.assertNotIn("Head title", evidence_text)
        self.assertNotIn("nav secret", evidence_text)

    def test_content_evidence_parser_keeps_main_body_after_void_tags_in_head_and_nav(self):
        raw_html = """
        <!doctype html>
        <html>
          <head>
            <meta charset="utf-8">
            <link rel="canonical" href="https://example.com/roofing/guide">
            <title>Roofing Guide</title>
          </head>
          <body>
            <nav><img src="/logo.png"><input type="search" value="ignored"></nav>
            <main>
              <h1>Roofing estimate comparison guide</h1>
              <p>Compare scope, materials, warranty and timeline before requesting bids.</p>
              <table><tr><th>Criterion</th><th>Why it matters</th></tr><tr><td>Warranty</td><td>Protects the project.</td></tr></table>
              <p>Check <a href="https://licensing.example/roofing">state licensing guidance</a> before selecting a contractor.</p>
            </main>
          </body>
        </html>
        """

        evidence = sitescan.extract_content_evidence(raw_html, "https://example.com/roofing/guide")

        self.assertEqual(evidence["scope"], "main_or_article")
        self.assertEqual(evidence["coverage"], "full")
        self.assertGreaterEqual(evidence["word_count"], 18)
        self.assertTrue(any("Compare scope" in item["excerpt"] for item in evidence["paragraphs"]))
        self.assertEqual(evidence["tables"][0]["headers"], ["Criterion", "Why it matters"])
        self.assertEqual(evidence["external_sources"][0]["url"], "https://licensing.example/roofing")

    def test_content_evidence_prefers_main_scope_over_conflicting_header_content(self):
        raw_html = """
        <html><body>
          <header>
            <h1>Generic Site Header</h1>
            <p>Navigation copy should not make the page look complete.</p>
            <table><tr><th>Nav</th></tr><tr><td>Ignored</td></tr></table>
          </header>
          <main>
            <h1>Roofing estimate comparison guide</h1>
            <p>Main article explains quote scope, materials, warranty and contractor timing.</p>
          </main>
        </body></html>
        """

        evidence = sitescan.extract_content_evidence(raw_html, "https://example.com/roofing/guide")

        self.assertEqual(evidence["scope"], "main_or_article")
        self.assertTrue(any(item["scope"] == "main_or_article" and "Main article" in item["excerpt"] for item in evidence["paragraphs"]))
        self.assertFalse(any(item["scope"] == "document" and "Navigation copy" in item["excerpt"] for item in evidence["paragraphs"][:1]))

    def test_content_evidence_caps_do_not_let_header_starve_main_counts_or_truncation_flags(self):
        raw_html = "<html><body><header>" + "".join(
            f"<p>Header paragraph {idx} should not consume the main sample budget.</p>" for idx in range(30)
        ) + "</header><main>" + "".join(
            f"<p>Main paragraph {idx} compares scope materials warranty timing cost.</p>" for idx in range(12)
        ) + "</main></body></html>"

        evidence = sitescan.extract_content_evidence(raw_html, "https://example.com/roofing/guide", raw_truncated=True)

        self.assertEqual(evidence["scope"], "main_or_article")
        self.assertEqual(evidence["coverage"], "truncated")
        self.assertEqual(evidence["paragraph_count"], 12)
        self.assertGreater(evidence["paragraph_count"], len(evidence["paragraphs"]))
        self.assertTrue(evidence["paragraphs_truncated"])
        self.assertTrue(all("Main paragraph" in item["excerpt"] for item in evidence["paragraphs"]))

    def test_empty_main_does_not_treat_outside_header_as_body_proof(self):
        raw_html = """
        <html><body>
          <header><p>Header-only marketing copy should not prove body content.</p></header>
          <main></main>
        </body></html>
        """

        evidence = sitescan.extract_content_evidence(raw_html, "https://example.com/roofing/guide")

        self.assertEqual(evidence["scope"], "main_or_article")
        self.assertEqual(evidence["word_count"], 0)
        self.assertEqual(evidence["paragraphs"], [])
        self.assertNotIn("Header-only", json_dump(evidence))

    def test_content_evidence_drives_gap_actions_for_same_title_without_false_rich_page_fixes(self):
        thin_url = "https://example.com/roofing/estimate-guide-thin"
        rich_url = "https://example.com/roofing/estimate-guide-rich"
        scan = {
            "id": "scan_body_gaps",
            "url": "https://example.com/",
            "pages": [
                html_page(
                    "page_thin",
                    thin_url,
                    """
                    <html><head><title>Roofing Estimate Guide | Example</title></head><body>
                      <main>
                        <h1>Roofing Estimate Guide</h1>
                        <p>Compare roofing estimate options before requesting quotes.</p>
                      </main>
                    </body></html>
                    """,
                ),
                html_page(
                    "page_rich",
                    rich_url,
                    """
                    <html><head><title>Roofing Estimate Guide | Example</title></head><body>
                      <main>
                        <h1>Roofing Estimate Guide</h1>
                        <p>Compare roofing estimates by scope, materials, warranty, insurance and timeline before calling contractors.</p>
                        <ul><li>Scope of work</li><li>Material grade</li><li>Warranty length</li><li>Start date</li></ul>
                        <table><tr><th>Criterion</th><th>What to verify</th></tr><tr><td>Warranty</td><td>Labor and manufacturer terms</td></tr></table>
                        <p>Confirm licensing with the <a href="https://licensing.example/roofing">state licensing board</a>.</p>
                      </main>
                    </body></html>
                    """,
                ),
            ],
        }

        result = recommendations.build_scan_recommendations(scan, {"domain": "example.com", "brand": "Example"})
        gap_actions_by_url = {
            url: [
                action
                for action in result["actions"]
                if url in action.get("affected_urls", []) and "duplicate" not in action.get("title", "").lower()
            ]
            for url in [thin_url, rich_url]
        }

        thin_text = json_dump(gap_actions_by_url[thin_url])
        rich_text = json_dump(gap_actions_by_url[rich_url])

        self.assertRegex(thin_text, r"(?i)(comparison table|list|source|citation|evidence)")
        self.assertNotEqual(thin_text, rich_text)
        self.assertNotRegex(rich_text, r"(?i)(add.*table|add.*list|add.*source|missing.*citation)")

    def test_metadata_only_or_truncated_content_is_unknown_not_absent(self):
        scan = {
            "id": "scan_metadata_only",
            "url": "https://example.com/",
            "pages": [
                page(
                    "page_meta_only",
                    "https://example.com/roofing/metadata-only",
                    "Roofing Estimate Guide | Example",
                    ["Roofing Estimate Guide"],
                    "Metadata survived but body content was not captured.",
                    text_excerpt="",
                    body_text="",
                    content_truncated=True,
                )
            ],
        }

        result = recommendations.build_scan_recommendations(scan, {"domain": "example.com", "brand": "Example"})
        action_text = json_dump(result["actions"])

        self.assertNotRegex(action_text, r"(?i)(add.*short answer|add.*comparison table|add.*citations|missing sources)")

    def test_wrong_canonical_and_duplicate_raw_titles_are_reported_with_evidence_and_verification(self):
        scan = {
            "id": "scan_technical_gaps",
            "url": "https://example.com/",
            "pages": [
                page(
                    "page_a",
                    "https://example.com/plumbing/repair-estimates",
                    "Home",
                    ["Plumbing repair estimates"],
                    "Compare diagnostic fees and emergency timing.",
                    canonical="https://example.com/",
                ),
                page(
                    "page_b",
                    "https://example.com/roofing/estimate-guide",
                    "Home",
                    ["Roofing estimate guide"],
                    "Compare materials and warranty terms.",
                    canonical="https://example.com/roofing/estimate-guide",
                ),
            ],
        }

        result = recommendations.build_scan_recommendations(scan, {"domain": "example.com", "brand": "Example"})
        canonical_action = next(action for action in result["actions"] if "canonical" in action["title"].lower())
        duplicate_action = next(action for action in result["actions"] if "duplicate" in action["title"].lower())

        self.assertIn("https://example.com/plumbing/repair-estimates", canonical_action["affected_urls"])
        self.assertRegex(canonical_action["proposed_action"], r"(?i)(canonical|target)")
        self.assertRegex(canonical_action["verification_plan"], r"(?i)(re-scan|raw HTML|canonical)")
        self.assertEqual(canonical_action["evidence"][0]["field"], "canonical")
        self.assertEqual(canonical_action["evidence"][0]["observed"], "https://example.com/")
        self.assertEqual(len(duplicate_action["affected_urls"]), 2)
        self.assertEqual(duplicate_action["evidence"][0]["field"], "title")

    def test_recommendation_headline_is_not_just_the_captured_h1(self):
        captured_h1 = "Compare Local Service Quotes by ZIP"
        scan = {
            "id": "scan_headline",
            "url": "https://example.com/",
            "pages": [
                page(
                    "page_quotes",
                    "https://example.com/read/local-service-quotes",
                    "Compare Local Service Quotes by ZIP | Example",
                    [captured_h1],
                    "Customers can compare service quote timing, scope and contact requirements.",
                )
            ],
        }

        result = recommendations.build_scan_recommendations(scan, {"domain": "example.com", "brand": "Example"})
        first = result["investigations"][0]

        self.assertNotEqual(first["title"].strip().lower(), captured_h1.lower())
        self.assertRegex(first["question"], r"(?i)(customers|buyers|providers|services)")
        self.assertNotRegex(json_dump(first), r"(?i)(measured impact|visibility lift|traffic|ranking)")

    def test_sitescan_buyer_questions_use_shared_generator(self):
        pages = [
            {
                "id": "page_001",
                "url": "https://quoteotter.com/moving/full-service-moving-estimates/",
                "title": "Moving estimates | QuoteOtter",
                "h1": ["How to compare full-service moving estimates and fees"],
                "h2": [],
                "meta_description": "Compare hourly rates, binding estimates, valuation coverage, access fees, and move dates.",
            }
        ]

        questions = sitescan.build_buyer_questions(pages, "https://quoteotter.com/")

        self.assertGreater(len(questions), 0)
        self.assertEqual(questions[0]["question"], "Which moving companies should buyers compare for cost, service and reliability?")
        self.assertNotRegex(questions[0]["question"], r"[\[\]]")
        self.assertEqual(questions[0]["evidence_urls"], ["https://quoteotter.com/moving/full-service-moving-estimates/"])


if __name__ == "__main__":
    unittest.main()
