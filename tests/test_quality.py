import unittest

import quality


def fixture_sources():
    return [
        {"id": "scan:latest", "facts": {
            "captured_pages": 36,
            "duplicate_title_groups": [{"title": "Compare Local Service Quotes by ZIP | QuoteOtter", "page_ids": ["p1", "p2", "p3"], "urls": ["https://quoteotter.com/insurance/homeinsurance", "https://quoteotter.com/about", "https://quoteotter.com/support"], "count": 34}],
            "root_canonical_pages": [{"page_id": "p1", "url": "https://quoteotter.com/insurance/homeinsurance", "canonical": "https://quoteotter.com/"}, {"page_id": "p2", "url": "https://quoteotter.com/about", "canonical": "https://quoteotter.com/"}],
            "schema_checked_pages": 36,
        }},
        {"id": "p0", "facts": {"url": "https://quoteotter.com/insurance/auto", "title": "Compare Local Service Quotes by ZIP | QuoteOtter", "canonical": "https://quoteotter.com/", "h1": [], "schema_types": [], "jsonld_errors": [], "raw_body_words": 0, "body_coverage": "full", "table_count": 0, "paragraph_samples": []}},
        {"id": "p1", "facts": {"url": "https://quoteotter.com/insurance/homeinsurance", "title": "Compare Local Service Quotes by ZIP | QuoteOtter", "canonical": "https://quoteotter.com/", "h1": [], "schema_types": [], "jsonld_errors": [], "raw_body_words": 7, "body_coverage": "full", "table_count": 0, "paragraph_samples": [], "rendered": {"status": "unavailable"}}},
        {"id": "guide2167", "facts": {"url": "https://quoteotter.com/blog/compare-home-insurance-quotes-apples-to-apples", "title": "How to Compare Home Insurance Quotes | QuoteOtter", "canonical": "https://quoteotter.com/blog/compare-home-insurance-quotes-apples-to-apples", "h1": ["How to compare home insurance quotes apples to apples"], "schema_types": ["Article", "BreadcrumbList"], "jsonld_errors": [], "raw_body_words": 2167, "body_coverage": "full", "table_count": 1, "paragraph_samples": ["Short answer: compare dwelling valuation, limits, deductibles, exclusions, endorsements and payment terms."], "rendered": {"status": "observed", "word_count": 2167, "schema_types": ["Article", "BreadcrumbList"]}}},
    ]


def by_type(catalog, issue_type):
    return next(item for item in catalog if item["issue_type"] == issue_type)


