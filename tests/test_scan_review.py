import copy
import unittest

from scan_review import review_scan


ROOT = "https://example.com/"
SHARED = [
    "Explore our carefully selected supporting readings for your full date today.",
    "A complete date and year are required to calculate these related readings.",
]


def page(path, links=(), paragraphs=(), **extra):
    url = ROOT + path.lstrip("/")
    return {
        "id": path or "home", "url": url, "title": path.replace("-", " "),
        "internal_links": [ROOT + link.lstrip("/") for link in links],
        "internal_link_count": len(links), "internal_links_truncated": False,
        "content_evidence": {
            "scope": "main_or_article", "coverage": "full", "word_count": 100,
            "paragraphs": [{"excerpt": text, "scope": "main_or_article"} for text in paragraphs],
            "paragraph_count": len(paragraphs), "paragraphs_truncated": False,
            "external_source_count": 0, "external_sources": [], "external_sources_truncated": False,
        }, **extra,
    }


def scan(pages):
    return {"url": ROOT, "coverage": {"complete": True}, "pages": pages}


def findings(result, kind):
    return [item for item in result["findings"] if item["kind"] == kind]


class ScanReviewTests(unittest.TestCase):
    def test_normal_complete_scan_has_no_flags(self):
        result = review_scan(scan([page("", ["about"]), page("about", [""])]))
        self.assertEqual(result["findings"], [])
        self.assertEqual(result["coverage"]["navigation"]["reachable_pages"], 2)
        self.assertEqual(result["coverage"]["rendered_functionality"], "not_run")
        self.assertEqual(result["coverage"]["indexing"], "not_run")
        self.assertEqual(result["coverage"]["engine_visibility"], "not_run")

    def test_disconnected_cycle_is_one_group_not_no_inlink_orphans(self):
        pages = [page("", ["topics"]), page("topics", [""], title="Zodiac guides"),
                 page("zodiac/rat", ["zodiac/ox"], title="Rat zodiac"),
                 page("zodiac/ox", ["zodiac/rat"], title="Ox zodiac")]
        result = review_scan(scan(pages))
        nav = result["coverage"]["navigation"]
        self.assertEqual((nav["reachable_pages"], nav["unreachable_pages"], nav["disconnected_components"]), (2, 2, 1))
        finding = findings(result, "navigation_reachability")[0]
        self.assertEqual(len(finding["affected_urls"]), 2)
        self.assertNotIn("no incoming", finding["reason"])
        self.assertEqual(finding["placements"][0]["source_url"], ROOT + "topics")
        self.assertEqual(finding["observation_status"], "supported_captured_graph_observation")
        self.assertTrue(finding["evidence"][1]["observed"]["incoming_saved_page_urls"])

    def test_candidate_source_must_be_reachable(self):
        pages = [page("", ["articles"], title="Home"), page("articles", [], title="Articles"),
                 page("zodiac/rat", ["zodiac/ox"]), page("zodiac/ox", ["zodiac/rat"])]
        finding = review_scan(scan(pages))["findings"][0]
        self.assertEqual(finding["placements"], [])

    def test_shared_site_name_alone_does_not_justify_a_placement(self):
        pages = [page("", title="Example home"), page("zodiac/rat", title="Example rat zodiac")]
        finding = review_scan(scan(pages))["findings"][0]
        self.assertEqual(finding["placements"], [])

    def test_each_disconnected_weak_component_is_separate(self):
        result = review_scan(scan([page(""), page("a", ["b"]), page("b"), page("c")]))
        self.assertEqual(result["coverage"]["navigation"]["disconnected_components"], 2)
        self.assertEqual(len(findings(result, "navigation_reachability")), 2)

    def test_large_graph_retains_total_counts_while_capping_findings(self):
        pages = [page("")] + [page(f"isolated/{i}") for i in range(25)]
        result = review_scan(scan(pages))
        self.assertEqual(result["coverage"]["navigation"]["unreachable_pages"], 25)
        self.assertEqual(result["coverage"]["navigation"]["disconnected_components"], 25)
        self.assertEqual(result["summary"]["navigation_groups"], 25)
        self.assertEqual(result["summary"]["finding_total_count"], 25)
        self.assertEqual(result["summary"]["finding_count"], 20)
        self.assertTrue(result["summary"]["findings_truncated"])

    def test_large_component_uses_bounded_placement_review_without_losing_graph_counts(self):
        paths = [f"articles/{i}" for i in range(260)]
        pages = [page("", paths)] + [page(path, title="Zodiac articles") for path in paths]
        pages += [page(f"zodiac/{i}", [f"zodiac/{(i+1) % 7}"], title="Zodiac topic") for i in range(7)]
        result = review_scan(scan(pages))
        nav = result["coverage"]["navigation"]
        self.assertEqual((nav["reachable_pages"], nav["unreachable_pages"]), (261, 7))
        finding = findings(result, "navigation_reachability")[0]
        self.assertEqual(len(finding["affected_urls"]), 7)
        self.assertEqual(finding["placement_review_scope"]["reachable_candidates_considered"], 200)
        self.assertEqual(finding["placement_review_scope"]["destination_examples_considered"], 5)
        self.assertTrue(finding["placements"][0]["source_url"].startswith(ROOT + "articles/"))

    def test_malformed_saved_and_link_urls_fail_closed_without_exceptions(self):
        for mutation in ("bad_port", "bad_ipv6", "bad_link_port", "bad_start", "bad_graph_edge"):
            with self.subTest(mutation=mutation):
                data = scan([page(""), page("other")])
                if mutation == "bad_port":
                    data["pages"][1]["url"] = "https://example.com:not-a-port/other"
                elif mutation == "bad_ipv6":
                    data["pages"][1]["url"] = "https://[invalid/other"
                elif mutation == "bad_link_port":
                    data["pages"][0]["internal_links"] = ["https://example.com:invalid/other"]
                    data["pages"][0]["internal_link_count"] = 1
                elif mutation == "bad_start":
                    data["url"] = "https://[invalid/"
                else:
                    data["coverage"]["complete"] = False
                    data["link_graph"] = {"complete": True, "truncated": False,
                                          "pages": [{"url": ROOT}, {"url": ROOT + "other"}],
                                          "edges": [{"source_url": ROOT, "destination_url": "https://[invalid/"}]}
                result = review_scan(data)
                self.assertEqual(result["coverage"]["navigation"]["status"], "unknown")
                self.assertEqual(findings(result, "navigation_reachability"), [])

    def test_incomplete_or_missing_link_capture_suppresses_negative_claims(self):
        for mutation in ("coverage", "missing_links", "missing_count", "missing_flag", "truncated", "count_mismatch"):
            with self.subTest(mutation=mutation):
                data = scan([page(""), page("unlinked")])
                target = data["pages"][0]
                if mutation == "coverage":
                    data["coverage"]["complete"] = False
                elif mutation == "missing_links":
                    del target["internal_links"]
                elif mutation == "missing_count":
                    del target["internal_link_count"]
                elif mutation == "missing_flag":
                    del target["internal_links_truncated"]
                elif mutation == "truncated":
                    target["internal_links_truncated"] = True
                else:
                    target["internal_link_count"] = 2
                result = review_scan(data)
                self.assertEqual(result["coverage"]["navigation"]["status"], "unknown")
                self.assertEqual(findings(result, "navigation_reachability"), [])

    def test_start_missing_from_saved_pages_is_unknown(self):
        result = review_scan(scan([page("other")]))
        self.assertEqual(result["coverage"]["navigation"]["reason"], "crawl_start_not_in_saved_pages")
        self.assertEqual(result["findings"], [])

    def test_www_trailing_slash_and_fragment_normalize_but_query_is_preserved(self):
        home = page("", ["topic/", "read?day=1"])
        home["internal_links"][0] = "https://www.example.com/topic/#section"
        result = review_scan(scan([home, page("topic"), page("read?day=1"), page("read?day=2")]))
        self.assertEqual(result["coverage"]["navigation"]["reachable_pages"], 3)
        finding = findings(result, "navigation_reachability")[0]
        self.assertEqual(finding["affected_urls"], [ROOT + "read?day=2"])

    def test_wrong_root_canonical_does_not_collapse_distinct_paths(self):
        result = review_scan(scan([page("", ["linked"]), page("linked", canonical=ROOT), page("isolated", canonical=ROOT)]))
        self.assertEqual(result["coverage"]["navigation"]["pages_evaluated"], 3)
        self.assertEqual(findings(result, "navigation_reachability")[0]["affected_urls"], [ROOT + "isolated"])

    def test_complete_persisted_graph_does_not_require_legacy_link_fields(self):
        data = {"url": ROOT, "pages": [{"url": ROOT}, {"url": ROOT + "topic"}], "link_graph": {
            "complete": True, "truncated": False, "pages": [{"url": ROOT}, {"url": ROOT + "topic"}],
            "edges": [{"source_url": ROOT, "destination_url": ROOT + "topic"}], "edge_count": 1, "edge_total_count": 1,
        }}
        result = review_scan(data)
        self.assertEqual(result["coverage"]["navigation"]["basis"], "persisted_link_graph")
        self.assertEqual(result["findings"], [])

    def test_graph_missing_pages_or_truncated_edges_is_not_complete(self):
        for mutation in ("missing_pages", "edge_count", "truncated"):
            with self.subTest(mutation=mutation):
                data = {"url": ROOT, "pages": [{"url": ROOT}, {"url": ROOT + "topic"}], "link_graph": {
                    "complete": True, "truncated": False, "pages": [{"url": ROOT}, {"url": ROOT + "topic"}], "edges": [],
                }}
                if mutation == "missing_pages":
                    data["link_graph"]["pages"].pop()
                elif mutation == "edge_count":
                    data["link_graph"]["edge_total_count"] = 1
                else:
                    data["link_graph"]["truncated"] = True
                result = review_scan(data)
                self.assertEqual(result["coverage"]["navigation"]["status"], "unknown")
                self.assertEqual(result["findings"], [])

    def test_incomplete_graph_can_be_rebuilt_from_complete_persisted_links(self):
        data = scan([page("", ["topic"]), page("topic")])
        data["link_graph"] = {"complete": False, "pages": [], "edges": [], "truncated": True}
        result = review_scan(data)
        self.assertEqual(result["coverage"]["navigation"]["basis"], "persisted_internal_links")
        self.assertEqual(result["coverage"]["navigation"]["reachable_pages"], 2)

    def test_template_copy_preserves_unique_quotes_and_never_claims_body_duplication(self):
        pages = [page("", [f"daily/{i}" for i in range(10)])]
        for i in range(10):
            pages.append(page(f"daily/{i}", paragraphs=SHARED + [f"Unique Scripture quotation {i} about individual reflection and a particular meaningful story."]))
        result = review_scan(scan(pages))
        family = result["families"][0]
        self.assertEqual(family["page_count"], 10)
        self.assertEqual(family["recurring_paragraph_count"], 2)
        self.assertEqual(family["whole_body_similarity"], "not_established")
        self.assertEqual(len(family["example_urls"]), 5)
        finding = findings(result, "repeated_supporting_copy")[0]
        self.assertEqual(finding["title"], "Review page-specific value across repeated-template family")
        self.assertIn("Preserve unique quotations", finding["proposed_action"])
        self.assertNotIn("duplicate", finding["title"].lower())
        self.assertIn("do not add words", finding["proposed_action"])

    def test_family_threshold_uses_pages_not_paragraph_occurrences(self):
        pages = [page("", [f"daily/{i}" for i in range(10)])]
        pages += [page(f"daily/{i}", paragraphs=SHARED * 3 if i < 7 else []) for i in range(10)]
        self.assertEqual(review_scan(scan(pages))["families"], [])
        pages[-1]["content_evidence"]["paragraphs"] = [{"excerpt": text} for text in SHARED]
        family = review_scan(scan(pages))["families"][0]
        self.assertEqual(family["recurring_paragraphs"][0]["page_count"], 8)

    def test_family_requires_ten_pages_two_long_main_paragraphs(self):
        for mutation in ("nine_pages", "short", "one_paragraph", "document_scope", "counts_only"):
            with self.subTest(mutation=mutation):
                pages = [page("", [f"daily/{i}" for i in range(10)])]
                pages += [page(f"daily/{i}", paragraphs=SHARED) for i in range(10)]
                if mutation == "nine_pages":
                    pages.pop()
                for target in pages[1:]:
                    body = target["content_evidence"]
                    if mutation == "short":
                        body["paragraphs"] = [{"excerpt": "Short text"}, {"excerpt": "Other brief text"}]
                    elif mutation == "one_paragraph":
                        body["paragraphs"].pop()
                    elif mutation == "document_scope":
                        body["scope"] = "document"
                    elif mutation == "counts_only":
                        del body["paragraphs"]
                self.assertEqual(review_scan(scan(pages))["families"], [])

    def test_truncated_paragraph_samples_support_only_repeated_captured_copy(self):
        pages = [page("", [f"daily/{i}" for i in range(10)])]
        pages += [page(f"daily/{i}", paragraphs=SHARED) for i in range(10)]
        for target in pages:
            target["content_evidence"]["paragraphs_truncated"] = True
        result = review_scan(scan(pages))
        self.assertEqual(len(result["families"]), 1)
        self.assertEqual(result["families"][0]["whole_body_similarity"], "not_established")
        self.assertIn("paragraph samples do not establish", findings(result, "repeated_supporting_copy")[0]["reason"])

    def test_explicit_precision_tolerance_with_complete_zero_source_capture(self):
        claim = "Our engine provides planetary positions accurate to within 1-2 arc-minutes under these conditions."
        target = page("calculator", paragraphs=[claim])
        target["content_evidence"]["paragraphs_truncated"] = True
        result = review_scan(scan([page("", ["calculator"]), target]))
        finding = findings(result, "precision_substantiation")[0]
        self.assertEqual(finding["evidence"][0]["observed"], claim)
        self.assertIn("not that the claim is false", finding["reason"])
        self.assertIn("Validate", finding["proposed_action"])

    def test_unknown_truncated_or_present_sources_suppress_precision_proposal(self):
        for mutation in ("missing_count", "missing_flag", "truncated", "sources_present", "source_list_present", "raw_truncated"):
            with self.subTest(mutation=mutation):
                target = page("calculator", paragraphs=["The engine is accurate to within 1-2 arc-minutes."])
                body = target["content_evidence"]
                if mutation == "missing_count":
                    del body["external_source_count"]
                elif mutation == "missing_flag":
                    del body["external_sources_truncated"]
                elif mutation == "truncated":
                    body["external_sources_truncated"] = True
                elif mutation == "sources_present":
                    body["external_source_count"] = 1
                elif mutation == "source_list_present":
                    body["external_sources"] = [{"url": "https://source.example/"}]
                else:
                    body["coverage"] = "truncated"
                result = review_scan(scan([page("", ["calculator"]), target]))
                self.assertEqual(findings(result, "precision_substantiation"), [])

    def test_precision_requires_accuracy_word_and_explicit_numeric_tolerance(self):
        paragraphs = ["We have a very accurate engine.", "We support 100 positions with precision.",
                      "The result appears within 1-2 seconds.", "Our precise calculator takes 2 minutes to complete.",
                      "Our accurate engine returns results within 1-2 seconds."]
        result = review_scan(scan([page("", paragraphs=paragraphs)]))
        self.assertEqual(findings(result, "precision_substantiation"), [])

    def test_precision_accepts_explicit_plus_minus_and_tolerance_phrasing(self):
        for claim in ("Our accuracy is ± 0.1 degrees.", "Our accuracy has a tolerance of 1-2 arc-minutes."):
            with self.subTest(claim=claim):
                result = review_scan(scan([page("", paragraphs=[claim])]))
                self.assertEqual(len(findings(result, "precision_substantiation")), 1)

    def test_order_ids_are_deterministic_and_input_is_unchanged(self):
        data = scan([page("", ["linked"]), page("linked"), page("isolated")])
        original = copy.deepcopy(data)
        first = review_scan(data)
        self.assertEqual(data, original)
        data["pages"].reverse()
        self.assertEqual(first, review_scan(data))
        for finding in first["findings"]:
            for name in ("id", "kind", "severity", "priority", "title", "reason", "proposed_action", "verification_plan", "affected_urls", "evidence", "observation_status"):
                self.assertIn(name, finding)

    def test_external_pages_are_not_reviewed_for_the_project(self):
        external = page("outside")
        external["url"] = "https://different.example/outside"
        result = review_scan(scan([page(""), external]), "www.example.com")
        self.assertEqual(result["summary"]["pages_reviewed"], 1)
        self.assertEqual(result["findings"], [])

    def test_empty_scan_has_unknown_coverage(self):
        result = review_scan({})
        self.assertEqual(result["summary"]["pages_reviewed"], 0)
        self.assertEqual(result["coverage"]["content_review"]["status"], "unknown")
        self.assertEqual(result["coverage"]["navigation"]["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
