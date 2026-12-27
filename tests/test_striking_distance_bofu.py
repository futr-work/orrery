import json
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
    page["id"] = f"page_{abs(hash(url)) % 10000}"
    return page


class StrikingDistanceAndHubTests(unittest.TestCase):
    def test_classify_striking_distance_partitions_expand_split_and_accidental(self):
        rows = [
            # Pos 8 + aligned URL -> expand_existing
            {"label": "pay per call tracking", "related": "https://example.com/pay-per-call-tracking/", "current": {"clicks": 12, "impressions": 400, "position": 8.2}, "missed_clicks": 25},
            # Pos 9 + divergent URL -> accidental_ranking -> split_dedicated_page
            {"label": "ringba open source alternative", "related": "https://example.com/pricing/", "current": {"clicks": 4, "impressions": 300, "position": 9.5}, "missed_clicks": 18},
            # Pos 18 -> split_dedicated_page
            {"label": "inbound call routing software", "related": "https://example.com/call-routing/", "current": {"clicks": 2, "impressions": 500, "position": 18.0}, "missed_clicks": 10},
            # Outside 6-25 or 0 impressions -> excluded
            {"label": "top rank query", "related": "https://example.com/", "current": {"clicks": 50, "impressions": 500, "position": 2.0}, "missed_clicks": 5},
            {"label": "too deep query", "related": "https://example.com/blog/", "current": {"clicks": 0, "impressions": 200, "position": 35.0}, "missed_clicks": None},
            {"label": "zero impressions", "related": "https://example.com/blog/", "current": {"clicks": 0, "impressions": 0, "position": 10.0}, "missed_clicks": None},
        ]
        result = measurement_pod.classify_striking_distance(rows)
        self.assertEqual(result["counts"], {"expand_existing": 1, "split_dedicated_page": 2, "accidental_rankings": 1})
        self.assertEqual(result["expand_existing"][0]["query"], "pay per call tracking")
        split_queries = {item["query"]: item for item in result["split_dedicated_page"]}
        self.assertTrue(split_queries["ringba open source alternative"]["accidental_ranking"])
        self.assertFalse(split_queries["inbound call routing software"]["accidental_ranking"])

    def test_group_pages_by_hub_computes_weighted_metrics(self):
        pages = [
            {"label": "https://example.com/", "current": {"clicks": 20, "impressions": 200, "position": 3.0}, "missed_clicks": 10},
            {"label": "https://example.com/compare/a/", "current": {"clicks": 10, "impressions": 100, "position": 6.0}, "missed_clicks": 15},
            {"label": "https://example.com/compare/b/", "current": {"clicks": 30, "impressions": 300, "position": 10.0}, "missed_clicks": 25},
            {"label": "https://example.com/uses/empty/", "current": {"clicks": 0, "impressions": 0, "position": 0.0}, "missed_clicks": None},
        ]
        groups = measurement_pod.group_pages_by_hub(pages)
        by_hub = {g["hub"]: g for g in groups}
        self.assertEqual(by_hub["/compare/"]["pages_count"], 2)
        self.assertEqual(by_hub["/compare/"]["clicks"], 40)
        self.assertEqual(by_hub["/compare/"]["impressions"], 400)
        self.assertEqual(by_hub["/compare/"]["ctr"], 0.1)
        self.assertEqual(by_hub["/compare/"]["position"], 9.0)
        self.assertEqual(by_hub["/compare/"]["missed_clicks"], 40)
        self.assertIsNone(by_hub["/uses/"]["ctr"])
        self.assertIsNone(by_hub["/uses/"]["position"])
        self.assertEqual(groups[0]["hub"], "/compare/")


