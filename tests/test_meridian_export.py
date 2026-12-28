"""Tests for Meridian-ready weekly export and SEO/AEO Difference-in-Differences intervention lift."""
import csv
from datetime import date, timedelta
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

from measurement import MeasurementService
from meridian_export import (
    MERIDIAN_EXPORT_SCHEMA_VERSION,
    build_meridian_weekly_export,
    classify_query_brand,
    compute_intervention_lift,
    write_meridian_csv,
)
from orrery import MissionStore


def _make_weekly_obs(
    domain: str,
    metric: str,
    scope: str,
    week_start: date,
    numerator: int,
    denominator: int | None = None,
    method: str | None = None,
) -> dict:
    return {
        "domain": domain,
        "metric": metric,
        "scope": scope,
        "method": method or ("GSC Chart.csv | sc-domain:" + domain + " | Search type=Web | Mon-Sun"),
        "start_date": week_start.isoformat(),
        "end_date": (week_start + timedelta(days=6)).isoformat(),
        "numerator": numerator,
        "denominator": denominator,
    }


class MeridianExportTests(unittest.TestCase):
    def test_classify_query_brand_uses_token_boundaries(self):
        self.assertIsNone(classify_query_brand("callfinix pricing", []))
        self.assertTrue(classify_query_brand("CallFinix Pricing", ["callfinix"]))
        self.assertTrue(classify_query_brand("call finix demo", ["call finix"]))
        self.assertFalse(classify_query_brand("best ai phone routing", ["callfinix"]))
        # Substring inside another word must NOT match
        self.assertFalse(classify_query_brand("hiring engineers", ["ring"]))
        self.assertFalse(classify_query_brand("spring boot tutorial", ["ring"]))
        self.assertTrue(classify_query_brand("ring doorbell setup", ["ring"]))

    def test_weekly_export_excludes_rates_splits_queries_and_reports_coverage(self):
        mon1 = date(2026, 1, 5)
        mon2 = date(2026, 1, 12)
        obs = [
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Property", mon1, 400),
            _make_weekly_obs("callfinix.com", "gsc_impressions", "Property", mon1, 12000),
            _make_weekly_obs("callfinix.com", "gsc_ctr", "Property", mon1, 400, 12000),
            _make_weekly_obs("callfinix.com", "signup_click_rate", "Property", mon1, 18, 400),
            _make_weekly_obs(
                "callfinix.com",
                "gsc_clicks",
                "Query: callfinix login",
                mon1,
                120,
                method="GSC Queries.csv | sc-domain:callfinix.com | Search type=Web | Mon-Sun",
            ),
            _make_weekly_obs(
                "callfinix.com",
                "gsc_clicks",
                "Query: b2b call routing",
                mon1,
                200,
                method="GSC Queries.csv | sc-domain:callfinix.com | Search type=Web | Mon-Sun",
            ),
            # Partial non-Mon-Sun row should be ignored
            {
                "domain": "callfinix.com",
                "metric": "gsc_clicks",
                "scope": "Property",
                "start_date": "2026-01-06",
                "end_date": "2026-01-12",
                "numerator": 999,
            },
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Property", mon2, 400),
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
        self.assertEqual(first["organic_non_branded_clicks"], 200)
        self.assertEqual(first["verified_signups"], 18)

        readiness = bundle["readiness"]
        self.assertEqual(readiness["meridian_ready"], not readiness["blockers"])
        self.assertFalse(readiness["meridian_ready"])
        self.assertEqual(readiness["weeks_collected"], 2)
        self.assertEqual(readiness["excluded_non_summable_observations"], 1)
        self.assertTrue(readiness["brand_split_available"])
        self.assertEqual(readiness["brand_split_weeks"], 1)
        self.assertAlmostEqual(readiness["brand_split_week_coverage"], 0.5)
        self.assertAlmostEqual(readiness["brand_split_click_share"], 0.4)

        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = write_meridian_csv(bundle, Path(tmpdir) / "out.csv")
            with csv_path.open("r", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["organic_branded_clicks"], "120")
            # Unknown values remain blank, not fabricated "0"
            self.assertEqual(rows[1]["verified_signups"], "")

    def test_geo_model_passes_readiness_only_with_complete_required_columns_and_flags_population(self):
        start_monday = date(2024, 1, 1)  # Monday
        geos = ["US-CA", "US-NY", "US-TX", "US-FL", "US-IL"]
        obs = []
        for week_idx in range(104):
            wk = start_monday + timedelta(days=7 * week_idx)
            for geo in geos:
                obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", f"Geo: {geo}", wk, 100 + week_idx))
                obs.append(_make_weekly_obs("callfinix.com", "gsc_impressions", f"Geo: {geo}", wk, 2000 + week_idx))
                obs.append(
                    _make_weekly_obs(
                        "callfinix.com",
                        "signup_click_rate",
                        f"Geo: {geo}",
                        wk,
                        5,
                        100 + week_idx,
                        method="ga4:signup_clicks",
                    )
                )

        bundle = build_meridian_weekly_export(obs, "callfinix.com", paid_channel_count=3)
        readiness = bundle["readiness"]
        self.assertEqual(readiness["model_scope"], "geo")
        self.assertEqual(readiness["geos_count"], 5)
        self.assertEqual(readiness["weeks_collected"], 104)
        self.assertEqual(readiness["missing_weeks"], 0)
        self.assertEqual(readiness["total_observations"], 520)
        self.assertEqual(readiness["blockers"], [])
        self.assertTrue(readiness["meridian_ready"])
        self.assertTrue(readiness["organic_inputs_ready"])
        self.assertTrue(readiness["population_required"])
        self.assertTrue(any("population" in w.lower() for w in readiness["warnings"]))

    def test_one_and_four_geos_at_156_weeks_are_not_meridian_ready(self):
        start_monday = date(2023, 1, 2)  # Monday
        for geos, expect_pop_required in ((["US-CA"], False), (["US-CA", "US-NY", "US-TX", "US-FL"], True)):
            with self.subTest(geos_count=len(geos)):
                obs = []
                for week_idx in range(156):
                    wk = start_monday + timedelta(days=7 * week_idx)
                    for geo in geos:
                        obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", f"Geo: {geo}", wk, 100))
                        obs.append(_make_weekly_obs("callfinix.com", "gsc_impressions", f"Geo: {geo}", wk, 2000))
                        obs.append(
                            _make_weekly_obs(
                                "callfinix.com",
                                "signup_click_rate",
                                f"Geo: {geo}",
                                wk,
                                5,
                                100,
                                method="ga4:signup_clicks",
                            )
                        )
                bundle = build_meridian_weekly_export(obs, "callfinix.com")
                readiness = bundle["readiness"]
                self.assertFalse(readiness["meridian_ready"])
                self.assertEqual(readiness["granularity"], "geo")
                self.assertEqual(readiness["geos_count"], len(geos))
                self.assertEqual(readiness["population_required"], expect_pop_required)
                self.assertTrue(any("geo" in b.lower() for b in readiness["blockers"]))
                if expect_pop_required:
                    self.assertTrue(any("population" in w.lower() for w in readiness["warnings"]))

    def test_complete_156_week_property_export_is_meridian_ready(self):
        start_monday = date(2023, 1, 2)  # Monday
        obs = []
        for week_idx in range(156):
            wk = start_monday + timedelta(days=7 * week_idx)
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Property", wk, 400 + week_idx))
            obs.append(_make_weekly_obs("callfinix.com", "gsc_impressions", "Property", wk, 10000 + week_idx * 10))
            obs.append(
                _make_weekly_obs(
                    "callfinix.com",
                    "signup_click_rate",
                    "Property",
                    wk,
                    15,
                    400 + week_idx,
                    method="ga4:signup_clicks",
                )
            )
        bundle = build_meridian_weekly_export(obs, "callfinix.com")
        readiness = bundle["readiness"]
        self.assertTrue(readiness["meridian_ready"])
        self.assertTrue(readiness["organic_inputs_ready"])
        self.assertEqual(readiness["model_scope"], "national")
        self.assertEqual(readiness["granularity"], "property")
        self.assertFalse(readiness["population_required"])
        self.assertEqual(readiness["weeks_collected"], 156)
        self.assertEqual(readiness["blockers"], [])

    def test_missing_kpi_blocks_readiness(self):
        start_monday = date(2024, 1, 1)
        geos = ["US-CA", "US-NY", "US-TX", "US-FL", "US-IL"]
        obs = []
        for week_idx in range(104):
            wk = start_monday + timedelta(days=7 * week_idx)
            for geo in geos:
                obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", f"Geo: {geo}", wk, 100))
                obs.append(_make_weekly_obs("callfinix.com", "gsc_impressions", f"Geo: {geo}", wk, 2000))

        bundle = build_meridian_weekly_export(obs, "callfinix.com")
        readiness = bundle["readiness"]
        self.assertFalse(readiness["meridian_ready"])
        self.assertEqual(readiness["missing_required_cells"]["verified_signups"], 520)
        self.assertTrue(any("verified_signups" in b for b in readiness["blockers"]))

    def test_gap_in_single_geo_blocks_readiness(self):
        start_monday = date(2024, 1, 1)
        geos = ["US-CA", "US-NY", "US-TX", "US-FL", "US-IL"]
        obs = []
        for week_idx in range(104):
            wk = start_monday + timedelta(days=7 * week_idx)
            for geo in geos:
                if geo == "US-IL" and week_idx in (10, 11, 12):
                    continue
                obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", f"Geo: {geo}", wk, 100))
                obs.append(_make_weekly_obs("callfinix.com", "gsc_impressions", f"Geo: {geo}", wk, 2000))
                obs.append(
                    _make_weekly_obs(
                        "callfinix.com", "signup_click_rate", f"Geo: {geo}", wk, 4, 100, method="ga4:signup_clicks"
                    )
                )

        bundle = build_meridian_weekly_export(obs, "callfinix.com")
        readiness = bundle["readiness"]
        self.assertFalse(readiness["meridian_ready"])
        self.assertEqual(readiness["missing_weeks"], 3)
        self.assertEqual(readiness["missing_weeks_by_geo"], {"US-IL": 3})
        self.assertTrue(any("US-IL:3" in b for b in readiness["blockers"]))

    def test_mixed_property_geo_and_query_never_mixes_granularities_and_canonicalizes_geos(self):
        mon1 = date(2026, 1, 5)
        obs = [
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Property", mon1, 1000),
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Geo: us-ca", mon1, 400),
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Geo: US-NY", mon1, 300),
            _make_weekly_obs(
                "callfinix.com",
                "gsc_clicks",
                "Query: callfinix",
                mon1,
                250,
                method="GSC Queries.csv | sc-domain:callfinix.com | Search type=Web | Mon-Sun",
            ),
        ]
        bundle = build_meridian_weekly_export(obs, "callfinix.com", brand_terms=["callfinix"])
        self.assertEqual(bundle["readiness"]["granularity"], "geo")
        self.assertEqual(bundle["readiness"]["geos"], ["US-CA", "US-NY"])
        self.assertEqual(len(bundle["rows"]), 2)
        for row in bundle["rows"]:
            self.assertIsNone(row["organic_branded_clicks"])
            self.assertIsNone(row["organic_non_branded_clicks"])
        self.assertFalse(bundle["readiness"]["brand_split_available"])

    def test_duplicate_methods_and_negative_paid_channels_raise(self):
        mon1 = date(2026, 1, 5)
        obs = [
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Property", mon1, 400, method="gsc:web"),
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Property", mon1, 50, method="gsc:image"),
        ]
        with self.assertRaisesRegex(ValueError, "Duplicate observation"):
            build_meridian_weekly_export(obs, "callfinix.com")

        # Explicit method filter resolves cleanly
        bundle = build_meridian_weekly_export(obs, "callfinix.com", method="gsc:web")
        self.assertEqual(bundle["rows"][0]["organic_clicks"], 400)

        with self.assertRaisesRegex(ValueError, "non-negative"):
            build_meridian_weekly_export(obs[:1], "callfinix.com", paid_channel_count=-1)

    def test_cli_end_to_end_against_real_sqlite_store(self):
        script_path = Path(__file__).resolve().parents[1] / "scripts" / "export_meridian_weekly.py"
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = Path(tmpdir) / "data"
            csv_path = Path(tmpdir) / "out.csv"
            manifest_path = Path(tmpdir) / "manifest.json"
            service = MeasurementService(MissionStore(data_dir))
            service.record_many([
                {
                    "domain": "callfinix.com",
                    "metric": "gsc_clicks",
                    "scope": "Property",
                    "method": "GSC Chart.csv | sc-domain:callfinix.com | Search type=Web | Mon-Sun",
                    "start_date": "2026-01-05",
                    "end_date": "2026-01-11",
                    "numerator": 420,
                    "evidence": "sha256:" + "a" * 64,
                    "run_id": "run-1",
                },
                {
                    "domain": "callfinix.com",
                    "metric": "gsc_impressions",
                    "scope": "Property",
                    "method": "GSC Chart.csv | sc-domain:callfinix.com | Search type=Web | Mon-Sun",
                    "start_date": "2026-01-05",
                    "end_date": "2026-01-11",
                    "numerator": 9500,
                    "evidence": "sha256:" + "b" * 64,
                    "run_id": "run-1",
                },
                {
                    "domain": "callfinix.com",
                    "metric": "signup_click_rate",
                    "scope": "Property",
                    "method": "ga4:signup_clicks",
                    "start_date": "2026-01-05",
                    "end_date": "2026-01-11",
                    "numerator": 14,
                    "denominator": 420,
                    "evidence": "sha256:" + "c" * 64,
                    "run_id": "run-1",
                },
            ])

            proc = subprocess.run(
                [
                    sys.executable,
                    str(script_path),
                    "--domain",
                    "callfinix.com",
                    "--data-dir",
                    str(data_dir),
                    "--csv",
                    str(csv_path),
                    "--manifest",
                    str(manifest_path),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertTrue(csv_path.is_file())
            with csv_path.open("r", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["organic_clicks"], "420")
            self.assertEqual(rows[0]["verified_signups"], "14")

            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["schema_version"], MERIDIAN_EXPORT_SCHEMA_VERSION)
            self.assertEqual(manifest["domain"], "callfinix.com")
            self.assertIn("meridian_ready", manifest["readiness"])

            # Non-matching domain exits nonzero
            empty_proc = subprocess.run(
                [
                    sys.executable,
                    str(script_path),
                    "--domain",
                    "unknown-site.com",
                    "--data-dir",
                    str(data_dir),
                    "--csv",
                    str(Path(tmpdir) / "empty.csv"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(empty_proc.returncode, 0)

            # Negative --paid-channels exits nonzero
            neg_proc = subprocess.run(
                [
                    sys.executable,
                    str(script_path),
                    "--domain",
                    "callfinix.com",
                    "--data-dir",
                    str(data_dir),
                    "--csv",
                    str(Path(tmpdir) / "neg.csv"),
                    "--paid-channels",
                    "-2",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(neg_proc.returncode, 0)


class InterventionLiftTests(unittest.TestCase):
    def _build_4x4_fixture(self, domain="callfinix.com", treated_post_weekly=300):
        pre_weeks = [date(2026, 1, 5) + timedelta(days=7 * i) for i in range(4)]
        post_weeks = [date(2026, 2, 2) + timedelta(days=7 * i) for i in range(4)]
        obs = []
        # Treated: 200/wk pre (800 total) -> 300/wk post (1200 total, +50%)
        # Controls (/blog, /docs): 250/wk each pre (2000 total) -> 300/wk each post (2400 total, +20%)
        # Expected treated post = 800 * 1.2 = 960 -> estimated lift = +240 (+25%)
        for wk in pre_weeks:
            obs.append(_make_weekly_obs(domain, "gsc_clicks", "Page: /pricing", wk, 200))
            obs.append(_make_weekly_obs(domain, "gsc_clicks", "Page: /blog", wk, 250))
            obs.append(_make_weekly_obs(domain, "gsc_clicks", "Page: /docs", wk, 250))
        for wk in post_weeks:
            obs.append(_make_weekly_obs(domain, "gsc_clicks", "Page: /pricing", wk, treated_post_weekly))
            obs.append(_make_weekly_obs(domain, "gsc_clicks", "Page: /blog", wk, 300))
            obs.append(_make_weekly_obs(domain, "gsc_clicks", "Page: /docs", wk, 300))
        return obs

    def test_did_removes_seasonal_drift_and_filters_domain(self):
        obs = self._build_4x4_fixture("callfinix.com")
        # Add another domain with the exact same page paths and wildly different traffic
        obs.extend(self._build_4x4_fixture("other-site.com", treated_post_weekly=5000))

        result = compute_intervention_lift(
            obs,
            "callfinix.com",
            treated_scopes=["Page: /pricing"],
            control_scopes=["Page: /blog", "Page: /docs"],
            pre_start="2026-01-05",
            pre_end="2026-02-01",
            post_start="2026-02-02",
            post_end="2026-03-01",
        )
        self.assertEqual(result["value_status"], "measured")
        self.assertEqual(result["domain"], "callfinix.com")
        self.assertNotIn("additive_did", result)
        self.assertAlmostEqual(result["expected_treated_post"], 960.0)
        self.assertAlmostEqual(result["estimated_lift"], 240.0)
        self.assertAlmostEqual(result["estimated_lift_pct"], 0.25)
        self.assertEqual(result["pre_trend"]["status"], "parallel")
        self.assertGreater(result["estimated_lift_pct_ci_95"][0], 0.0)

    def test_missing_treated_post_and_one_sided_gaps_return_unknown(self):
        obs = self._build_4x4_fixture("callfinix.com")
        # Drop all treated post rows
        no_treated_post = [
            o for o in obs if not (o["scope"] == "Page: /pricing" and o["start_date"] >= "2026-02-02")
        ]
        result = compute_intervention_lift(
            no_treated_post,
            "callfinix.com",
            treated_scopes=["Page: /pricing"],
            control_scopes=["Page: /blog", "Page: /docs"],
            pre_start="2026-01-05",
            pre_end="2026-02-01",
            post_start="2026-02-02",
            post_end="2026-03-01",
        )
        self.assertEqual(result["value_status"], "unknown")
        self.assertIsNone(result["estimated_lift"])
        self.assertEqual(len(result["missing_cells"]), 4)
        self.assertTrue(all(m["cell"] == "treated_post" for m in result["missing_cells"]))

        # Drop just 1 week from one control scope
        one_sided_gap = [
            o for o in obs if not (o["scope"] == "Page: /docs" and o["start_date"] == "2026-02-16")
        ]
        gap_result = compute_intervention_lift(
            one_sided_gap,
            "callfinix.com",
            treated_scopes=["Page: /pricing"],
            control_scopes=["Page: /blog", "Page: /docs"],
            pre_start="2026-01-05",
            pre_end="2026-02-01",
            post_start="2026-02-02",
            post_end="2026-03-01",
        )
        self.assertEqual(gap_result["value_status"], "unknown")
        self.assertEqual(
            gap_result["missing_cells"],
            [{"cell": "control_post", "scope": "Page: /docs", "week_start": "2026-02-16"}],
        )

    def test_near_zero_control_post_fails_closed(self):
        pre_weeks = [date(2026, 1, 5), date(2026, 1, 12)]
        post_weeks = [date(2026, 1, 19), date(2026, 1, 26)]
        obs = []
        for wk in pre_weeks:
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /pricing", wk, 100))
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /blog", wk, 200))
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /docs", wk, 200))
        for wk in post_weeks:
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /pricing", wk, 100))
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /blog", wk, 1))
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /docs", wk, 1))

        result = compute_intervention_lift(
            obs,
            "callfinix.com",
            treated_scopes=["Page: /pricing"],
            control_scopes=["Page: /blog", "Page: /docs"],
            pre_start="2026-01-05",
            pre_end="2026-01-18",
            post_start="2026-01-19",
            post_end="2026-02-01",
        )
        self.assertEqual(result["value_status"], "unknown")
        self.assertIsNone(result["estimated_lift"])
        self.assertIn("control_post=4", result["reason"])

    def test_validation_rejects_property_control_string_scopes_unaligned_windows_and_duplicate_methods(self):
        obs = self._build_4x4_fixture("callfinix.com")
        kwargs = dict(
            treated_scopes=["Page: /pricing"],
            control_scopes=["Page: /blog", "Page: /docs"],
            pre_start="2026-01-05",
            pre_end="2026-02-01",
            post_start="2026-02-02",
            post_end="2026-03-01",
        )

        with self.assertRaisesRegex(ValueError, "Property scope cannot be used as a control"):
            compute_intervention_lift(obs, "callfinix.com", **{**kwargs, "control_scopes": ["Property"]})

        with self.assertRaisesRegex(ValueError, "bare string"):
            compute_intervention_lift(obs, "callfinix.com", **{**kwargs, "treated_scopes": "Page: /pricing"})

        with self.assertRaisesRegex(ValueError, "Monday-Sunday"):
            compute_intervention_lift(obs, "callfinix.com", **{**kwargs, "pre_start": "2026-01-06"})

        dup_obs = obs + [
            _make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /pricing", date(2026, 1, 5), 20, method="gsc:image")
        ]
        with self.assertRaisesRegex(ValueError, "Duplicate observation"):
            compute_intervention_lift(dup_obs, "callfinix.com", **kwargs)

    def test_inconclusive_on_divergent_pre_trend_or_too_few_controls(self):
        pre_weeks = [date(2026, 1, 5) + timedelta(days=7 * i) for i in range(4)]
        post_weeks = [date(2026, 2, 2) + timedelta(days=7 * i) for i in range(4)]
        obs = []
        # Treated is already surging rapidly during pre-period (100, 100 -> 250, 250) while control stays flat (300)
        for idx, wk in enumerate(pre_weeks):
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /pricing", wk, 100 if idx < 2 else 250))
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /blog", wk, 300))
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /docs", wk, 300))
        for wk in post_weeks:
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /pricing", wk, 320))
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /blog", wk, 300))
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /docs", wk, 300))

        result = compute_intervention_lift(
            obs,
            "callfinix.com",
            treated_scopes=["Page: /pricing"],
            control_scopes=["Page: /blog", "Page: /docs"],
            pre_start="2026-01-05",
            pre_end="2026-02-01",
            post_start="2026-02-02",
            post_end="2026-03-01",
        )
        self.assertEqual(result["value_status"], "inconclusive")
        self.assertEqual(result["pre_trend"]["status"], "divergent")

        # Single control scope with clean parallel data -> inconclusive due to min_control_scopes=2
        clean_obs = self._build_4x4_fixture("callfinix.com")
        few_ctrl = compute_intervention_lift(
            clean_obs,
            "callfinix.com",
            treated_scopes=["Page: /pricing"],
            control_scopes=["Page: /blog"],
            pre_start="2026-01-05",
            pre_end="2026-02-01",
            post_start="2026-02-02",
            post_end="2026-03-01",
        )
        self.assertEqual(few_ctrl["value_status"], "inconclusive")
        self.assertIn("control scopes", few_ctrl["reason"])

    def test_zero_to_nonzero_pre_period_surge_returns_inconclusive(self):
        # 26 pre weeks: 0/wk in first 13 weeks, then 60/wk in second 13 weeks; 26 post weeks at 120/wk.
        # Controls are flat and high-volume so the naive CI excludes zero, but pre-trend is insufficient_baseline.
        start_monday = date(2025, 1, 6)  # Monday
        pre_weeks = [start_monday + timedelta(days=7 * i) for i in range(26)]
        post_weeks = [start_monday + timedelta(days=7 * (26 + i)) for i in range(26)]
        obs = []
        for idx, wk in enumerate(pre_weeks):
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /pricing", wk, 0 if idx < 13 else 60))
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /blog", wk, 500))
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /docs", wk, 500))
        for wk in post_weeks:
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /pricing", wk, 120))
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /blog", wk, 500))
            obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /docs", wk, 500))

        result = compute_intervention_lift(
            obs,
            "callfinix.com",
            treated_scopes=["Page: /pricing"],
            control_scopes=["Page: /blog", "Page: /docs"],
            pre_start=pre_weeks[0].isoformat(),
            pre_end=(pre_weeks[-1] + timedelta(days=6)).isoformat(),
            post_start=post_weeks[0].isoformat(),
            post_end=(post_weeks[-1] + timedelta(days=6)).isoformat(),
        )
        self.assertEqual(result["value_status"], "inconclusive")
        self.assertEqual(result["pre_trend"]["status"], "insufficient_baseline")
        self.assertIn("insufficient_baseline", result["reason"])

    def test_no_effect_simulation_controls_false_positive_rate(self):
        rng = random.Random(20261228)
        pre_weeks = [date(2026, 1, 5) + timedelta(days=7 * i) for i in range(4)]
        post_weeks = [date(2026, 2, 2) + timedelta(days=7 * i) for i in range(4)]
        trials = 200
        false_positives = 0

        for _ in range(trials):
            obs = []
            for wk in pre_weeks + post_weeks:
                # Shared weekly seasonality + overdispersed log-normal page noise (no true intervention effect)
                season = rng.lognormvariate(0.0, 0.15)
                t_clicks = max(1, int(round(200 * season * rng.lognormvariate(0.0, 0.12))))
                c1_clicks = max(1, int(round(250 * season * rng.lognormvariate(0.0, 0.12))))
                c2_clicks = max(1, int(round(250 * season * rng.lognormvariate(0.0, 0.12))))
                obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /pricing", wk, t_clicks))
                obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /blog", wk, c1_clicks))
                obs.append(_make_weekly_obs("callfinix.com", "gsc_clicks", "Page: /docs", wk, c2_clicks))

            res = compute_intervention_lift(
                obs,
                "callfinix.com",
                treated_scopes=["Page: /pricing"],
                control_scopes=["Page: /blog", "Page: /docs"],
                pre_start="2026-01-05",
                pre_end="2026-02-01",
                post_start="2026-02-02",
                post_end="2026-03-01",
            )
            if res["value_status"] == "measured":
                false_positives += 1

        # Under a nominal 5% two-sided test with 200 trials, false-positive rate should stay <= 10%
        self.assertLessEqual(false_positives / trials, 0.10, msg=f"false_positives={false_positives}/{trials}")


if __name__ == "__main__":
    unittest.main()