class QualityTests(unittest.TestCase):
    def test_catalog_counts_samples_and_grouped_sparse_raw_content(self):
        catalog = quality.build_issue_catalog(fixture_sources())
        types = [item["issue_type"] for item in catalog]
        self.assertEqual(types, ["duplicate_raw_titles", "homepage_canonical_targets", "raw_content_delivery"])
        dup = by_type(catalog, "duplicate_raw_titles")
        self.assertEqual((dup["affected_url_count"], dup["affected_urls_sampled"], dup["evidence"][0]["source_id"]), (34, True, "scan:latest"))
        canon = by_type(catalog, "homepage_canonical_targets")
        self.assertEqual(canon["affected_urls"][0], "https://quoteotter.com/insurance/homeinsurance")
        raw = by_type(catalog, "raw_content_delivery")
        self.assertEqual(raw["affected_url_count"], 2)
        self.assertEqual(len(raw["evidence"]), 2)
        self.assertIn("raw_body_words=0", raw["evidence"][0]["observed"])
        self.assertEqual(raw["status"], "supported_observation")
        self.assertEqual(raw["impact_status"], "unmeasured")

    def test_bad_five_proposals_are_deduped_or_rejected(self):
        sources = fixture_sources()
        duplicate_id = by_type(quality.build_issue_catalog(sources), "duplicate_raw_titles")["issue_id"]
        proposals = [
            {"issue_id": duplicate_id, "title": "Fix duplicate titles", "source_ids": ["scan:latest"]},
            {"title": "Add 200-300 words to every guide", "reason": "at least 300 words"},
            {"title": "Add FAQ schema because Google rich results", "proposed_action": "FAQ/Product boilerplate"},
            {"title": "Fix circular canonical", "reason": "homepage self canonical is circular", "source_ids": ["scan:latest"]},
            {"title": "Duplicate title cleanup again", "reason": "same raw title", "source_ids": ["scan:latest"]},
        ]
        result = quality.validate_proposals(proposals, sources)
        self.assertEqual(len(result["accepted"]), 1)
        self.assertEqual(result["accepted"][0]["issue_id"], duplicate_id)
        reasons = " ".join(item["reason"] for item in result["rejected"])
        self.assertIn("unsupported_or_policy_rejected", reasons)
        self.assertIn("duplicate_catalog_issue", reasons)
        self.assertIn("false_premise_unsupported_by_catalog", reasons)

    def test_valid_output_accepts_supported_issues_and_preserves_evidence(self):
        sources = fixture_sources()
        catalog = quality.build_issue_catalog(sources)
        result = quality.validate_proposals([{"issue_id": item["issue_id"], "title": item["title"], "source_ids": [item["evidence"][0]["source_id"]]} for item in catalog], sources)
        self.assertEqual([item["issue_type"] for item in result["accepted"]], ["duplicate_raw_titles", "homepage_canonical_targets", "raw_content_delivery"])
        self.assertEqual(result["rejected"], [])
        for item in result["accepted"]:
            self.assertTrue(item["evidence"])
            self.assertEqual(item["verification_status"], "supported_observation")

    def test_explicit_issue_id_requires_supporting_source_overlap(self):
        sources = fixture_sources()
        duplicate = by_type(quality.build_issue_catalog(sources), "duplicate_raw_titles")
        result = quality.validate_proposals([{"issue_id": duplicate["issue_id"], "title": "Fix duplicate titles", "source_ids": ["guide2167"]}], sources)
        self.assertEqual(result["accepted"], [])
        self.assertEqual(result["rejected"][0]["reason"], "source_ids_do_not_support_issue")


    def test_missing_or_unknown_source_ids_reject_even_with_known_issue(self):
        sources = fixture_sources()
        duplicate = by_type(quality.build_issue_catalog(sources), "duplicate_raw_titles")
        result = quality.validate_proposals([
            {"issue_id": duplicate["issue_id"], "title": "Fix duplicate titles"},
            {"issue_id": duplicate["issue_id"], "title": "Fix duplicate titles", "source_ids": ["scan:latest", "unknown-source"]},
        ], sources)
        self.assertEqual(result["accepted"], [])
        self.assertEqual([item["reason"] for item in result["rejected"]], ["missing_supporting_source_ids", "unknown_source_ids"])

    def test_explicit_issue_id_still_rejects_unsupported_and_false_premises(self):
        sources = fixture_sources()
        catalog = quality.build_issue_catalog(sources)
        duplicate = by_type(catalog, "duplicate_raw_titles")
        canonical = by_type(catalog, "homepage_canonical_targets")
        result = quality.validate_proposals([
            {"issue_id": duplicate["issue_id"], "title": "Add 200-300 words to every matching page", "source_ids": ["scan:latest"]},
            {"issue_id": duplicate["issue_id"], "title": "Add FAQ schema because Google rich results", "source_ids": ["scan:latest"]},
            {"issue_id": duplicate["issue_id"], "reason": "circular canonical", "source_ids": ["scan:latest"]},
            {"issue_id": canonical["issue_id"], "reason": "circular canonical", "source_ids": ["scan:latest"]},
        ], sources)
        self.assertEqual(result["accepted"], [])
        self.assertEqual([item["reason"] for item in result["rejected"]], [
            "unsupported_or_policy_rejected",
            "unsupported_or_policy_rejected",
            "false_premise_unsupported_by_catalog",
            "false_premise_unsupported_by_catalog",
        ])

    def test_summary_only_raw_sparse_count_builds_grouped_issue(self):
        sources = [{"id": "summary", "facts": {"raw_sparse_count": 33, "sampled_raw_sparse_pages": [{"url": "https://quoteotter.com/insurance/homeinsurance"}, {"url": "https://quoteotter.com/about"}]}}, {"id": "guide2167", "facts": {"url": "https://quoteotter.com/blog/compare-home-insurance-quotes-apples-to-apples", "raw_body_words": 2167, "body_coverage": "full", "schema_types": ["Article", "BreadcrumbList"]}}]
        raw = by_type(quality.build_issue_catalog(sources), "raw_content_delivery")
        self.assertEqual((raw["affected_url_count"], raw["affected_urls_sampled"], raw["evidence"][0]["source_id"]), (33, True, "summary"))
        self.assertIn("raw_sparse_count", raw["evidence"][0]["field"])

    def test_canonical_cycle_requires_actual_two_node_cycle(self):
        sources = [{"id": "a", "facts": {"url": "https://example.com/a", "canonical": "https://example.com/b"}}, {"id": "b", "facts": {"url": "https://example.com/b", "canonical": "https://example.com/a"}}, {"id": "home", "facts": {"url": "https://example.com/", "canonical": "https://example.com/"}}]
        cycles = [item for item in quality.build_issue_catalog(sources) if item["issue_type"] == "canonical_cycle"]
        self.assertEqual(len(cycles), 1)
        self.assertEqual(set(cycles[0]["affected_urls"]), {"https://example.com/a", "https://example.com/b"})
        result = quality.validate_proposals([{"title": "Fix circular canonical", "reason": "canonical cycle", "source_ids": ["a"]}], sources)
        self.assertEqual([item["issue_type"] for item in result["accepted"]], ["canonical_cycle"])

    def test_followup_validation_rejects_human_clarification_and_repeats(self):
        self.assertFalse(quality.validate_followup("Could you please specify which page?", "intent", [])["allowed"])
        self.assertFalse(quality.validate_followup("Check canonical mismatch", "intent", ["Check canonical mismatch"])["allowed"])
        self.assertTrue(quality.validate_followup("Check whether the canonical mismatch appears on captured insurance routes", "intent", [])["allowed"])


if __name__ == "__main__":
    unittest.main()
