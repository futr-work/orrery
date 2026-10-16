import tempfile
import unittest
from unittest import mock

import growth
import orrery


URL = "https://learning.example/target/"
OTHER = "https://learning.example/other/"


def metric_import(kind, phase, exposure=100, outcome=10):
    metrics = ({"impressions": exposure, "clicks": outcome, "ctr": outcome / exposure if exposure else 0, "position": 8}
               if kind == "gsc" else {"sessions": exposure, "conversions": outcome, "conversion_rate": outcome / exposure if exposure else None})
    return {"id": f"{kind}-{phase}", "source_kind": kind,
            "start_date": "2026-09-01" if phase == "before" else "2026-09-09",
            "end_date": "2026-09-07" if phase == "before" else "2026-09-15",
            "conversion_goal": "lead" if kind == "posthog" else None,
            "traffic_segment": "organic_search" if kind == "posthog" else None,
            "metrics": [{"url": URL, **metrics}]}


class GrowthLearningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = orrery.MissionStore(orrery.Path(self.tmp.name))
        self.project = self.store.create_project({"name": "Learning", "brand": "Learning", "domain": "learning.example", "scenario": "local"})
        self.service = growth.GrowthService(self.store)

    def evaluate(self, before, after):
        return self.service._evaluate_windows(URL, before, after, {"published_date": "2026-09-08"})

    def test_unrelated_exposure_never_unlocks_zero_target_for_either_source(self):
        for kind in ("gsc", "posthog"):
            with self.subTest(source=kind):
                before, after = metric_import(kind, "before", 0, 0), metric_import(kind, "after", 0, 0)
                for item in (before, after):
                    item["metrics"].append({"url": OTHER, "impressions": 500, "sessions": 500})
                result = self.evaluate([before], [after])
                self.assertEqual(result["status"], "needs_more_data")
                self.assertNotEqual(result.get("recommendation"), "Keep")
                self.assertIn("target", result["reason"])

    def test_each_source_and_both_windows_require_target_exposure(self):
        for zero_kind in ("gsc", "posthog"):
            for phase in ("before", "after"):
                with self.subTest(source=zero_kind, phase=phase):
                    before = [metric_import(k, "before") for k in ("gsc", "posthog")]
                    after = [metric_import(k, "after", outcome=12) for k in ("gsc", "posthog")]
                    target = before if phase == "before" else after
                    target[("gsc", "posthog").index(zero_kind)] = metric_import(zero_kind, phase, 0, 0)
                    self.assertEqual(self.evaluate(before, after)["status"], "needs_more_data")

    def test_missing_and_undefined_target_metrics_remain_inconclusive(self):
        for missing in ("row", "conversion_rate"):
            before, after = metric_import("posthog", "before"), metric_import("posthog", "after")
            if missing == "row":
                after["metrics"][0]["url"] = OTHER
            else:
                before["metrics"][0][missing] = None
            self.assertEqual(self.evaluate([before], [after])["status"], "needs_more_data")

    def test_no_change_and_exposure_only_gain_are_not_keep(self):
        for kind in ("gsc", "posthog"):
            before, after = metric_import(kind, "before"), metric_import(kind, "after")
            result = self.evaluate([before], [after])
            self.assertEqual(result["status"], "observed")
            self.assertEqual(result["recommendation"], "No measurable change")
            after["metrics"][0]["impressions" if kind == "gsc" else "sessions"] = 120
            after["metrics"][0]["ctr" if kind == "gsc" else "conversion_rate"] = 10 / 120
            self.assertNotEqual(self.evaluate([before], [after])["recommendation"], "Keep")

    def test_positive_gain_is_observational_and_negative_gain_needs_attention(self):
        for kind in ("gsc", "posthog"):
            before = metric_import(kind, "before")
            positive = self.evaluate([before], [metric_import(kind, "after", outcome=12)])
            self.assertEqual(positive["recommendation"], "Keep")
            self.assertEqual(positive["causality"], "not_claimed")
            self.assertIn("uncertainty", positive)
            negative = self.evaluate([before], [metric_import(kind, "after", outcome=8)])
            self.assertEqual(negative["recommendation"], "Investigate")

    def test_goal_segment_length_overlap_and_release_guards_are_preserved(self):
        for field, value, message in (("conversion_goal", "sale", "goal"), ("traffic_segment", "all_traffic", "segment"),
                                      ("end_date", "2026-09-14", "equal length"), ("start_date", "2026-09-08", "equal length")):
            before, after = metric_import("posthog", "before"), metric_import("posthog", "after")
            after[field] = value
            self.assertIn(message, self.evaluate([before], [after])["reason"])
        for start, end, message in (("2026-09-07", "2026-09-13", "overlap"), ("2026-09-08", "2026-09-14", "publication")):
            after = metric_import("posthog", "after")
            after.update(start_date=start, end_date=end)
            self.assertIn(message, self.evaluate([metric_import("posthog", "before")], [after])["reason"])

    def seed_pages(self):
        scan, _ = self.store.create_site_scan({"url": "https://learning.example/", "client_request_id": "scan"})
        pages = [{"url": url, "status_code": 200, "title": "Page", "canonical": url, "h1": ["Page"],
                  "content_evidence": {"paragraphs": [{"text": "Review the available options and make an informed choice."}]}}
                 for url in (URL, OTHER)]
        self.store.update_site_scan(scan["id"], {"status": "completed", "pages": pages})

    def save_cycle(self, **extra):
        cycle = {"id": "learning-cycle", "project_id": self.project["id"], "client_request_id": "cycle", "target_url": URL,
                 "status": "draft_requires_human_review", "created_at": "2026-10-01T00:00:00Z", "updated_at": "2026-10-01T00:00:00Z",
                 "source_import_ids": [], "frozen_baseline_imports": [], **extra}
        self.service._insert_cycle_placeholder(cycle)
        return self.service._save_cycle(cycle)

    def test_active_work_is_retained_but_demoted_with_actionable_context(self):
        self.seed_pages()
        self.save_cycle()
        overview = self.service.overview(self.project["id"])
        self.assertEqual(overview["opportunities"][0]["page_url"], OTHER)
        target = next(o for o in overview["opportunities"] if o["page_url"] == URL)
        context = target["outcome_context"]
        self.assertEqual(context["active_cycles"][0]["id"], "learning-cycle")
        self.assertIn("existing", context["next_action"].lower())
        self.assertEqual(context["latest_evaluation"], None)
        self.assertEqual(overview["cycles"][0]["measurement_readiness"]["status"], "missing_baseline")

    def test_adverse_result_is_visible_and_ranks_before_unlimited_exposure(self):
        self.seed_pages()
        evaluation = {"status": "observed", "recommendation": "Investigate", "causality": "not_claimed", "deltas": []}
        self.save_cycle(status="evaluated", evaluation=evaluation, publication={"published_date": "2026-09-08", "url": URL})
        huge_import = metric_import("gsc", "before", 10**12, 10**10)
        huge_import["metrics"][0]["url"] = OTHER
        opportunities = self.service._opportunities(self.project, [huge_import])
        self.assertEqual(opportunities[0]["page_url"], URL)
        context = opportunities[0]["outcome_context"]
        self.assertTrue(context["needs_attention"])
        self.assertEqual(context["latest_evaluation"]["recommendation"], "Investigate")
        self.assertEqual(context["latest_evaluation"]["cycle_id"], "learning-cycle")
        self.assertEqual(context["latest_publication"]["url"], URL)

    def test_readiness_uses_existing_records_without_fixed_wait_delay(self):
        base = metric_import("gsc", "before")
        cycle = self.save_cycle(frozen_baseline_imports=[base])
        self.assertEqual(self.service.get_cycle(self.project["id"], cycle["id"])["measurement_readiness"]["status"], "awaiting_release")
        cycle.update(publication={"published_date": "2026-09-08"}, status="publication_reported")
        self.service._save_cycle(cycle)
        self.assertEqual(self.service.get_cycle(self.project["id"], cycle["id"])["measurement_readiness"]["status"], "awaiting_followup")
        follow = metric_import("gsc", "after")
        ready = self.service._measurement_readiness(cycle, [follow])
        self.assertEqual(ready["status"], "ready_for_evaluation")
        cycle["evaluation"] = self.evaluate([base], [follow])
        self.assertEqual(self.service._measurement_readiness(cycle, [follow])["status"], "observed")

    def test_worker_older_pending_versions_are_history_not_separate_active_jobs(self):
        older = self.save_cycle(client_request_id="worker:brief_one:1")
        newer = {**older, "id": "newer-cycle", "client_request_id": "worker:brief_one:2", "status": "evaluated", "updated_at": "2026-10-02T00:00:00Z"}
        context = self.service._outcome_context(URL, [older, newer], [])
        self.assertEqual(context["active_cycles"], [])

    def test_latest_evaluation_uses_observation_time_not_subsequent_cycle_edits(self):
        earlier = self.save_cycle(evaluation={"status": "observed", "recommendation": "Keep", "evaluated_at": "2026-10-01T00:00:00Z"}, updated_at="2026-10-10T00:00:00Z")
        later = {**earlier, "id": "later-observation", "evaluation": {"status": "observed", "recommendation": "Investigate", "evaluated_at": "2026-10-02T00:00:00Z"}}
        self.assertEqual(self.service._outcome_context(URL, [earlier, later], [])["latest_evaluation"]["cycle_id"], "later-observation")

    def worker_draft(self, request="worker:brief-recovery:1"):
        self.seed_pages()
        self.service.import_metrics(self.project["id"], {"source_kind": "gsc", "start_date": "2026-09-01", "end_date": "2026-09-07",
            "csv": f"URL,Clicks,Impressions,CTR,Position\n{URL},10,100,10%,8\n", "client_request_id": "worker-baseline"})
        return {"mode": "manual", "page_url": URL, "client_request_id": request}

    def test_interrupted_worker_placeholder_recovers_same_identity_and_frozen_baseline_once(self):
        payload = self.worker_draft()
        with mock.patch.object(self.service, "_save_cycle", side_effect=RuntimeError("interrupted after placeholder")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                self.service.create_draft(self.project["id"], payload)
        original = self.service._cycles(self.project["id"])[0]
        self.assertEqual(original["status"], "drafting")
        self.assertEqual(original["versions"], [])
        self.service.import_metrics(self.project["id"], {"source_kind": "gsc", "start_date": "2026-09-09", "end_date": "2026-09-15",
            "csv": f"URL,Clicks,Impressions,CTR,Position\n{URL},20,100,20%,8\n", "client_request_id": "newer-import"})
        provider = mock.Mock()
        self.service.nvidia_provider = provider
        recovered = self.service.recover_worker_cycle(self.project["id"], original["id"])
        self.assertEqual(recovered["id"], original["id"])
        self.assertEqual(recovered["status"], "draft_requires_human_review")
        self.assertEqual(len(recovered["versions"]), 1)
        for key in ("frozen_baseline_imports", "frozen_evidence", "source_import_ids", "source_scan_id", "opportunity_id", "client_request_id"):
            self.assertEqual(recovered[key], original[key])
        self.assertEqual(self.service.recover_worker_cycle(self.project["id"], original["id"]), recovered)
        self.assertEqual(len(self.service._cycles(self.project["id"])), 1)
        self.assertEqual(provider.mock_calls, [])

    def test_worker_recovery_held_only_and_does_not_overwrite_an_advanced_cycle(self):
        payload = self.worker_draft()
        cycle = self.service.create_draft(self.project["id"], payload)
        cycle.update(status="draft_held", versions=[], safe_error="RuntimeError", safe_error_reason="interrupted")
        self.service._save_cycle(cycle)
        original_draft_text = self.service._draft_text

        def advance_while_building(current, payload):
            result = original_draft_text(current, payload)
            changed = {**current, "status": "superseded"}
            self.service._save_cycle(changed)
            return result

        with mock.patch.object(self.service, "_draft_text", side_effect=advance_while_building):
            retained = self.service.recover_worker_cycle(self.project["id"], cycle["id"])
        self.assertEqual(retained["status"], "superseded")
        self.assertEqual(retained["versions"], [])
        cycle["status"] = "draft_held"
        self.service._save_cycle(cycle)
        recovered = self.service.recover_worker_cycle(self.project["id"], cycle["id"])
        self.assertEqual(recovered["status"], "draft_requires_human_review")
        self.assertNotIn("safe_error", recovered)

    def test_worker_recovery_leaves_nonworker_nonmanual_and_nonempty_cycles_untouched(self):
        payload = self.worker_draft()
        cycle = self.service.create_draft(self.project["id"], payload)
        for changes in ({}, {"mode": "nvidia", "versions": [], "status": "draft_held"},
                        {"client_request_id": "independent-manual", "versions": [], "status": "drafting"}):
            stored = {**cycle, **changes}
            self.service._save_cycle(stored)
            with mock.patch.object(self.service, "_draft_text", side_effect=AssertionError("must not regenerate")):
                self.assertEqual(self.service.recover_worker_cycle(self.project["id"], stored["id"]), stored)

    def test_worker_owned_approval_requires_internal_reconciliation(self):
        cycle = self.service.create_draft(self.project["id"], self.worker_draft())
        payload = {"expected_hash": cycle["versions"][-1]["hash"], "expected_version": 1, "revised_text": "Canonical worker revision."}
        for attempted in ({**payload}, {key: value for key, value in payload.items() if key != "revised_text"}):
            with self.assertRaisesRegex(ValueError, "worker.*reconciliation"):
                self.service.approve(self.project["id"], cycle["id"], attempted)
        retained = self.service._cycles(self.project["id"])[0]
        self.assertEqual(retained["versions"], cycle["versions"])
        self.assertEqual(retained["approvals"], [])
        approved = self.service.approve(self.project["id"], cycle["id"], payload, worker_reconciliation=True)
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(approved["versions"][-1]["text"], payload["revised_text"])


if __name__ == "__main__":
    unittest.main()
