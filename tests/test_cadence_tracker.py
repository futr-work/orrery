import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cadence_tracker


class CadenceTrackerTests(unittest.TestCase):
    def test_portfolio_account_map_covers_full_active_portfolio(self):
        self.assertEqual(len(cadence_tracker.PORTFOLIO_ACCOUNT_MAP), 52)
        self.assertEqual(len(cadence_tracker.DEFAULT_TARGETS), 52)
        self.assertEqual(cadence_tracker.PORTFOLIO_ACCOUNT_MAP["birthverse.com"]["chrome_slot"], "/u/2")
        self.assertEqual(cadence_tracker.PORTFOLIO_ACCOUNT_MAP["quoteotter.com"]["chrome_slot"], "/u/4")
        self.assertEqual(cadence_tracker.PORTFOLIO_ACCOUNT_MAP["caryemergencytreeremoval.com"]["cf_account"], "walter")
        self.assertEqual(cadence_tracker.PORTFOLIO_ACCOUNT_MAP["yellowstake.com"]["cf_account"], "huw")

    def test_deduplicate_gsc_properties_prefers_sc_domain(self):
        entries = [
            {"siteUrl": "https://birthverse.com/"},
            {"siteUrl": "sc-domain:birthverse.com"},
            {"siteUrl": "https://www.usefulspaces.net/"},
        ]
        deduped = cadence_tracker.deduplicate_gsc_properties(entries)
        self.assertEqual(deduped["birthverse.com"], "sc-domain:birthverse.com")
        self.assertEqual(deduped["usefulspaces.net"], "https://www.usefulspaces.net/")

    def test_compute_gsc_windows_accounts_for_lag(self):
        prev_w, curr_w = cadence_tracker.compute_gsc_windows(date(2026, 11, 23))
        self.assertEqual(curr_w, ("2026-11-15", "2026-11-21"))
        self.assertEqual(prev_w, ("2026-11-08", "2026-11-14"))

    def test_schema_migration_and_scorecard_rendering(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "cadence.sqlite"
            conn = cadence_tracker.connect(db_path)
            cadence_tracker.record_snapshot(
                conn,
                "birthverse.com",
                "gsc-weekly",
                {
                    "sitemap_urls": 439,
                    "gsc_found_pages": 328,
                    "gsc_prev_found_pages": 329,
                    "gsc_top10_pages": 322,
                    "gsc_prev_top10_pages": 319,
                    "gsc_top20_pages": 328,
                    "gsc_prev_top20_pages": 326,
                    "gsc_clicks_7d": 833,
                    "gsc_prev_clicks_7d": 719,
                    "gsc_impressions_7d": 65265,
                    "gsc_window_start": "2026-11-15",
                    "gsc_window_end": "2026-11-21",
                },
            )
            conn.close()
            rows = cadence_tracker.load_latest_gsc_rows(db_path)
            self.assertEqual(len(rows), 1)
            report = cadence_tracker.format_weekly_scorecard(rows)
            self.assertIn("Google now finds 328 of 439 pages", report)
            self.assertIn("| birthverse.com | 329 -> 328 of 439 | 322 | 328 | 833 (prev 719) |", report)
            self.assertIn("Visits from Google went from 719 to 833.", report)
            self.assertIn("1/52 active sites connected.", report)

    def test_oauth_token_store_and_multi_account_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            tok_path = Path(tmp) / "gsc_oauth_tokens.json"
            cadence_tracker.save_oauth_tokens(
                {
                    "walter": {"email": "walterhudson462@gmail.com", "refresh_token": "r1", "client_secret_path": "/tmp/c.json"},
                    "huw": {"email": "huw@quoteotter.com", "refresh_token": "r2", "client_secret_path": "/tmp/c.json"},
                    "mediwells": {"email": "huw@mediwells.com", "refresh_token": "r3", "client_secret_path": "/tmp/c.json"},
                },
                tok_path,
            )
            loaded = cadence_tracker.load_oauth_tokens(tok_path)
            self.assertEqual(sorted(loaded.keys()), ["huw", "mediwells", "walter"])
            self.assertEqual(oct(tok_path.stat().st_mode & 0o777), "0o600")

        merged = cadence_tracker.merge_gsc_sources(
            [
                ("oauth:walter", "tok_w", {"birthverse.com": "https://birthverse.com/", "brazenkitchen.com": "sc-domain:brazenkitchen.com"}),
                ("oauth:huw", "tok_h", {"quoteotter.com": "sc-domain:quoteotter.com"}),
                ("oauth:mediwells", "tok_m", {"mediwells.com": "sc-domain:mediwells.com"}),
                ("sa:seo-bot", "tok_s", {"birthverse.com": "sc-domain:birthverse.com"}),
            ]
        )
        self.assertEqual(len(merged), 4)
        self.assertEqual(merged["birthverse.com"][0], "sc-domain:birthverse.com")
        self.assertEqual(merged["mediwells.com"][2], "oauth:mediwells")
        self.assertEqual(merged["quoteotter.com"][2], "oauth:huw")


if __name__ == "__main__":
    unittest.main()


class GscSegmentTests(unittest.TestCase):
    def test_backflowfittings_directory_segment_is_configured(self):
        self.assertIn(("Texas tester directory", "/testers/"), cadence_tracker.GSC_PATH_SEGMENTS["backflowfittings.com"])
        self.assertIn("backflowfittings.com", cadence_tracker.PORTFOLIO_ACCOUNT_MAP)

    def test_segment_summary_counts_only_matching_paths(self):
        rows = [
            {"keys": ["https://backflowfittings.com/testers/texas/houston/"], "clicks": 3, "impressions": 40, "position": 8.2},
            {"keys": ["https://backflowfittings.com/testers/texas/company/acme/"], "clicks": 0, "impressions": 5, "position": 31},
            {"keys": ["https://backflowfittings.com/guides/thread-identification-basics/"], "clicks": 7, "impressions": 90, "position": 4},
        ]
        seg = cadence_tracker.summarize_gsc_segments(rows, [("dir", "/testers/")])["dir"]
        self.assertEqual(seg, {"found_pages": 2, "top10_pages": 1, "top20_pages": 1, "clicks": 3, "impressions": 45})

    def test_scorecard_lists_tracked_sections(self):
        curr = {"segments": {"Texas tester directory": {"found_pages": 12, "top10_pages": 2, "clicks": 4, "impressions": 300}}}
        prev = {"segments": {"Texas tester directory": {"found_pages": 3, "top10_pages": 0, "clicks": 1, "impressions": 50}}}
        segs = cadence_tracker.build_segment_payload([("Texas tester directory", "/testers/")], curr, prev)
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "cadence.sqlite"
            conn = cadence_tracker.connect(db_path)
            cadence_tracker.record_snapshot(
                conn, "backflowfittings.com", "gsc-weekly",
                {"sitemap_urls": 701, "gsc_found_pages": 20, "gsc_prev_found_pages": 10, "gsc_clicks_7d": 9,
                 "gsc_prev_clicks_7d": 5, "gsc_window_start": "2026-12-08", "gsc_window_end": "2026-12-14",
                 "gsc_segments": segs},
            )
            conn.close()
            report = cadence_tracker.format_weekly_scorecard(cadence_tracker.load_latest_gsc_rows(db_path))
        self.assertIn("Tracked sections:", report)
        self.assertIn("| backflowfittings.com/testers/ (Texas tester directory) | 3 -> 12 | 2 | 300 (prev 50) | 4 (prev 1) |", report)

    def test_scorecard_without_segments_is_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "cadence.sqlite"
            conn = cadence_tracker.connect(db_path)
            cadence_tracker.record_snapshot(conn, "birthverse.com", "gsc-weekly", {"gsc_found_pages": 1})
            conn.close()
            report = cadence_tracker.format_weekly_scorecard(cadence_tracker.load_latest_gsc_rows(db_path))
        self.assertNotIn("Tracked sections:", report)
