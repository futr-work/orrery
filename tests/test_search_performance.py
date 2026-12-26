import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from measurement_pod import ORRERY_DEFINITION_VERSION, MeasurementPodClient, MeasurementPodConfig, MeasurementUnavailableError, build_explicit_resource_map, missed_clicks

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
        self.responses["summary"] = (200, {"tenantId": "orrery", "resourceId": self.rid["a.example"], "period": period, "sites": sites})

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
        self.assertEqual(result["sites"][2]["collected_days"], {"current": None, "previous": None})
        self.assertFalse(result["sites"][2]["mapped"])
        self.assertEqual(result["unmapped"], ["site:other.example"])

    def test_malformed_totals_stay_unknown_and_wrong_tenant_or_old_pod_is_unavailable(self):
        for bad in (totals(-1, 5, 2), totals(True, 5, 2), totals(1, 5, None), totals(1, float("inf"), 2), totals(0.9, 5, 2), totals(3, 0, None), "x"):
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
        self.summary([{"resourceId": rid, "collectedDays": FULL, "current": totals(10, 2000, 5), "previous": totals(9, 1000, 5),
                       "daily": [{"date": "2026-12-23", "clicks": 3, "impressions": 9}, {"date": "bad"}]}])
        self.responses["breakdown"] = (200, {"tenantId": "orrery", "resourceId": self.rid["a.example"], "period": PERIOD, "truncatedDays": {"current": 0, "previous": 0}, "pages": {"withheldRows": 0, "rows": []}, "queries": {"withheldRows": 2, "rows": [
            {"query": "deep", "topPage": None, "current": totals(0, 900, 40), "previous": None},
            {"query": "small gap", "topPage": "https://a.example/s", "current": totals(5, 100, 3), "previous": None},
            {"query": "big gap", "topPage": "https://a.example/b", "current": totals(5, 1000, 3), "previous": totals(1, 10, 3)},
        ]}})
        result = self.client.read_search_site("a.example")
        self.assertEqual([(r["label"], r["missed_clicks"]) for r in result["queries"]["rows"]], [("big gap", 105), ("small gap", 6), ("deep", None)])
        self.assertEqual(result["queries"]["rows"][0]["related"], "https://a.example/b")
        self.assertEqual(result["daily"], [{"date": "2026-12-23", "clicks": 3, "impressions": 9}])
        self.assertEqual(result["queries"]["rows"][0]["previous"]["clicks"], 1)
        self.assertEqual(result["queries"]["withheld_rows"], 2)
        view, query = self.calls[-1]
        self.assertEqual((view, query["windowEnd"], query["days"]), ("breakdown", "2026-12-23", 28))

    def test_comparisons_need_complete_periods_and_uncapped_rows(self):
        rid = self.rid["a.example"]
        site = {"resourceId": rid, "collectedDays": {"current": 28, "previous": 27}, "current": totals(9, 90, 5), "previous": totals(8, 80, 5)}
        rows = [{"page": "https://a.example/", "current": totals(5, 50, 3), "previous": totals(4, 40, 3)}]
        self.summary([site])
        self.assertIsNone(next(s for s in self.client.read_search_summary(set())["sites"] if s["domain"] == "a.example")["previous"])
        body = {"tenantId": "orrery", "resourceId": self.rid["a.example"], "period": PERIOD, "truncatedDays": {"current": 0, "previous": 0}, "pages": {"rows": rows}, "queries": {"rows": []}}
        self.responses["breakdown"] = (200, body)
        self.assertIsNone(self.client.read_search_site("a.example")["pages"]["rows"][0]["previous"])
        self.client._search_sites.clear()
        self.summary([{**site, "collectedDays": FULL}])
        self.assertEqual(self.client.read_search_site("a.example")["pages"]["rows"][0]["previous"]["clicks"], 4)
        self.client._search_sites.clear()
        self.responses["breakdown"] = (200, {**body, "truncatedDays": {"current": 1, "previous": 0}})
        self.assertIsNone(self.client.read_search_site("a.example")["pages"]["rows"][0]["previous"])

    def test_details_use_the_displayed_period(self):
        self.summary([])
        self.responses["breakdown"] = (200, {"tenantId": "orrery", "resourceId": self.rid["a.example"], "period": {**PERIOD, "windowEnd": "2026-12-24"}, "pages": {"rows": []}, "queries": {"rows": []}})
        with self.assertRaisesRegex(MeasurementUnavailableError, "different property or period"):
            self.client.read_search_site("a.example", "2026-12-23")
        self.assertEqual(self.calls[0][1]["windowEnd"], "2026-12-23")
        # Both replies agreeing on the wrong dates is still wrong.
        with self.assertRaisesRegex(MeasurementUnavailableError, "different period"):
            self.client.read_search_site("a.example", "2026-12-22")
        with self.assertRaises(ValueError):
            self.client.read_search_site("a.example", "yesterday")

    def test_a_costly_site_is_read_once_until_it_expires_and_failures_are_not_kept(self):
        rid = self.rid["a.example"]
        self.summary([{"resourceId": rid, "collectedDays": FULL, "current": totals(1, 9, 5), "previous": None}])
        with self.assertRaises(MeasurementUnavailableError):
            self.client.read_search_site("a.example", "2026-12-23")
        self.responses["breakdown"] = (200, {"tenantId": "orrery", "resourceId": rid, "period": PERIOD, "pages": {"rows": []}, "queries": {"rows": []}})
        self.calls.clear()
        with patch("measurement_pod.time.monotonic", side_effect=[100, 200, 2001, 2002]):
            for _ in range(3):
                self.client.read_search_site("a.example", "2026-12-23")
        self.assertEqual([view for view, _ in self.calls], ["summary", "breakdown"] * 2)

    def test_nothing_collected_and_invalid_requests(self):
        self.summary([], period=None)
        self.assertEqual(self.client.read_search_site("a.example")["pages"]["rows"], [])
        self.assertIsNone(self.client.read_search_summary(set())["period"])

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
            self.assertFalse(service.search_site("a.example")["available"])

    def test_older_panels_leave_collector_rows_to_the_search_summary(self):
        coverage = [
            {"resourceId": self.rid["a.example"], "source": "gsc_api"},
            {"resourceId": self.rid["a.example"], "source": "orrery_gsc", "windowStart": "2026-11-02", "windowEnd": "2026-11-08"},
            {"resourceId": self.rid["a.example"], "source": "orrery_gsc", "windowStart": "2026-09-30", "windowEnd": "2026-10-14"},
            {"resourceId": self.rid["b.example"], "source": "gsc_api"},
            {"resourceId": self.rid["b.example"], "source": "bing_webmaster"},
        ]
        empty = {"comparable": True, "incompatibilityReason": None, "points": []}
        with patch.object(self.client, "query_coverage", return_value=coverage), \
                patch.object(self.client, "query_events_resources", return_value=set(self.rid.values())), \
                patch.object(self.client, "query_series", return_value=empty) as series:
            _, _, domains = self.client.read_observations(set())
        self.assertEqual({call.args[0] for call in series.call_args_list}, {"a.example"})
        self.assertEqual({call.kwargs["definition_version"] for call in series.call_args_list}, {ORRERY_DEFINITION_VERSION})
        windows = {call.args[1]: (call.kwargs["window_start"], call.kwargs["window_end"]) for call in series.call_args_list}
        self.assertEqual(windows["gsc_clicks"], ("2026-09-30", "2026-11-08"))
        self.assertEqual(windows["aeo_mention"], (None, None))
        self.assertEqual(domains, {"a.example", "b.example"})


