"""Tests for vertical directory packs, 7-tier link priority tags, BOFU qualification, sitemap diff, and cannibalization audit (#32)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import orrery
from discovery import (
    DiscoveryService,
    LINK_PRIORITY_TIERS,
    available_verticals,
    normalize_priority_tier,
    query_catalog,
)
from opportunities import (
    MAX_RETURNED_OVERLAPS,
    audit_cannibalization,
    diff_competitor_sitemaps,
    qualify_opportunity,
)
from tests.test_ui_freshness import InProcessUiVersionServer


class DiscoveryVerticalsAndBofuTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = orrery.MissionStore(Path(self.tmp.name))
        self.project = self.store.create_project({
            "name": "MediWells",
            "brand": "MediWells",
            "domain": "mediwells.com",
            "scenario": "product",
        })
        self.pid = self.project["id"]
        self.service = DiscoveryService(self.store)

    def test_vertical_directory_packs_and_backward_compatible_flaq_default(self):
        verts = available_verticals()
        slugs = {v["slug"] for v in verts}
        self.assertEqual(
            slugs,
            {
                "telehealth_healthcare",
                "insurance_finance",
                "local_home_services",
                "spiritual_wellness",
                "b2b_saas_devtools",
            },
        )

        default_res = query_catalog(query="producthunt")
        self.assertEqual(default_res["status"], "historical_unverified")
        self.assertEqual(default_res["vertical"], "flaq_ai")
        self.assertIn("source_url", default_res)
        self.assertTrue(any("producthunt.com" in row["domain"] for row in default_res["candidates"]))
        self.assertEqual(len(default_res["available_verticals"]), 5)

        telehealth = query_catalog(vertical="telehealth_healthcare")
        self.assertEqual(telehealth["status"], "curated_unverified")
        self.assertEqual(telehealth["vertical"], "telehealth_healthcare")
        self.assertGreaterEqual(telehealth["total"], 8)
        self.assertTrue(any(row["domain"] == "zocdoc.com" for row in telehealth["candidates"]))
        self.assertEqual(telehealth["candidates"][0]["link_priority_tier"], "tier_1_directories")
        self.assertEqual(telehealth["candidates"][0]["link_priority_tier_number"], 1)

        all_res = query_catalog(query="bbb.org", vertical="all", limit=20)
        self.assertGreaterEqual(all_res["total"], 3)

        with self.assertRaises(ValueError):
            query_catalog(vertical="nonexistent_vertical")
        for bad_limit in (0, 26, True):
            with self.assertRaises(ValueError):
                query_catalog(limit=bad_limit)
        with self.assertRaises(ValueError):
            query_catalog(query="a" * 121)

    def test_seven_tier_link_priority_tags_and_opt_in_tier_queries(self):
        self.assertEqual(len(LINK_PRIORITY_TIERS), 7)
        self.assertEqual(normalize_priority_tier(1)["slug"], "tier_1_directories")
        self.assertEqual(normalize_priority_tier("5")["slug"], "tier_5_podcasts")
        self.assertEqual(normalize_priority_tier("tier_7_press_kit_pr")["tier"], 7)
        self.assertIsNone(normalize_priority_tier(None))
        for bad in (0, 8, True, False, "tier_9_invalid"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                normalize_priority_tier(bad)

        item = self.service.save_prospect(
            self.pid,
            {"url": "https://www.zocdoc.com/", "kind": "directory", "link_priority_tier": 1},
        )
        self.assertEqual(item["link_priority_tier"], "tier_1_directories")
        self.assertEqual(item["link_priority_tier_number"], 1)

        # Ordinary slugs containing "risk-", "task-", "desk-" must NOT trip the sk- secret regex.
        for benign in (
            "https://example.com/risk-assessment-checklist",
            "https://example.com/task-management-software",
            "https://example.com/desk-booking-software",
        ):
            saved = self.service.save_prospect(self.pid, {"url": benign, "kind": "resource"})
            self.assertEqual(saved["url"], benign)
        with self.assertRaises(ValueError):
            self.service.save_prospect(self.pid, {"url": "https://example.com/", "notes": "token sk-1234567890abcdef"})

        overview = self.service.overview(self.pid)
        self.assertEqual(len(overview["link_priority_tiers"]), 7)
        self.assertEqual(len(overview["available_verticals"]), 5)
        self.assertIn("Priority Tier: tier_1_directories", self.service.export_markdown(self.pid))

        base_queries = self.service.queries(self.pid, {"topic": "telehealth"})
        self.assertEqual(len(base_queries["queries"]), 5)
        tier_queries = self.service.queries(self.pid, {"topic": "telehealth", "include_tier_queries": True})
        self.assertEqual(len(tier_queries["queries"]), 9)
        self.assertEqual(tier_queries["executed_searches"], 0)
        self.assertTrue(any(q.get("link_priority_tier") == "tier_5_podcasts" for q in tier_queries["queries"]))

    def test_bofu_qualification_routing_and_unknown_metric_preservation(self):
        expand = qualify_opportunity({
            "keyword": "glp-1 telehealth pricing",
            "funnel_stage": "bofu",
            "relevance_score": 9,
            "serp_openness": "open",
            "leverage_type": "consumer",
            "existing_domain_fit": True,
            "existing_page_url": "https://mediwells.com/glp-1-pricing",
        })
        self.assertEqual(expand["route_decision"], "expand_existing")
        self.assertFalse(expand["route_override"])

        new_page = qualify_opportunity({
            "keyword": "call tracking software for home services",
            "funnel_stage": "bofu",
            "relevance_score": 10,
            "serp_openness": "mixed",
            "leverage_type": "b2b",
            "conversion_type": "signup",
        })
        self.assertEqual(new_page["route_decision"], "new_page_existing_domain")
        self.assertIsNone(new_page["existing_domain_fit"])
        self.assertEqual(new_page["existing_domain_fit_status"], "not_measured")
        self.assertIn("existing_domain_fit", new_page["unknown_metrics"])
        self.assertEqual(new_page["search_volume_status"], "not_measured")
        self.assertEqual(new_page["difficulty_status"], "not_measured")
        self.assertIn("search_volume", new_page["unknown_metrics"])
        self.assertIn("difficulty", new_page["unknown_metrics"])

        niche = qualify_opportunity({
            "keyword": "emergency tree removal cary nc",
            "funnel_stage": "bofu",
            "relevance_score": 8,
            "serp_openness": "open",
            "leverage_type": "consumer",
            "existing_domain_fit": False,
        })
        self.assertEqual(niche["route_decision"], "new_niche_site")

        # Unmeasured relevance_score with existing_domain_fit=False must NOT recommend new_niche_site.
        niche_unmeasured = qualify_opportunity({
            "keyword": "emergency tree removal cary nc",
            "funnel_stage": "bofu",
            "serp_openness": "open",
            "existing_domain_fit": False,
        })
        self.assertEqual(niche_unmeasured["route_decision"], "deprioritize")
        self.assertIn("relevance_score", niche_unmeasured["unknown_metrics"])

        video = qualify_opportunity({
            "keyword": "best health insurance comparison",
            "funnel_stage": "bofu",
            "relevance_score": 8,
            "serp_openness": "high_da_locked",
            "leverage_type": "consumer",
        })
        self.assertEqual(video["route_decision"], "short_video")

        embed = qualify_opportunity({
            "keyword": "daily bible verse widget",
            "funnel_stage": "tofu",
            "relevance_score": 7,
            "serp_openness": "mixed",
            "leverage_type": "embeddable",
            "existing_domain_fit": True,
        })
        self.assertEqual(embed["route_decision"], "new_page_existing_domain")

        low_rel = qualify_opportunity({
            "keyword": "unrelated software news",
            "funnel_stage": "bofu",
            "relevance_score": 2,
            "serp_openness": "open",
        })
        self.assertEqual(low_rel["route_decision"], "deprioritize")

        override = qualify_opportunity({
            "keyword": "medical weight loss consultation",
            "funnel_stage": "bofu",
            "relevance_score": 9,
            "serp_openness": "high_da_locked",
            "route_decision": "new_page_existing_domain",
        })
        self.assertEqual(override["recommended_route"], "short_video")
        self.assertEqual(override["route_decision"], "new_page_existing_domain")
        self.assertTrue(override["route_override"])

        # Provenance distinguishes "recorded" (no source/date) from "measured" (source + observed_at)
        measured = qualify_opportunity({
            "keyword": "online dermatology visit",
            "search_volume": 1200,
            "source": "gsc",
            "observed_at": "2026-12-27",
        })
        self.assertEqual(measured["search_volume_status"], "measured")

        minimal = qualify_opportunity({"keyword": "online dermatology visit"})
        self.assertEqual(minimal["funnel_stage"], "unknown")
        self.assertEqual(minimal["serp_openness"], "unknown")
        self.assertEqual(minimal["relevance_status"], "not_measured")
        self.assertEqual(minimal["serp_openness_status"], "not_measured")
        self.assertIn("serp_openness", minimal["unknown_metrics"])

        for bad_payload in (
            {"keyword": ""},
            {"keyword": "ok", "relevance_score": 0},
            {"keyword": "ok", "relevance_score": 11},
            {"keyword": "ok", "relevance_score": True},
            {"keyword": "ok", "funnel_stage": "bottom"},
            {"keyword": "ok", "serp_openness": "easy"},
            {"keyword": "ok", "leverage_type": "viral"},
            {"keyword": "ok", "route_decision": "auto_publish"},
            {"keyword": "ok", "search_volume": 10**400},
            {"keyword": "ok", "notes": "api_key=supersecret"},
            {"keyword": "ok", "notes": "sk-1234567890abcdef"},
        ):
            with self.subTest(bad_payload=bad_payload), self.assertRaises(ValueError):
                qualify_opportunity(bad_payload)

    def test_opportunity_versioned_upsert_delete_and_markdown_export(self):
        first = self.service.save_opportunity(
            self.pid,
            {"keyword": "Telehealth   GLP-1 Pricing"},
        )
        self.assertEqual(first["version"], 1)
        self.assertEqual(first["funnel_stage"], "unknown")

        updated = self.service.save_opportunity(
            self.pid,
            {
                "keyword": "telehealth glp-1 pricing",
                "expected_version": 1,
                "funnel_stage": "bofu",
                "relevance_score": 9,
                "serp_openness": "open",
                "leverage_type": "consumer",
                "observed_at": "2026-12-27",
            },
        )
        self.assertEqual(updated["id"], first["id"])
        self.assertEqual(updated["created_at"], first["created_at"])
        self.assertEqual(updated["version"], 2)
        self.assertEqual(updated["funnel_stage"], "bofu")
        self.assertEqual(updated["relevance_score"], 9)

        with self.assertRaises(ValueError):
            self.service.save_opportunity(self.pid, {"keyword": "telehealth glp-1 pricing", "expected_version": 1})
        # Re-posting without expected_version must NOT silently overwrite existing fields
        with self.assertRaises(ValueError):
            self.service.save_opportunity(self.pid, {"keyword": "telehealth glp-1 pricing"})

        listed = self.service.list_opportunities(self.pid)
        self.assertEqual(len(listed["opportunities"]), 1)
        self.assertIn("Qualified BOFU opportunities", self.service.export_markdown(self.pid))

        with self.assertRaises(ValueError):
            self.service.delete_opportunity(self.pid, first["id"], expected_version=None)
        with self.assertRaises(ValueError):
            self.service.delete_opportunity(self.pid, first["id"], expected_version=1)
        deleted = self.service.delete_opportunity(self.pid, first["id"], expected_version=2)
        self.assertTrue(deleted["deleted"])
        self.assertEqual(self.service.list_opportunities(self.pid)["opportunities"], [])
        # Versioned update after delete must NOT resurrect the deleted row
        with self.assertRaises(ValueError):
            self.service.save_opportunity(self.pid, {"keyword": "telehealth glp-1 pricing", "expected_version": 2})
        with self.assertRaises(KeyError):
            self.service.delete_opportunity(self.pid, first["id"], expected_version=2)

    def test_competitor_sitemap_diff_separates_hub_and_leaf_siblings(self):
        own = [
            "https://mediwells.com/services/telehealth-weight-loss",
            "https://mediwells.com/locations/emergency-plumber-austin",
            "https://mediwells.com/locations/austin/plumbing",
            "https://mediwells.com/locations/78701/plumbing",
            "https://mediwells.com/plumbing",
            "https://mediwells.com/locations",
            "https://mediwells.com/integrations/callrail",
            "https://mediwells.com/medicare-plan",
            "https://mediwells.com/medicare-plan-g",
            "https://mediwells.com/glp-1",
            "https://mediwells.com/form-1099",
            "https://mediwells.com/locations/tx/78701",
            "https://mediwells.com/risk-assessment-checklist",
        ]
        comp = [
            "https://competitor.example/services/telehealth-weight-loss",
            "https://competitor.example/locations/emergency-plumber-dallas",
            "https://competitor.example/locations/dallas/plumbing",
            "https://competitor.example/locations/75201/plumbing",
            "https://competitor.example/locations/miami/plumbing",
            "https://competitor.example/locations/ca",
            "https://competitor.example/alternatives/callrail",
            "https://competitor.example/alternatives/hubspot",
            "https://competitor.example/medicare-plan-a",
            "https://competitor.example/medicare-plan-n",
            "https://competitor.example/glp-2",
            "https://competitor.example/form-1040",
            "https://competitor.example/locations/tx/75201",
            "https://competitor.example/uses/tirzepatide-online-prescription",
            "https://competitor.example/uses/semaglutide-online-prescription",
        ]
        diff = diff_competitor_sitemaps(own, comp)
        self.assertEqual(diff["covered_count"], 1)
        self.assertEqual(len(diff["covered"]), 1)
        self.assertEqual(diff["covered"][0]["url"], "https://competitor.example/services/telehealth-weight-loss")
        covered_urls = {c["url"] for c in diff["covered"]}
        # None of these distinct siblings, ZIP parents, root-vs-nested, locale leaves, or plan-a should be marked covered
        for not_covered in (
            "https://competitor.example/locations/emergency-plumber-dallas",
            "https://competitor.example/locations/dallas/plumbing",
            "https://competitor.example/locations/75201/plumbing",
            "https://competitor.example/locations/miami/plumbing",
            "https://competitor.example/locations/ca",
            "https://competitor.example/alternatives/callrail",
            "https://competitor.example/alternatives/hubspot",
            "https://competitor.example/medicare-plan-a",
            "https://competitor.example/medicare-plan-n",
            "https://competitor.example/glp-2",
            "https://competitor.example/form-1040",
            "https://competitor.example/locations/tx/75201",
        ):
            self.assertNotIn(not_covered, covered_urls)
        self.assertTrue(any(c["hub"] == "uses" and c["gap_count"] == 2 for c in diff["clusters"]))

        with self.assertRaises(ValueError):
            self.service.sitemap_diff(self.pid, {"competitor_urls": comp})
        with self.assertRaises(ValueError):
            self.service.sitemap_diff(self.pid, {"own_urls": ["javascript:alert(1)"], "competitor_urls": comp})

    def test_cannibalization_audit_respects_unmeasured_merges_duplicates_and_caps_output(self):
        pages = [
            # Duplicate rows with trailing slash variant merge into one page (20 + 15 = 35 clicks)
            {
                "url": "https://mediwells.com/uses/glp-1-telehealth/",
                "title": "GLP-1 Telehealth Pricing & Consultation",
                "h1": "GLP-1 Telehealth Consultation",
                "queries": ["glp-1 telehealth pricing"],
                "impressions": 220,
                "clicks": 20,
                "links_in": 6,
                "word_count": 900,
            },
            {
                "url": "https://mediwells.com/uses/glp-1-telehealth",
                "queries": ["online glp-1 prescription"],
                "impressions": 200,
                "clicks": 15,
            },
            {
                "url": "https://mediwells.com/blog/glp-1-telehealth-pricing",
                "title": "GLP-1 Telehealth Pricing Overview",
                "h1": "GLP-1 Telehealth Pricing",
                "queries": ["glp-1 telehealth pricing"],
                "impressions": 20,
                "clicks": 0,
                "links_in": 0,
                "word_count": 210,
            },
            # Unmeasured clicks + thin content must NEVER trigger consolidate_301
            {
                "url": "https://mediwells.com/uses/task-management-guide",
                "title": "Task Management Guide",
                "h1": "Task Management Guide",
                "queries": ["task management guide"],
                "impressions": 5,
                "clicks": 0,
            },
            {
                "url": "https://mediwells.com/blog/task-management-guide",
                "title": "Task Management Guide",
                "h1": "Task Management Guide",
                "queries": ["task management guide"],
                "word_count": 150,
            },
            {
                "url": "https://mediwells.com/old-promo",
                "title": "Old Promo",
                "h1": "Old Promo",
                "impressions": 0,
                "clicks": 0,
                "links_in": 0,
            },
            {
                "url": "https://mediwells.com/unmeasured-page",
                "title": "Unmeasured Page",
                "h1": "Unmeasured Page",
            },
        ]
        report = audit_cannibalization(pages)
        self.assertEqual(report["page_count"], 6)
        self.assertEqual(report["overlap_count"], 2)
        self.assertFalse(report["truncated"])

        by_query = {tuple(item["shared_queries"]): item for item in report["overlaps"]}
        glp = by_query[("glp-1 telehealth pricing",)]
        self.assertEqual(glp["recommended_action"], "consolidate_301")
        self.assertEqual(glp["primary_candidate"], "https://mediwells.com/uses/glp-1-telehealth")
        self.assertFalse(glp["automatic_mutation"])

        unmeasured_pair = by_query[("task management guide",)]
        self.assertEqual(unmeasured_pair["recommended_action"], "insufficient_data")

        # Only explicitly zero-measured page is a prune candidate; unmeasured page is NOT.
        self.assertEqual(report["prune_candidate_count"], 1)
        self.assertEqual(report["prune_candidates"][0]["url"], "https://mediwells.com/old-promo")

        # Order-independence on equal-strength ties
        tie_a = {"url": "https://mediwells.com/a-page", "queries": ["same query"], "clicks": 10}
        tie_b = {"url": "https://mediwells.com/b-page", "queries": ["same query"], "clicks": 10}
        r1 = audit_cannibalization([tie_a, tie_b])["overlaps"][0]
        r2 = audit_cannibalization([tie_b, tie_a])["overlaps"][0]
        self.assertEqual(r1["primary_candidate"], r2["primary_candidate"])
        self.assertEqual(r1["recommended_action"], "differentiate_intent")

        # Topic-only overlap (no shared query) must NOT recommend consolidate_301 even with clicks vs 0 clicks
        plan_g = {"url": "https://mediwells.com/medicare-plan-g", "title": "Medicare Plan G Coverage", "clicks": 50}
        plan_n = {"url": "https://mediwells.com/medicare-plan-n", "title": "Medicare Plan N Coverage", "clicks": 0}
        topic_only = audit_cannibalization([plan_g, plan_n])
        if topic_only["overlaps"]:
            self.assertNotEqual(topic_only["overlaps"][0]["recommended_action"], "consolidate_301")

        # Output cap on large shared-query clusters
        many = [{"url": f"https://mediwells.com/p-{i}", "queries": ["shared query"]} for i in range(25)]
        capped = audit_cannibalization(many)
        self.assertEqual(capped["total_overlap_count"], 300)
        self.assertEqual(capped["overlap_count"], MAX_RETURNED_OVERLAPS)
        self.assertTrue(capped["truncated"])


class DiscoveryVerticalsAndBofuApiTests(unittest.TestCase):
    def setUp(self):
        self.http = InProcessUiVersionServer(self)
        self.http.start()
        self.addCleanup(self.http.cleanup)
        self.project = self.http.server.store.create_project({
            "name": "CallFinix",
            "brand": "CallFinix",
            "domain": "callfinix.com",
            "scenario": "software",
        })
        self.path = f"/api/projects/{self.project['id']}/discovery"

    def test_vertical_catalog_opportunities_sitemap_diff_and_cannibalization_endpoints(self):
        with patch("providers.fetch_public_document", side_effect=AssertionError("unexpected fetch")):
            pack = self.http.get(self.path + "/catalog?vertical=b2b_saas_devtools&q=g2")
            self.assertEqual(pack.status, 200, pack.body)
            self.assertEqual(pack.json["vertical"], "b2b_saas_devtools")
            self.assertTrue(any(row["domain"] == "g2.com" for row in pack.json["candidates"]))

            bad_pack = self.http.get(self.path + "/catalog?vertical=unknown_pack")
            self.assertEqual(bad_pack.status, 400)

            denied = self.http.post(self.path + "/opportunities", {"keyword": "call tracking"}, csrf=False)
            self.assertEqual(denied.status, 403)

            saved = self.http.post(
                self.path + "/opportunities",
                {
                    "keyword": "callrail alternative for agencies",
                    "funnel_stage": "bofu",
                    "relevance_score": 10,
                    "serp_openness": "open",
                    "leverage_type": "b2b",
                    "conversion_type": "signup",
                },
            )
            self.assertEqual(saved.status, 200, saved.body)
            self.assertEqual(saved.json["route_decision"], "new_page_existing_domain")

            listed = self.http.get(self.path + "/opportunities")
            self.assertEqual(listed.status, 200, listed.body)
            self.assertEqual(len(listed.json["opportunities"]), 1)

            missing_ver = self.http.post(self.path + f"/opportunities/{saved.json['id']}/delete", {})
            self.assertEqual(missing_ver.status, 400, missing_ver.body)

            deleted = self.http.post(self.path + f"/opportunities/{saved.json['id']}/delete", {"expected_version": saved.json["version"]})
            self.assertEqual(deleted.status, 200, deleted.body)
            self.assertEqual(len(self.http.get(self.path + "/opportunities").json["opportunities"]), 0)

            diff = self.http.post(
                self.path + "/sitemap-diff",
                {
                    "own_urls": ["https://callfinix.com/uses/hvac"],
                    "competitor_urls": [
                        "https://comp.example/uses/hvac",
                        "https://comp.example/alternatives/callrail",
                    ],
                },
            )
            self.assertEqual(diff.status, 200, diff.body)
            self.assertEqual(diff.json["gap_count"], 1)

            cann = self.http.post(
                self.path + "/cannibalization",
                {
                    "pages": [
                        {"url": "https://callfinix.com/uses/agencies", "title": "Call Tracking for Agencies", "h1": "Call Tracking for Agencies"},
                        {"url": "https://callfinix.com/blog/call-tracking-agencies", "title": "Call Tracking for Agencies", "h1": "Call Tracking Agencies"},
                    ]
                },
            )
            self.assertEqual(cann.status, 200, cann.body)
            self.assertEqual(cann.json["overlap_count"], 1)


if __name__ == "__main__":
    unittest.main()
