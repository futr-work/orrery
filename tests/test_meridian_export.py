"""Tests for Meridian-ready weekly export and SEO/AEO Difference-in-Differences causal lift."""
from datetime import date, timedelta
import csv
from pathlib import Path
import tempfile
import unittest

from meridian_export import (
    MERIDIAN_EXPORT_SCHEMA_VERSION,
    build_meridian_weekly_export,
    classify_query_brand,
    compute_intervention_lift,
    write_meridian_csv,
)


def _make_weekly_obs(
    domain: str,
    metric: str,
    scope: str,
    week_start: date,
    numerator: int,
    denominator: int | None = None,
) -> dict:
    return {
        "domain": domain,
        "metric": metric,
        "scope": scope,
        "method": "GSC Chart.csv | sc-domain:" + domain + " | Search type=Web | Mon-Sun",
        "start_date": week_start.isoformat(),
        "end_date": (week_start + timedelta(days=6)).isoformat(),
        "numerator": numerator,
        "denominator": denominator,
    }


class MeridianExportTests(unittest.TestCase):
    def test_classify_query_brand(self):
        self.assertIsNone(classify_query_brand("callfinix pricing", []))
        self.assertTrue(classify_query_brand("CallFinix Pricing", ["callfinix"]))
        self.assertFalse(classify_query_brand("best ai phone routing", ["callfinix"]))

    def test_weekly_export_excludes_rates_and_splits_branded_queries(self):
        mon1 = date(2026, 1, 5)
        mon2 = date(2026, 1, 12)
        obs = [
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Property", mon1, 400),
            _make_weekly_obs("callfinix.com", "gsc_impressions", "Property", mon1, 12000),
            _make_weekly_obs("callfinix.com", "gsc_ctr", "Property", mon1, 400, 12000),
            _make_weekly_obs("callfinix.com", "signup_click_rate", "Property", mon1, 18, 400),
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Query: callfinix login", mon1, 120),
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Query: b2b call routing", mon1, 280),
            # Partial non-Mon-Sun row should be ignored
            {
                "domain": "callfinix.com",
                "metric": "gsc_clicks",
                "scope": "Property",
                "start_date": "2026-01-06",
                "end_date": "2026-01-12",
                "numerator": 999,
            },
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Property", mon2, 450),
        ]

        bundle = build_meridian_weekly_export(obs, "callfinix.com", brand_terms=["callfinix"])
        self.assertEqual(bundle["schema_version"], MERIDIAN_EXPORT_SCHEMA_VERSION)
        self.assertEqual(len(bundle["rows"]), 2)

        first = bundle["rows"][0]
        self.assertEqual(first["time"], "2026-01-05")
        self.assertEqual(first["geo"], "US")
        self.assertEqual(first["organic_clicks"], 400)
        self.assertEqual(first["organic_impressions"], 12000)
        self.assertEqual(first["organic_branded_clicks"], 120)
        self.assertEqual(first["organic_non_branded_clicks"], 280)
        self.assertEqual(first["verified_signups"], 18)

        readiness = bundle["readiness"]
        self.assertFalse(readiness["meridian_ready"])
        self.assertEqual(readiness["weeks_collected"], 2)
        self.assertEqual(readiness["excluded_non_summable_observations"], 1)
        self.assertTrue(readiness["brand_split_available"])

        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = write_meridian_csv(bundle, Path(tmpdir) / "out.csv")
            with csv_path.open("r", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["organic_branded_clicks"], "120")
            # Unknown values remain blank, not fabricated "0"
            self.assertEqual(rows[1]["verified_signups"], "")

    def test_geo_model_passes_meridian_readiness_at_104_weeks_5_geos(self):
        start_monday = date(2024, 1, 1)  # Monday
        geos = ["US-CA", "US-NY", "US-TX", "US-FL", "US-IL"]
        obs = []
        for week_idx in range(104):
            wk = start_monday + timedelta(days=7 * week_idx)
            for geo in geos:
                obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", f"Geo: {geo}", wk, 100 + week_idx))

        bundle = build_meridian_weekly_export(obs, "callfinix.com", paid_channel_count=3)
        readiness = bundle["readiness"]
        self.assertEqual(readiness["model_scope"], "geo")
        self.assertEqual(readiness["geos_count"], 5)
        self.assertEqual(readiness["weeks_collected"], 104)
        self.assertEqual(readiness["missing_weeks"], 0)
        self.assertEqual(readiness["total_observations"], 520)
        self.assertTrue(readiness["meridian_ready"])


class CausalLiftTests(unittest.TestCase):
    def test_did_removes_seasonal_drift_and_isolates_true_lift(self):
        pre_w1, pre_w2 = date(2026, 2, 2), date(2026, 2, 9)
        post_w1, post_w2 = date(2026, 2, 16), date(2026, 2, 23)

        # Control grows +20% seasonally (500 -> 600).
        # Treated grows +50% (200 -> 300), so expected counterfactual is 240 and true causal lift is +60 (+25%).
        obs = [
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /pricing", pre_w1, 100),
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /pricing", pre_w2, 100),
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /pricing", post_w1, 150),
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /pricing", post_w2, 150),
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /blog", pre_w1, 250),
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /blog", pre_w2, 250),
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /blog", post_w1, 300),
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /blog", post_w2, 300),
        ]

        result = compute_intervention_lift(
            obs,
            treated_scopes=["Page: /pricing"],
            control_scopes=["Page: /blog"],
            pre_start="2026-02-02",
            pre_end="2026-02-15",
            post_start="2026-02-16",
            post_end="2026-03-01",
        )
        self.assertEqual(result["value_status"], "measured")
        self.assertAlmostEqual(result["expected_treated_post"], 240.0)
        self.assertAlmostEqual(result["causal_lift"], 60.0)
        self.assertAlmostEqual(result["causal_lift_pct"], 0.25)

    def test_did_fails_closed_on_low_baseline(self):
        pre_w = date(2026, 2, 2)
        post_w = date(2026, 2, 16)
        obs = [
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /new", pre_w, 3),
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /new", post_w, 40),
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /blog", pre_w, 200),
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /blog", post_w, 220),
        ]
        result = compute_intervention_lift(
            obs,
            treated_scopes=["Page: /new"],
            control_scopes=["Page: /blog"],
            pre_start="2026-02-02",
            pre_end="2026-02-08",
            post_start="2026-02-16",
            post_end="2026-02-22",
            min_baseline=10,
        )
        self.assertEqual(result["value_status"], "unknown")
        self.assertIsNone(result["causal_lift"])
        self.assertIsNone(result["causal_lift_pct"])


if __name__ == "__main__":
    unittest.main()