class BofuDraftAndChangeLogTests(unittest.TestCase):
    def test_bofu_landing_template_and_change_log_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = orrery.MissionStore(Path(tmp))
            svc = growth.GrowthService(store)
            project = store.create_project({"name": "Callfinix", "brand": "Callfinix", "domain": "callfinix.com", "scenario": "software"})
            page = _page("<main><h1>Call Tracking</h1><p>Track inbound calls and publisher payouts per campaign.</p></main>", "https://callfinix.com/uses/pay-per-call/")
            scan, _ = store.create_site_scan({"url": "https://callfinix.com/", "project_id": project["id"]})
            store.update_site_scan(scan["id"], {"status": "completed", "pages": [page]})
            cycle = svc.create_draft(project["id"], {
                "client_request_id": "req-bofu-1",
                "page_url": "https://callfinix.com/uses/pay-per-call/",
                "mode": "manual",
                "template": "bofu_landing",
                "target_keyword": "pay per call tracking software",
                "benefit": "Reconcile Margin Per Call",
            })
            self.assertEqual(cycle["template"], "bofu_landing")
            draft_text = cycle["versions"][-1]["text"]
            self.assertIn("Pay Per Call Tracking Software | Reconcile Margin Per Call | Callfinix", draft_text)
            self.assertIn("BOFU Landing Page Revision Packet", draft_text)
            self.assertEqual(cycle["status"], "draft_requires_human_review")

            with self.assertRaises(ValueError):
                svc.create_draft(project["id"], {
                    "client_request_id": "req-bofu-bad",
                    "page_url": "https://callfinix.com/uses/pay-per-call/",
                    "template": "invalid_template",
                })

            log = svc.change_log(project["id"])
            self.assertEqual(log["count"], 1)
            self.assertEqual(log["entries"][0]["template"], "bofu_landing")
            self.assertEqual(log["entries"][0]["target_keyword"], "pay per call tracking software")
            md = svc.export_change_log_markdown(project["id"])
            self.assertIn("# SEO Change Log", md)
            self.assertIn("bofu_landing", md)


class AnchorTextAuditTests(unittest.TestCase):
    def test_anchor_text_actions_flag_generic_and_over_repeated_anchors_only_on_complete_graph(self):
        target = _page("<main><h1>Pay Per Call Tracking</h1><p>Track calls and margins accurately across buyers and publishers.</p></main>", "https://example.com/pay-per-call/")
        pages = [
            _page('<main><h1>Home</h1><a href="/p1/">P1</a><a href="/p2/">P2</a><a href="/p3/">P3</a><a href="/p4/">P4</a><a href="/p5/">P5</a><a href="/pay-per-call/">pay per call</a></main>', "https://example.com/"),
            target,
        ]
        for idx in range(1, 6):
            extra = '<a href="/p3/">read more</a>' if idx <= 2 else ""
            pages.append(_page(f'<main><h1>Page {idx}</h1><a href="/pay-per-call/">pay per call</a>{extra}<p>Detailed content about inbound routing and payouts for campaign {idx}.</p></main>', f"https://example.com/p{idx}/"))
        graph = sitescan.build_link_graph(pages, "https://example.com/", {"complete": True}, set())
        report = recommendations.build_scan_recommendations(
            {"id": "anchor_scan", "url": "https://example.com/", "pages": pages, "link_graph": graph},
            {"domain": "example.com", "brand": "Example"},
        )
        anchor_actions = [a for a in report["actions"] if a.get("kind") == "anchor_text"]
        titles = {a["title"] for a in anchor_actions}
        self.assertIn("Replace generic internal link anchor text with descriptive topic terms", titles)
        self.assertIn("Diversify over-repeated internal anchor text", titles)

        # Negative: incomplete graph must not emit anchor_text actions
        incomplete = sitescan.build_link_graph(pages, "https://example.com/", {"complete": False}, set())
        inc_report = recommendations.build_scan_recommendations(
            {"id": "anchor_inc", "url": "https://example.com/", "pages": pages, "link_graph": incomplete},
            {"domain": "example.com", "brand": "Example"},
        )
        self.assertFalse(any(a.get("kind") == "anchor_text" for a in inc_report["actions"]))


if __name__ == "__main__":
    unittest.main()