class SearchRouteTests(unittest.TestCase):
    def test_pod_without_search_summaries_returns_unavailable(self):
        from tests.test_measurement_pod import InProcessOrreryServer, _FakeMeasurementPodState, _start_fake_pod
        with TemporaryDirectory() as tmp:
            self.data_dir = Path(tmp)
            pod, url = _start_fake_pod(_FakeMeasurementPodState())
            self.addCleanup(pod.server_close)
            self.addCleanup(pod.shutdown)
            env = {
                "ORRERY_MEASUREMENT_AUTHORITY": "pod", "ORRERY_MEASUREMENT_POD_URL": url,
                "ORRERY_MEASUREMENT_POD_TOKEN": "scoped-orrery-token", "ORRERY_MEASUREMENT_ALLOW_LOOPBACK_HTTP": "1",
                "ORRERY_MEASUREMENT_RESOURCE_MAP": '{"callfinix.com": {"tenantId": "orrery", "resourceId": "site:callfinix.com"}}',
            }
            with patch.dict("os.environ", env):
                http = InProcessOrreryServer(self)
                http.start()
                try:
                    for path in ("/api/measurement/search", "/api/measurement/search/site?domain=callfinix.com"):
                        response = http.get(path)
                        self.assertEqual(response.status, 503, response.body)
                        self.assertIn(b"does not provide search summaries", response.body)
                    self.assertEqual(http.get("/api/measurement/search/site?domain=/etc").status, 400)
                finally:
                    http.stop()
                    http.cleanup()


if __name__ == "__main__":
    unittest.main()
