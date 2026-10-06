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
        self.assertIn("compare full-service moving estimates and fees", first["question"].lower())
        self.assertNotIn("QuoteOtter", first["question"])
        self.assertNotRegex(first["question"], r"[\[\]]")
        self.assertEqual(first["topic_basis"], "h1")
        self.assertEqual(first["target_url"], "https://quoteotter.com/moving/full-service-moving-estimates/")
        self.assertEqual(first["evidence"][0]["field"], "h1")
        self.assertEqual(first["evidence"][0]["url"], first["target_url"])
        self.assertNotRegex(first["reason"].lower(), r"traffic|ranking|competitor")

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

    def test_how_to_read_topic_keeps_natural_question_form(self):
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
                )
            ],
        }

        result = recommendations.build_scan_recommendations(scan, {"domain": "example.com", "brand": "Example"})

        self.assertEqual(result["investigations"][0]["question"], "How do I read an auto insurance declarations page?")
        self.assertNotIn("compare before choosing read", result["investigations"][0]["question"].lower())

    def test_weak_service_quote_fallback_is_meaningful_compare_question(self):
        question = recommendations.question_from_topic("service quotes")

        self.assertEqual(question, "How should customers compare service quotes before requesting one?")
        self.assertNotIn("customer purpose", question.lower())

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
        self.assertEqual(titles.count("Make duplicate HTML titles specific"), 1)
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
        self.assertIn("compare full-service moving estimates and fees", questions[0]["question"].lower())
        self.assertNotRegex(questions[0]["question"], r"[\[\]]")
        self.assertEqual(questions[0]["evidence_urls"], ["https://quoteotter.com/moving/full-service-moving-estimates/"])


if __name__ == "__main__":
    unittest.main()
