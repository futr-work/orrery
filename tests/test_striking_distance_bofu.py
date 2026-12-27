import hashlib
import tempfile
import unittest
from pathlib import Path

import growth
import measurement_pod
import orrery
import recommendations
import sitescan


def _page(raw: str, url: str) -> dict:
    page = sitescan.page_from_document({"html": raw, "status_code": 200}, url, 0, {"example.com"}, {443})
    page["id"] = "page_" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:8]
    return page


class StrikingDistanceAndHubTests(unittest.TestCase):
    def test_stem_pairs_compound_slugs_and_multipart_tlds(self):
        pairs = [
            ("service", "services"), ("price", "pricing"), ("route", "routing"),
            ("business", "businesses"), ("listing", "listings"), ("building", "buildings"),
            ("ship", "shipping"), ("plan", "planning"), ("speed", "speeds"),
            ("cookie", "cookies"), ("ad", "ads"), ("call", "calling"),
        ]
        for left, right in pairs:
            self.assertEqual(measurement_pod._stem_token(left), measurement_pod._stem_token(right), (left, right))
        self.assertEqual(measurement_pod._registrable_label("example.com.au"), "example")
        self.assertEqual(measurement_pod._registrable_label("www.example.co.uk"), "example")
        # Compound structural slug keeps tokens; pure structural segment is dropped
        self.assertIn(measurement_pod._stem_token("product"), measurement_pod._url_path_tokens("/product-page-templates/"))
        self.assertEqual(measurement_pod._url_path_tokens("/product/12345/"), set())

    def test_classify_striking_distance_partitions_and_avoids_false_mismatches(self):
        rows = [
            {"label": "hvac service", "related": "https://example.com/services/", "current": {"clicks": 12, "impressions": 400, "position": 8.2}, "missed_clicks": 25},
            {"label": "apartment listing", "related": "https://example.com/listings/", "current": {"clicks": 10, "impressions": 350, "position": 8.5}, "missed_clicks": 20},
            {"label": "product page", "related": "https://example.com/product-page-templates/", "current": {"clicks": 8, "impressions": 300, "position": 9.0}, "missed_clicks": 15},
            {"label": "google ad", "related": "https://example.com/ads/", "current": {"clicks": 7, "impressions": 250, "position": 9.2}, "missed_clicks": 14},
            # Pos 9 + divergent URL -> stays in expand_existing (6-13) with advisory possible_topic_mismatch=True
            {"label": "ringba open source alternative", "related": "https://example.com.au/pricing/", "current": {"clicks": 4, "impressions": 300, "position": 9.5}, "missed_clicks": 18},
            # Branded query on .co.uk -> NOT a mismatch
            {"label": "example reviews", "related": "https://docs.example.co.uk/about/", "current": {"clicks": 6, "impressions": 200, "position": 9.0}, "missed_clicks": 12},
            # Pure structural/numeric slug -> NOT a mismatch
            {"label": "ai hr software", "related": "https://example.com/product/12345/", "current": {"clicks": 3, "impressions": 150, "position": 10.0}, "missed_clicks": 9},
            # Pos 13.5 -> beyond position 13 -> split_dedicated_page
            {"label": "inbound call routing software", "related": "https://example.com/call-routing/", "current": {"clicks": 2, "impressions": 500, "position": 13.5}, "missed_clicks": 10},
            # Outside 6-25 or 0 impressions -> excluded
            {"label": "top rank query", "related": "https://example.com/", "current": {"clicks": 50, "impressions": 500, "position": 2.0}, "missed_clicks": 5},
            {"label": "too deep query", "related": "https://example.com/blog/", "current": {"clicks": 0, "impressions": 200, "position": 35.0}, "missed_clicks": None},
            {"label": "zero impressions", "related": "https://example.com/blog/", "current": {"clicks": 0, "impressions": 0, "position": 10.0}, "missed_clicks": None},
        ]
        result = measurement_pod.classify_striking_distance(rows)
        self.assertEqual(result["counts"], {"expand_existing": 7, "split_dedicated_page": 1, "possible_topic_mismatches": 1})
        expand_by_q = {item["query"]: item for item in result["expand_existing"]}
        self.assertTrue(expand_by_q["ringba open source alternative"]["possible_topic_mismatch"])
        self.assertFalse(expand_by_q["apartment listing"]["possible_topic_mismatch"])
        self.assertFalse(expand_by_q["product page"]["possible_topic_mismatch"])
        self.assertFalse(expand_by_q["google ad"]["possible_topic_mismatch"])
        self.assertIn("beyond position 13", result["split_dedicated_page"][0]["reason"])

    def test_group_pages_by_hub_separates_hosts_and_skips_missing_positions(self):
        pages = [
            {"label": "https://example.com/compare/a/", "current": {"clicks": 10, "impressions": 100, "position": 6.0}, "missed_clicks": 15},
            {"label": "https://example.com/compare/b/", "current": {"clicks": 30, "impressions": 300, "position": 10.0}, "missed_clicks": 25},
            {"label": "https://blog.example.com/compare/c/", "current": {"clicks": 5, "impressions": 50, "position": None}, "missed_clicks": None},
        ]
        groups = measurement_pod.group_pages_by_hub(pages)
        by_key = {(g["host"], g["hub"]): g for g in groups}
        self.assertEqual(by_key[("example.com", "/compare/")]["pages_count"], 2)
        self.assertEqual(by_key[("example.com", "/compare/")]["position"], 9.0)
        self.assertIsNone(by_key[("blog.example.com", "/compare/")]["position"])
        self.assertEqual(by_key[("blog.example.com", "/compare/")]["ctr"], 0.1)


