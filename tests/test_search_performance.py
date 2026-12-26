import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from measurement_pod import MeasurementPodClient, MeasurementPodConfig, MeasurementUnavailableError, build_explicit_resource_map, missed_clicks

PERIOD = {"windowStart": "2026-11-26", "windowEnd": "2026-12-23", "previousStart": "2026-10-29", "previousEnd": "2026-11-25", "days": 28}
FULL = {"current": 28, "previous": 28}


def totals(clicks, impressions, position):
    return {"clicks": clicks, "impressions": impressions, "ctr": 0.99, "position": position}


class SearchPerformanceTests(unittest.TestCase):
    def setUp(self):
        self.client = MeasurementPodClient(MeasurementPodConfig(
            base_url="https://pod.example",
            bearer_token="stub-token",
            resource_map=build_explicit_resource_map({"a.example", "b.example"}, tenant_id="orrery"),
        ))
        self.calls = []
        self.responses = {}
        self.enterContext(patch.object(self.client, "verify_version"))
        self.enterContext(patch.object(self.client, "_request_json", side_effect=self.respond))
        self.rid = {d: self.client.config.resolve_resource(d).resource_id for d in ("a.example", "b.example")}

    def respond(self, method, path, *, query=None, **_):
        self.assertEqual(method, "GET")
        view = path.rsplit("/", 1)[1]
        self.calls.append((view, query))
        return self.responses.get(view, (404, None))

    def summary(self, sites, period=PERIOD):
        self.responses["summary"] = (200, {"tenantId": "orrery", "period": period, "sites": sites})

    def test_every_declared_property_is_listed_and_unknown_is_never_zero(self):
        self.summary([
            {"resourceId": self.rid["b.example"], "collectedDays": FULL, "current": totals(10, 200, 4.0), "previous": totals(5, 100, 8.0)},
            {"resourceId": self.rid["a.example"], "collectedDays": {"current": 0, "previous": 0}, "current": None, "previous": None},
            {"resourceId": "site:other.example", "collectedDays": FULL, "current": totals(1, 2, 3.0), "previous": None},
        ])
        result = self.client.read_search_summary({"new.example"})
        self.assertEqual([s["domain"] for s in result["sites"]], ["b.example", "a.example", "new.example"])
        self.assertEqual(result["sites"][0]["current"]["ctr"], 0.05)
        self.assertIsNone(result["sites"][1]["current"])
        self.assertFalse(result["sites"][2]["mapped"])
        self.assertEqual(result["unmapped"], ["site:other.example"])

    def test_malformed_totals_stay_unknown_and_wrong_tenant_or_old_pod_is_unavailable(self):
        for bad in (totals(-1, 5, 2), totals(True, 5, 2), totals(1, 5, None), totals(1, float("inf"), 2), "x"):
            self.summary([{"resourceId": self.rid["a.example"], "collectedDays": FULL, "current": bad, "previous": None}])
            site = next(s for s in self.client.read_search_summary(set())["sites"] if s["domain"] == "a.example")
            self.assertIsNone(site["current"], bad)
        self.responses["summary"] = (200, {"tenantId": "someone-else", "period": PERIOD, "sites": []})
        with self.assertRaises(MeasurementUnavailableError):
            self.client.read_search_summary(set())
        self.responses.clear()
        with self.assertRaisesRegex(MeasurementUnavailableError, "does not provide search summaries"):
            self.client.read_search_summary(set())

    def test_site_rows_are_ranked_by_missed_clicks_for_the_same_period(self):
        rid = self.rid["a.example"]
        self.summary([{"resourceId": rid, "collectedDays": FULL, "current": totals(10, 2000, 5), "previous": None,
                       "daily": [{"date": "2026-12-23", "clicks": 3, "impressions": 9}, {"date": "bad"}]}])
        self.responses["breakdown"] = (200, {"tenantId": "orrery", "rows": [
            {"query": "deep", "topPage": None, "current": totals(0, 900, 40), "previous": None},
            {"query": "small gap", "topPage": "https://a.example/s", "current": totals(5, 100, 3), "previous": None},
            {"query": "big gap", "topPage": "https://a.example/b", "current": totals(5, 1000, 3), "previous": totals(1, 10, 3)},
        ]})
        result = self.client.read_search_site("a.example", "query")
        self.assertEqual([(r["label"], r["missed_clicks"]) for r in result["rows"]], [("big gap", 105), ("small gap", 6), ("deep", None)])
        self.assertEqual(result["rows"][0]["related"], "https://a.example/b")
        self.assertEqual(result["daily"], [{"date": "2026-12-23", "clicks": 3, "impressions": 9}])
        view, query = self.calls[-1]
        self.assertEqual((view, query["windowEnd"], query["days"], query["by"]), ("breakdown", "2026-12-23", 28, "query"))

    def test_nothing_collected_and_invalid_requests(self):
        self.summary([], period=None)
        self.assertEqual(self.client.read_search_site("a.example", "page")["rows"], [])
        self.assertIsNone(self.client.read_search_summary(set())["period"])
        with self.assertRaises(ValueError):
            self.client.read_search_site("a.example", "country")

    def test_estimate_never_goes_negative_or_beyond_the_curve(self):
        self.assertEqual(missed_clicks({"clicks": 90, "impressions": 100, "position": 1.4}), 0)
        self.assertEqual(missed_clicks({"clicks": 0, "impressions": 100, "position": 10.4}), 2)
        self.assertIsNone(missed_clicks({"clicks": 0, "impressions": 100, "position": 10.5}))
        self.assertIsNone(missed_clicks({"clicks": 0, "impressions": 0, "position": None}))

    def test_local_authority_explains_why_the_view_is_empty(self):
        from measurement import MeasurementService
        from orrery import MissionStore
        with TemporaryDirectory() as tmp, patch.dict("os.environ", {"ORRERY_MEASUREMENT_AUTHORITY": "local"}):
            service = MeasurementService(MissionStore(Path(tmp)))
            self.assertFalse(service.search_summary()["available"])
            self.assertFalse(service.search_site("a.example", "page")["available"])


if __name__ == "__main__":
    unittest.main()
