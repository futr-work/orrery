import json
import tempfile
import unittest

import orrery
import growth


QUOTE_DOMAIN = "quoteotter.example"


def page(url, title="Home", canonical=None, body="Compare options before requesting quotes."):
    return {
        "id": url.rsplit("/", 2)[-2] or "home",
        "url": url,
        "status_code": 200,
        "title": title,
        "canonical": canonical or url,
        "meta_description": f"{title} description",
        "h1": [title],
        "schema_types": ["WebPage"],
        "content_evidence": {"coverage": "full", "word_count": 120, "paragraphs": [{"text": body}]},
        "text_excerpt": body,
    }


class FakeNvidia:
    def __init__(self, text):
        self.text = text
        self.calls = []

    def configured(self):
        return True

    def answer_fixed_evidence(self, question, evidence, timeout_seconds=35):
        self.calls.append({"question": question, "evidence": evidence, "timeout_seconds": timeout_seconds})
        if isinstance(self.text, Exception):
            raise self.text
        return {"text": self.text, "usage": {"prompt_tokens": 1}}


class GrowthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = orrery.MissionStore(orrery.Path(self.tmp.name))
        self.project = self.store.create_project({"name": "QuoteOtter", "brand": "QuoteOtter", "domain": QUOTE_DOMAIN, "scenario": "local"})
        self.service = growth.GrowthService(self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def seed_scan(self):
        scan, created = self.store.create_site_scan({"url": f"https://{QUOTE_DOMAIN}/", "client_request_id": "scan-growth", "crawl_mode": "full"})
        self.assertTrue(created)
        return self.store.update_site_scan(scan["id"], {
            "status": "completed",
            "completed_at": "2026-10-08T00:00:00Z",
            "pages": [
                page(f"https://{QUOTE_DOMAIN}/insurance/home-insurance/", "Compare Home Insurance", canonical=f"https://{QUOTE_DOMAIN}/"),
                page(f"https://{QUOTE_DOMAIN}/about/", "About QuoteOtter"),
            ],
            "findings": [{"id": "f1", "title": "Canonical", "affected_urls": [f"https://{QUOTE_DOMAIN}/insurance/home-insurance/"], "reason": "Captured canonical points to the homepage."}],
            "progress": {"pages_scanned": 2, "requests": 3, "elapsed_seconds": 1},
        })

    def import_gsc(self, request="gsc-base", start="2026-09-01", end="2026-09-07", clicks=10, impressions=100):
        csv_text = "Top pages,Clicks,Impressions,CTR,Position\n" + (
            f"https://{QUOTE_DOMAIN}/insurance/home-insurance/,\"{clicks:,}\",\"{impressions:,}\",{(clicks / impressions if impressions else 0):.6f},8.5\n"
        )
        return self.service.import_metrics(self.project["id"], {"source_kind": "gsc", "start_date": start, "end_date": end, "csv": csv_text, "client_request_id": request})

    def import_posthog(self, request="ph-base", start="2026-09-01", end="2026-09-07", sessions=50, conversions=4):
        csv_text = "Path,Sessions,Conversions\n/insurance/home-insurance/,%s,%s\n" % (sessions, conversions)
        return self.service.import_metrics(self.project["id"], {"source_kind": "posthog", "start_date": start, "end_date": end, "csv": csv_text, "client_request_id": request, "conversion_goal": "lead_submit", "traffic_segment": "organic_search", "source_domain": QUOTE_DOMAIN})

    def test_native_source_contract_is_explicit_and_invalid_output_is_preserved_as_unchecked(self):
        self.seed_scan()
        provider = FakeNvidia(json.dumps({"revised_text": "Compare options before requesting quotes.",
                                         "evidence_refs": [{"evidence_id": "e1", "supporting_quote": "Compare Home Insurance"}]}))
        service = growth.GrowthService(self.store, provider)
        cycle = service.create_draft(self.project["id"], {"mode": "nvidia", "page_url": f"https://{QUOTE_DOMAIN}/insurance/home-insurance/", "client_request_id": "bad-reference-shape"})
        self.assertEqual(cycle["status"], "draft_held")
        self.assertEqual(cycle["budget"]["actual_calls"], 1)
        self.assertEqual(cycle["writer_response"]["claims_status"], "unchecked_model_output")
        self.assertIn("evidence_id", cycle["writer_response"]["text"])
        self.assertEqual(cycle["versions"], [])
        self.assertIn('"id":"e1"', provider.calls[0]["question"])

    def test_sparse_about_metadata_packet_proposes_route_specific_values_without_metrics(self):
        scan, _ = self.store.create_site_scan({"url": f"https://{QUOTE_DOMAIN}/", "client_request_id": "about-snapshot"})
        about = page(f"https://{QUOTE_DOMAIN}/about/", "Compare Local Service Quotes", canonical=f"https://{QUOTE_DOMAIN}/")
        about["h1"] = []
        self.store.update_site_scan(scan["id"], {"status": "completed", "pages": [about], "progress": {"pages_scanned": 1, "requests": 1, "elapsed_seconds": 1}})
        cycle = self.service.create_draft(self.project["id"], {"mode": "manual", "page_url": about["url"], "client_request_id": "about-metadata"})
        self.assertEqual(cycle["status"], "draft_requires_human_review")
        draft = cycle["versions"][-1]["text"]
        self.assertIn("- Title: About QuoteOtter", draft)
        self.assertIn("- H1: About QuoteOtter", draft)
        self.assertIn(f"- Canonical: https://{QUOTE_DOMAIN}/about/", draft)
        self.assertEqual(cycle["budget"]["actual_calls"], 0)
        self.assertEqual(cycle["frozen_evidence"]["gsc_baseline"]["status"], "unknown")

    def test_writer_receives_distinct_body_evidence_instead_of_labels_and_duplicate_description(self):
        captured = page(f"https://{QUOTE_DOMAIN}/guide/", "Comparison guide")
        captured["content_evidence"]["paragraphs"] = [
            {"excerpt": "Consumer guide"}, {"excerpt": captured["meta_description"]},
            {"excerpt": "Match policy forms and deductible terms before comparing premiums from different providers."},
            {"excerpt": "Check exclusions and endorsements separately so that price comparisons retain equivalent cover."},
        ]
        evidence = self.service._page_evidence(captured, {})
        body = [item["observed"] for item in evidence if item["field"] == "paragraph_excerpt"]
        self.assertEqual(len(body), 2)
        self.assertTrue(body[0].startswith("Match policy forms"))
        self.assertNotIn("Consumer guide", body)
        self.assertNotIn(captured["meta_description"], body)

    def test_import_metrics_validates_domain_limits_numbers_and_idempotence(self):
        first = self.import_gsc(clicks=1000, impressions=2000)
        second = self.import_gsc(clicks=1, impressions=2)
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(first["metrics"][0]["clicks"], 1000)
        self.assertEqual(first["source_label"], "uploaded_export/user-supplied")
        self.assertNotIn("csv", json.dumps(first).lower())

        with self.assertRaisesRegex(ValueError, "Clicks cannot exceed"):
            self.service.import_metrics(self.project["id"], {"source_kind": "gsc", "start_date": "2026-09-01", "end_date": "2026-09-07", "client_request_id": "bad-clicks", "csv": f"URL,Clicks,Impressions,CTR,Position\nhttps://{QUOTE_DOMAIN}/x,5,4,10%,1\n"})
        with self.assertRaisesRegex(ValueError, "project domain"):
            self.service.import_metrics(self.project["id"], {"source_kind": "gsc", "start_date": "2026-09-01", "end_date": "2026-09-07", "client_request_id": "bad-domain", "csv": "URL,Clicks,Impressions,CTR,Position\nhttps://other.example/x,1,4,10%,1\n"})
        with self.assertRaisesRegex(ValueError, "query/date/device"):
            self.service.import_metrics(self.project["id"], {"source_kind": "gsc", "start_date": "2026-09-01", "end_date": "2026-09-07", "client_request_id": "bad-query", "csv": f"Query,Clicks,Impressions,CTR,Position\nfoo,1,4,10%,1\n"})
        with self.assertRaisesRegex(ValueError, "personal data"):
            self.service.import_metrics(self.project["id"], {"source_kind": "posthog", "start_date": "2026-09-01", "end_date": "2026-09-07", "client_request_id": "bad-pii", "conversion_goal": "lead", "traffic_segment": "unknown", "source_domain": QUOTE_DOMAIN, "csv": "Path,Sessions,Conversions,Email\n/x,1,0,a@example.com\n"})
        with self.assertRaisesRegex(ValueError, "duplicate headers"):
            self.service.import_metrics(self.project["id"], {"source_kind": "gsc", "start_date": "2026-09-01", "end_date": "2026-09-07", "client_request_id": "dup-head", "csv": f"URL,Clicks,Clicks,Impressions,CTR,Position\nhttps://{QUOTE_DOMAIN}/x,1,1,4,10%,1\n"})
        with self.assertRaisesRegex(ValueError, "source_domain"):
            self.service.import_metrics(self.project["id"], {"source_kind": "posthog", "start_date": "2026-09-01", "end_date": "2026-09-07", "client_request_id": "ph-nosource", "conversion_goal": "lead", "traffic_segment": "unknown", "csv": "Path,Sessions,Conversions\n/x,0,0\n"})
        with self.assertRaisesRegex(ValueError, "source_domain"):
            self.service.import_metrics(self.project["id"], {"source_kind": "gsc", "start_date": "2026-09-01", "end_date": "2026-09-07", "client_request_id": "gsc-relative", "csv": "URL,Clicks,Impressions,CTR,Position\n/x,0,0,0,1\n"})
        with self.assertRaisesRegex(ValueError, "CTR contradicts"):
            self.service.import_metrics(self.project["id"], {"source_kind": "gsc", "start_date": "2026-09-01", "end_date": "2026-09-07", "client_request_id": "bad-ctr", "csv": f"URL,Clicks,Impressions,CTR,Position\nhttps://{QUOTE_DOMAIN}/x,1,20,0.10,1\n"})

    def test_overview_ranks_existing_captured_page_opportunities_with_baselines(self):
        scan = self.seed_scan()
        gsc = self.import_gsc()
        ph = self.import_posthog()
        overview = self.service.overview(self.project["id"])
        self.assertEqual(overview["imports"][0]["project_id"], self.project["id"])
        self.assertTrue(overview["opportunities"])
        opp = overview["opportunities"][0]
        self.assertEqual(opp["scan_id"], scan["id"])
        self.assertEqual(opp["page_url"], f"https://{QUOTE_DOMAIN}/insurance/home-insurance/")
        self.assertIn(gsc["id"], opp["source_import_ids"])
        self.assertIn(ph["id"], opp["source_import_ids"])
        self.assertEqual(opp["gsc_baseline"]["status"], "observed")
        self.assertTrue(opp["evidence"])
        self.assertLessEqual(len(overview["opportunities"]), 5)

    def test_manual_cycle_approval_publication_evaluation_and_restart_survive(self):
        self.seed_scan()
        base_gsc = self.import_gsc()
        base_ph = self.import_posthog()
        cycle = self.service.create_draft(self.project["id"], {"mode": "manual", "page_url": f"https://{QUOTE_DOMAIN}/insurance/home-insurance/", "client_request_id": "draft-1"})
        self.assertEqual(cycle["status"], "draft_requires_human_review")
        self.assertIn("Partial revision packet", cycle["versions"][-1]["text"])
        self.assertIn("Proposed metadata values", cycle["versions"][-1]["text"])
        self.assertIn("rollback", cycle["versions"][-1]["rollback_scope"])
        hash_ = cycle["versions"][-1]["hash"]

        approved = self.service.approve(self.project["id"], cycle["id"], {"expected_hash": hash_, "expected_version": 1, "revised_text": "Human reviewed revision based only on preserved evidence.", "reviewer": "tester"})
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(len(approved["versions"]), 2)
        pub = self.service.record_publication(self.project["id"], cycle["id"], {"expected_hash": approved["versions"][-1]["hash"], "expected_version": approved["versions"][-1]["version"], "url": approved["target_url"], "published_date": "2026-09-08"})
        self.assertEqual(pub["publication"]["reporting_basis"], "user-reported publication; CMS write and live verification not claimed")
        self.assertTrue(pub["history"])
        self.assertTrue(pub["frozen_baseline_imports"])

        follow_gsc = self.import_gsc("gsc-follow", "2026-09-09", "2026-09-15", clicks=12, impressions=120)
        follow_ph = self.import_posthog("ph-follow", "2026-09-09", "2026-09-15", sessions=60, conversions=6)
        evaluated = self.service.evaluate(self.project["id"], cycle["id"], {"followup_import_ids": [follow_gsc["id"], follow_ph["id"]]})
        self.assertEqual(evaluated["evaluation"]["status"], "observed")
        self.assertEqual(evaluated["evaluation"]["causality"], "not_claimed")
        gsc_delta = next(item for item in evaluated["evaluation"]["deltas"] if item["source_kind"] == "gsc")
        self.assertIn("ctr", gsc_delta["observed_deltas"])
        self.assertEqual({d["baseline_import_id"] for d in evaluated["evaluation"]["deltas"]}, {base_gsc["id"], base_ph["id"]})
        exported = self.service.export_markdown(evaluated)
        self.assertIn("observed changes only", exported)
        self.assertIn("Baseline imports", exported)
        self.assertIn(base_gsc["id"], exported)
        self.assertIn("Approval and publication", exported)
        self.assertIn("Publication reported", exported)
        self.assertIn("Evaluation", exported)
        self.assertIn("Journal", exported)
        self.assertIn("uploaded_export/user-supplied", exported)

        restarted = growth.GrowthService(self.store)
        reloaded = restarted.get_cycle(self.project["id"], cycle["id"])
        self.assertEqual(reloaded["status"], "evaluated")
        self.assertEqual(len(reloaded["evaluations"]), 1)

    def test_evaluation_requires_nonoverlap_equal_length_matching_goal(self):
        self.seed_scan()
        self.import_gsc()
        cycle = self.service.create_draft(self.project["id"], {"mode": "manual", "page_url": f"https://{QUOTE_DOMAIN}/insurance/home-insurance/", "client_request_id": "overlap-draft"})
        approved = self.service.approve(self.project["id"], cycle["id"], {"expected_hash": cycle["versions"][-1]["hash"], "expected_version": cycle["versions"][-1]["version"]})
        self.service.record_publication(self.project["id"], cycle["id"], {"expected_hash": approved["versions"][-1]["hash"], "expected_version": approved["versions"][-1]["version"], "url": approved["target_url"], "published_date": "2026-09-04"})
        follow = self.import_gsc("gsc-overlap", "2026-09-05", "2026-09-11", clicks=11, impressions=110)
        result = self.service.evaluate(self.project["id"], cycle["id"], {"followup_import_ids": [follow["id"]]})
        self.assertEqual(result["status"], "needs_more_data")
        self.assertIn("overlap", result["evaluation"]["reason"])


    def test_no_import_overview_exposes_pages_and_explicit_page_draft_has_unknown_metrics(self):
        self.seed_scan()
        overview = self.service.overview(self.project["id"])
        self.assertEqual(overview["imports"], [])
        self.assertTrue(any(item["url"].endswith("/about/") for item in overview["pages"]))
        cycle = self.service.create_draft(self.project["id"], {"mode": "manual", "page_url": f"https://{QUOTE_DOMAIN}/about/", "client_request_id": "about-manual"})
        self.assertEqual(cycle["status"], "draft_requires_human_review")
        self.assertEqual(cycle["frozen_evidence"]["gsc_baseline"], {"status": "unknown"})
        self.assertEqual(cycle["frozen_evidence"]["posthog_baseline"], {"status": "unknown"})
        self.assertEqual(cycle["target_url"], f"https://{QUOTE_DOMAIN}/about/")


    def test_evaluate_before_publication_is_rejected_without_status_overwrite(self):
        self.seed_scan()
        self.import_gsc()
        cycle = self.service.create_draft(self.project["id"], {"mode": "manual", "page_url": f"https://{QUOTE_DOMAIN}/insurance/home-insurance/", "client_request_id": "eval-too-early"})
        with self.assertRaisesRegex(ValueError, "reported publication"):
            self.service.evaluate(self.project["id"], cycle["id"], {"followup_import_ids": []})
        self.assertEqual(self.service.get_cycle(self.project["id"], cycle["id"])["status"], "draft_requires_human_review")


    def test_all_zero_exposure_evaluation_waits_for_more_data(self):
        self.seed_scan()
        base = self.import_gsc("zero-base", "2026-09-01", "2026-09-07", clicks=0, impressions=0)
        cycle = self.service.create_draft(self.project["id"], {"mode": "manual", "page_url": f"https://{QUOTE_DOMAIN}/insurance/home-insurance/", "client_request_id": "zero-draft"})
        approved = self.service.approve(self.project["id"], cycle["id"], {"expected_hash": cycle["versions"][-1]["hash"], "expected_version": cycle["versions"][-1]["version"]})
        self.service.record_publication(self.project["id"], cycle["id"], {"expected_hash": approved["versions"][-1]["hash"], "expected_version": approved["versions"][-1]["version"], "url": approved["target_url"], "published_date": "2026-09-08"})
        follow = self.import_gsc("zero-follow", "2026-09-09", "2026-09-15", clicks=0, impressions=0)
        result = self.service.evaluate(self.project["id"], cycle["id"], {"followup_import_ids": [follow["id"]]})
        self.assertEqual(result["status"], "needs_more_data")
        self.assertIn("no exposure", result["evaluation"]["reason"])

    def test_nvidia_draft_requires_exact_supplied_evidence_refs_and_holds_on_failure(self):
        self.seed_scan()
        self.import_gsc()
        empty_refs = growth.GrowthService(self.store, FakeNvidia(json.dumps({"revised_text": "Use unsupported proof.", "evidence_refs": []})))
        empty = empty_refs.create_draft(self.project["id"], {"mode": "nvidia", "page_url": f"https://{QUOTE_DOMAIN}/insurance/home-insurance/", "client_request_id": "nv-empty"})
        self.assertEqual(empty["status"], "draft_held")
        self.assertEqual(empty["budget"]["actual_calls"], 1)

        with self.assertRaisesRegex(ValueError, "max_calls"):
            self.service.create_draft(self.project["id"], {"mode": "nvidia", "page_url": f"https://{QUOTE_DOMAIN}/insurance/home-insurance/", "client_request_id": "nv-zero", "max_calls": 0})
        with self.assertRaisesRegex(ValueError, "finite"):
            self.service.create_draft(self.project["id"], {"mode": "nvidia", "page_url": f"https://{QUOTE_DOMAIN}/insurance/home-insurance/", "client_request_id": "nv-nan", "max_seconds": "nan"})

        leaking = growth.GrowthService(self.store, FakeNvidia(RuntimeError("transport failed PRIVATE_TOKEN_VALUE")))
        leaked = leaking.create_draft(self.project["id"], {"mode": "nvidia", "page_url": f"https://{QUOTE_DOMAIN}/insurance/home-insurance/", "client_request_id": "nv-leak"})
        self.assertEqual(leaked["safe_error_reason"], "NVIDIA request failed or returned unusable draft output")
        self.assertNotIn("PRIVATE_TOKEN_VALUE", json.dumps(leaked))

        bad = growth.GrowthService(self.store, FakeNvidia(json.dumps({"revised_text": "Use unsupported proof.", "evidence_refs": [{"id": "e1", "supporting_quote": "not in evidence"}]})))
        held = bad.create_draft(self.project["id"], {"mode": "nvidia", "page_url": f"https://{QUOTE_DOMAIN}/insurance/home-insurance/", "client_request_id": "nv-bad"})
        self.assertEqual(held["status"], "draft_held")
        self.assertEqual(held["timeline"][2]["status"], "held")
        self.assertIn("evidence references", held["safe_error_reason"])
        self.assertEqual(held["budget"]["actual_calls"], 1)
        self.assertNotIn("unsupported proof", json.dumps(held["versions"]).lower())
        self.assertEqual(held["writer_response"]["claims_status"], "unchecked_model_output")

        good_text = json.dumps({"revised_text": "Revise the page using the captured title.\n\nKeep the canonical evidence visible.", "evidence_refs": [{"id": "e1", "supporting_quote": "Compare Home Insurance"}]})
        good_provider = FakeNvidia(good_text)
        good = growth.GrowthService(self.store, good_provider)
        cycle = good.create_draft(self.project["id"], {"mode": "nvidia", "page_url": f"https://{QUOTE_DOMAIN}/insurance/home-insurance/", "client_request_id": "nv-good"})
        self.assertEqual(cycle["status"], "draft_requires_human_review")
        self.assertEqual(len(good_provider.calls), 1)
        self.assertIn("model_raw", cycle["versions"][-1])
        self.assertEqual(cycle["versions"][-1]["model_refs"][0]["id"], "e1")
        self.assertIn("\n\n", cycle["versions"][-1]["text"])

    def test_nvidia_numeric_claims_are_unit_scoped_to_cited_evidence(self):
        scan, created = self.store.create_site_scan({"url": f"https://{QUOTE_DOMAIN}/", "client_request_id": "numeric-claims", "crawl_mode": "full"})
        self.assertTrue(created)
        numeric_page = page(
            f"https://{QUOTE_DOMAIN}/deductibles/",
            "Deductible guide",
            body="Quoted deductible examples include $1,000 and a 10% deposit for comparison only.",
        )
        self.store.update_site_scan(scan["id"], {"status": "completed", "pages": [numeric_page], "progress": {"pages_scanned": 1, "requests": 1, "elapsed_seconds": 1}})

        supported = growth.GrowthService(
            self.store,
            FakeNvidia(json.dumps({
                "revised_text": "Compare deductibles using the cited $1000 example and 10% deposit.",
                "evidence_refs": [{"id": "e5", "supporting_quote": "Quoted deductible examples include $1,000 and a 10% deposit for comparison only."}],
            })),
        ).create_draft(self.project["id"], {"mode": "nvidia", "page_url": numeric_page["url"], "client_request_id": "numeric-supported"})
        self.assertEqual(supported["status"], "draft_requires_human_review")

        unsupported_substring = growth.GrowthService(
            self.store,
            FakeNvidia(json.dumps({
                "revised_text": "Compare a 10 dollar deductible before choosing.",
                "evidence_refs": [{"id": "e5", "supporting_quote": "Quoted deductible examples include $1,000 and a 10% deposit for comparison only."}],
            })),
        ).create_draft(self.project["id"], {"mode": "nvidia", "page_url": numeric_page["url"], "client_request_id": "numeric-substring"})
        self.assertEqual(unsupported_substring["status"], "draft_held")
        self.assertIn("unsupported numerical", unsupported_substring["safe_error_reason"])

    def test_nvidia_numeric_claims_preserve_sign_and_large_integer_integrity(self):
        scan, created = self.store.create_site_scan({"url": f"https://{QUOTE_DOMAIN}/", "client_request_id": "numeric-integrity", "crawl_mode": "full"})
        self.assertTrue(created)
        signed_page = page(
            f"https://{QUOTE_DOMAIN}/signed-adjustments/",
            "Signed adjustments",
            body="Adjustment evidence includes -$10.00 for a signed credit example.",
        )
        unsigned_page = page(
            f"https://{QUOTE_DOMAIN}/unsigned-adjustments/",
            "Unsigned adjustments",
            body="Adjustment evidence includes $10.00 for an unsigned fee example.",
        )
        large_page = page(
            f"https://{QUOTE_DOMAIN}/large-numbers/",
            "Large numbers",
            body="Large control number 123456789012345678901234567890123456 is cited only for token checks.",
        )
        self.store.update_site_scan(scan["id"], {"status": "completed", "pages": [signed_page, unsigned_page, large_page], "progress": {"pages_scanned": 3, "requests": 3, "elapsed_seconds": 1}})

        supported_signed = growth.GrowthService(
            self.store,
            FakeNvidia(json.dumps({
                "revised_text": "Use the cited $-10 adjustment only as an example.",
                "evidence_refs": [{"id": "e5", "supporting_quote": "Adjustment evidence includes -$10.00 for a signed credit example."}],
            })),
        ).create_draft(self.project["id"], {"mode": "nvidia", "page_url": signed_page["url"], "client_request_id": "signed-supported"})
        self.assertEqual(supported_signed["status"], "draft_requires_human_review")

        sign_mismatch = growth.GrowthService(
            self.store,
            FakeNvidia(json.dumps({
                "revised_text": "Use -$10.00 as the adjustment.",
                "evidence_refs": [{"id": "e5", "supporting_quote": "Adjustment evidence includes $10.00 for an unsigned fee example."}],
            })),
        ).create_draft(self.project["id"], {"mode": "nvidia", "page_url": unsigned_page["url"], "client_request_id": "signed-mismatch"})
        self.assertEqual(sign_mismatch["status"], "draft_held")
        self.assertIn("unsupported numerical", sign_mismatch["safe_error_reason"])

        large_mismatch = growth.GrowthService(
            self.store,
            FakeNvidia(json.dumps({
                "revised_text": "Large control number 123456789012345678901234567890123457 should be checked.",
                "evidence_refs": [{"id": "e5", "supporting_quote": "Large control number 123456789012345678901234567890123456 is cited only for token checks."}],
            })),
        ).create_draft(self.project["id"], {"mode": "nvidia", "page_url": large_page["url"], "client_request_id": "large-mismatch"})
        self.assertEqual(large_mismatch["status"], "draft_held")
        self.assertIn("unsupported numerical", large_mismatch["safe_error_reason"])

    def test_nvidia_unchanged_reader_facing_draft_is_held_and_manual_packet_is_not_delta_gain(self):
        scan, created = self.store.create_site_scan({"url": f"https://{QUOTE_DOMAIN}/", "client_request_id": "unchanged-delta", "crawl_mode": "full"})
        self.assertTrue(created)
        unchanged_page = page(
            f"https://{QUOTE_DOMAIN}/guide/",
            "Comparison guide",
            body="Match policy forms and deductible terms before comparing premiums from different providers.",
        )
        self.store.update_site_scan(scan["id"], {"status": "completed", "pages": [unchanged_page], "progress": {"pages_scanned": 1, "requests": 1, "elapsed_seconds": 1}})

        unchanged_model = growth.GrowthService(
            self.store,
            FakeNvidia(json.dumps({
                "revised_text": "Match policy forms and deductible terms before comparing premiums from different providers.",
                "evidence_refs": [{"id": "e5", "supporting_quote": "Match policy forms and deductible terms before comparing premiums from different providers."}],
            })),
        ).create_draft(self.project["id"], {"mode": "nvidia", "page_url": unchanged_page["url"], "client_request_id": "unchanged-model"})
        self.assertEqual(unchanged_model["status"], "draft_held")
        self.assertIn("did not change", unchanged_model["safe_error_reason"])

        manual = self.service.create_draft(self.project["id"], {"mode": "manual", "page_url": unchanged_page["url"], "client_request_id": "manual-delta"})
        version = manual["versions"][-1]
        self.assertEqual(version["provenance_status"], "provenance_checked")
        self.assertEqual(version["revision_delta"]["status"], "unknown")
        self.assertIn("packet", version["revision_delta"]["summary"])
        self.assertEqual(manual["writer_response"]["claims_status"], "manual_packet_not_reader_facing")
        approved = self.service.approve(self.project["id"], manual["id"], {"expected_hash": version["hash"], "expected_version": version["version"], "reviewer": "tester"})
        approved_delta = approved["versions"][-1]["revision_delta"]
        self.assertEqual(approved_delta["status"], "unknown")
        self.assertTrue(approved_delta["reviewed_by_human"])
        self.assertIn("does not prove", approved_delta["summary"])

    def test_editorial_guidance_is_wired_into_opportunity_cycle_prompt_and_export(self):
        card = {
            "id": "CONTENT-02",
            "title": "Avoid no-op rewrites",
            "source_url": "https://example.test/backlinko",
            "principle": "Change only when the reader-facing page improves.",
            "acceptance_criteria": ["Draft includes a specific reader benefit."],
            "caveats": ["Do not dress source excerpts as improvements."],
            "authors": ["Backlinko"],
            "updated_at": "2026-10-10T00:00:00Z",
        }

        def guidance_for_action(action):
            self.assertIn("suggested_guidance_ids", action)
            return [card]

        def page_review(page_data, action=None):
            return {
                "evidence_adequacy": "partial",
                "editable_questions": ["What intent does this page satisfy?"],
                "intent_hypotheses": ["The reader wants comparison criteria."],
            }

        previous_guidance = growth.guidance_for_action
        previous_review = growth.page_review
        growth.guidance_for_action = guidance_for_action
        growth.page_review = page_review
        try:
            scan, created = self.store.create_site_scan({"url": f"https://{QUOTE_DOMAIN}/", "client_request_id": "guidance-scan", "crawl_mode": "full"})
            self.assertTrue(created)
            guided_page = page(f"https://{QUOTE_DOMAIN}/guide/", "Comparison guide")
            self.store.update_site_scan(scan["id"], {"status": "completed", "pages": [guided_page], "progress": {"pages_scanned": 1, "requests": 1, "elapsed_seconds": 1}})
            overview = self.service.overview(self.project["id"])
            opportunity = next(item for item in overview["opportunities"] if item["page_url"] == guided_page["url"])
            self.assertEqual(opportunity["editorial_guidance"][0]["id"], "CONTENT-02")
            self.assertEqual(opportunity["editorial_review"]["evidence_adequacy"], "partial")

            provider = FakeNvidia(json.dumps({
                "revised_text": "Use comparison criteria that help readers verify providers before requesting quotes.",
                "evidence_refs": [{"id": "e5", "supporting_quote": "Compare options before requesting quotes."}],
            }))
            guided = growth.GrowthService(self.store, provider).create_draft(
                self.project["id"],
                {"mode": "nvidia", "page_url": guided_page["url"], "client_request_id": "guided-native"},
            )
            self.assertEqual(guided["frozen_evidence"]["editorial_guidance"][0]["id"], "CONTENT-02")
            self.assertIn("CONTENT-02", provider.calls[0]["evidence"])
            self.assertIn("CONTENT-02", self.service.export_markdown(guided))
        finally:
            growth.guidance_for_action = previous_guidance
            growth.page_review = previous_review


    def test_version_sequence_retains_original_and_marks_human_revisions(self):
        self.seed_scan()
        cycle = self.service.create_draft(self.project["id"], {"mode": "manual", "page_url": f"https://{QUOTE_DOMAIN}/about/", "client_request_id": "many-versions"})
        first_hash = cycle["versions"][-1]["hash"]
        current = self.service.approve(self.project["id"], cycle["id"], {"expected_hash": first_hash, "expected_version": 1, "revised_text": "Revision 2", "reviewer": "tester"})
        for expected in range(3, 24):
            current = self.service.approve(
                self.project["id"],
                cycle["id"],
                {
                    "expected_hash": current["versions"][-1]["hash"],
                    "expected_version": current["versions"][-1]["version"],
                    "revised_text": f"Revision {expected}",
                    "reviewer": "tester",
                },
            )
        versions = current["versions"]
        self.assertEqual(len(versions), 20)
        self.assertEqual(versions[0]["version"], 1)
        self.assertEqual(versions[-1]["version"], 23)
        self.assertEqual(versions[-1]["provenance_status"], "human_revision_requires_manual_factcheck")
        self.assertEqual(len(current["approval_history"]), 20)

    def test_cross_project_cycle_access_is_denied(self):
        self.seed_scan()
        self.import_gsc()
        cycle = self.service.create_draft(self.project["id"], {"mode": "manual", "page_url": f"https://{QUOTE_DOMAIN}/insurance/home-insurance/", "client_request_id": "cross-project"})
        other = self.store.create_project({"name": "Other", "brand": "Other", "domain": "other.example", "scenario": "local"})
        with self.assertRaises(KeyError):
            self.service.get_cycle(other["id"], cycle["id"])


if __name__ == "__main__":
    unittest.main()