class BofuDraftAndChangeLogTests(unittest.TestCase):
    def test_bofu_landing_preserves_acronyms_enforces_60_char_title_and_escapes_changelog_markdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = orrery.MissionStore(Path(tmp))
            svc = growth.GrowthService(store)
            project = store.create_project({"name": "Callfinix", "brand": "Callfinix", "domain": "callfinix.com", "scenario": "software"})
            page = _page("<main><h1>HIPAA Call Tracking</h1><p>Track inbound calls and publisher payouts per campaign.</p></main>", "https://callfinix.com/uses/pay-per-call/")
            scan, _ = store.create_site_scan({"url": "https://callfinix.com/", "project_id": project["id"]})
            store.update_site_scan(scan["id"], {"status": "completed", "pages": [page]})

            cycle = svc.create_draft(project["id"], {
                "client_request_id": "req-bofu-1",
                "page_url": "https://callfinix.com/uses/pay-per-call/",
                "mode": "manual",
                "template": "bofu_landing",
                "target_keyword": "HIPAA Call Tracking Software",
                "benefit": "Reconcile Every Dollar Of Margin Per Call Automatically",
            })
            self.assertEqual(cycle["template"], "bofu_landing")
            draft_text = cycle["versions"][-1]["text"]
            # Preserves HIPAA acronym and drops long benefit to stay <= 60 chars
            self.assertIn("HIPAA Call Tracking Software | Callfinix", draft_text)
            self.assertNotIn("Hipaa", draft_text)
            self.assertEqual(cycle["status"], "draft_requires_human_review")

            with self.assertRaises(ValueError):
                svc.create_draft(project["id"], {
                    "client_request_id": "req-bofu-nvidia",
                    "page_url": "https://callfinix.com/uses/pay-per-call/",
                    "mode": "nvidia",
                    "template": "bofu_landing",
                })

            log = svc.change_log(project["id"])
            self.assertEqual(log["count"], 1)
            self.assertEqual(log["entries"][0]["date_type"], "updated")
            md = svc.export_change_log_markdown(project["id"])
            self.assertIn("| Date | Date Type |", md)
            # Hostile markdown escaping check
            escaped = growth.GrowthService._md_cell("bad | [link](javascript:x) ![img](https://t) <script>\nnewline")
            self.assertNotIn("\n", escaped)
            self.assertIn("\\|", escaped)
            self.assertIn("\\[link\\]", escaped)
            self.assertIn("\\<script\\>", escaped)


class AnchorTextAuditTests(unittest.TestCase):
    def test_anchor_text_actions_flag_contextual_repetition_but_suppress_sitewide_nav(self):
        target = _page("<main><h1>Pay Per Call Tracking</h1><p>Track calls and margins accurately across buyers and publishers.</p></main>", "https://example.com/pay-per-call/")
        nav_target = _page("<main><h1>Pricing</h1><p>Transparent monthly plans for teams.</p></main>", "https://example.com/pricing/")
        pages = [
            _page('<main><h1>Home</h1><a href="/pricing/">Pricing</a>' + "".join(f'<a href="/p{i}/">P{i}</a>' for i in range(1, 11)) + "</main>", "https://example.com/"),
            target,
            nav_target,
        ]
        # 10 subpages: all 10 link to /pricing/ (sitewide nav -> suppressed),
        # while 5/10 (50% < 70%) link to /pay-per-call/ with identical contextual anchor -> flagged!
        for idx in range(1, 11):
            contextual = '<a href="/pay-per-call/">pay per call</a>' if idx <= 5 else ""
            generic = '<a href="/p3/">read more</a>' if idx <= 2 else ""
            pages.append(_page(f'<main><h1>Page {idx}</h1><a href="/pricing/">Pricing</a>{contextual}{generic}<p>Detailed content about inbound routing and payouts for campaign {idx}.</p></main>', f"https://example.com/p{idx}/"))
        graph = sitescan.build_link_graph(pages, "https://example.com/", {"complete": True}, set())
        report = recommendations.build_scan_recommendations(
            {"id": "anchor_scan", "url": "https://example.com/", "pages": pages, "link_graph": graph},
            {"domain": "www.example.com", "brand": "Example"},
        )
        anchor_actions = [a for a in report["actions"] if a.get("kind") == "anchor_text"]
        titles = {a["title"] for a in anchor_actions}
        self.assertIn("Replace generic internal link anchor text with descriptive topic terms", titles)
        self.assertIn("Diversify over-repeated contextual internal anchor text", titles)
        rep = next(a for a in anchor_actions if "Diversify" in a["title"])
        self.assertIn("https://example.com/pay-per-call/", rep["affected_urls"])
        self.assertNotIn("https://example.com/pricing/", rep["affected_urls"])

        # Negative: incomplete graph must not emit anchor_text actions
        incomplete = sitescan.build_link_graph(pages, "https://example.com/", {"complete": False}, set())
        inc_report = recommendations.build_scan_recommendations(
            {"id": "anchor_inc", "url": "https://example.com/", "pages": pages, "link_graph": incomplete},
            {"domain": "www.example.com", "brand": "Example"},
        )
        self.assertFalse(any(a.get("kind") == "anchor_text" for a in inc_report["actions"]))


if __name__ == "__main__":
    unittest.main()
