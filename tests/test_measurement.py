from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from measurement import MeasurementService
from orrery import MissionStore


class PortfolioMeasurementTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.service = MeasurementService(MissionStore(Path(directory.name)))
        self.receipt = dict(domain="callfinix.com", metric="gsc_clicks", scope="property",
                            method="gsc:web:US:all", start_date="2026-11-10",
                            end_date="2026-11-16", numerator=0,
                            evidence="sha256:" + "e" * 64, run_id="gsc-1")

    def property(self, domain="callfinix.com"):
        return next(p for p in self.service.overview()["properties"] if p["domain"] == domain)

    def test_retries_converge_across_concurrent_connections(self):
        with ThreadPoolExecutor(4) as executor:
            results = list(executor.map(self.service.record, [self.receipt] * 8))
        self.assertEqual(sum(r["inserted"] for r in results), 1)
        self.assertEqual(sum(r["duplicates"] for r in results), 7)
        series, = self.property()["series"]
        self.assertEqual(series["value"], 0)
        self.assertIsNone(series["delta"])

    def test_conflicting_replay_rolls_back_entire_batch(self):
        self.service.record(self.receipt)
        with self.assertRaisesRegex(ValueError, "conflicting replay"):
            self.service.record_many([{**self.receipt, "metric": "gsc_impressions"},
                                      {**self.receipt, "numerator": 1}])
        self.assertEqual(len(self.property()["series"]), 1)
        self.assertIn("gsc_impressions", self.property()["missing_metrics"])

    def test_gsc_requires_matching_scope_method_duration_and_adjacent_window(self):
        prior = {**self.receipt, "start_date": "2026-11-03", "end_date": "2026-11-09"}
        self.service.record_many([prior, self.receipt, {**prior, "scope": "page:/vs/"},
                                  {**prior, "method": "gsc:news:US:all"},
                                  {**prior, "end_date": "2026-11-02", "start_date": "2026-10-27"}])
        current = next(s for s in self.property()["series"] if s["scope"] == "property" and s["method"] == prior["method"])
        self.assertEqual(current["delta"], 0)
        self.assertEqual(current["previous_window"]["end_date"], prior["end_date"])
        self.assertEqual(len(current["history"]), 3)
        self.service.record({**self.receipt, "start_date": "2026-11-24", "end_date": "2026-11-30"})
        current = next(s for s in self.property()["series"] if s["scope"] == "property" and s["method"] == prior["method"])
        self.assertIsNone(current["previous"])
        self.assertIn("gsc_clicks", self.property("mediwells.com")["missing_metrics"])

    def test_aeo_question_retest_nonadjacent_and_new_model_has_no_baseline(self):
        base = {**self.receipt, "metric": "aeo_citation", "scope": "Which platform?",
                "method": "model-1, google-us-10", "end_date": "2026-11-10", "denominator": 1}
        new = {**base, "start_date": "2026-11-25", "end_date": "2026-11-25", "numerator": 1}
        self.service.record_many([new, base, {**new, "method": "model-2, google-us-10"},
                                  {**new, "scope": "Which platform for calls?"}])
        series = self.property()["series"]
        matched, = [s for s in series if s["previous"] is not None]
        self.assertEqual(matched["previous"], 0)
        self.assertEqual(matched["delta"], 1)
        self.assertEqual(matched["previous_denominator"], 1)
        self.assertEqual(matched["previous_evidence"], base["evidence"])

    def test_no_eligible_views_means_unknown_conversion_rate(self):
        self.service.record({**self.receipt, "metric": "signup_click_rate", "denominator": 0})
        series, = self.property()["series"]
        self.assertIsNone(series["value"])
        self.assertEqual((series["numerator"], series["denominator"]), (0, 0))
        self.assertEqual(series["unit"], "fraction")

    def test_weighted_position_and_validation(self):
        self.service.record({**self.receipt, "metric": "gsc_position", "numerator": 22.5, "denominator": 5})
        self.assertEqual(self.property()["series"][0]["value"], 4.5)
        for changes in [{"numerator": True}, {"numerator": float("nan")}, {"numerator": float("inf")},
                        {"numerator": -1}, {"domain": "https://bad.com/"}, {"evidence": ""},
                        {"metric": "gsc_ctr", "numerator": 3, "denominator": 2},
                        {"metric": "aeo_mention"}, {"start_date": "2026-11-20"},
                        {"metric": "gsc_indexed", "numerator": 1, "denominator": 2}]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.service.record({**self.receipt, **changes})
