import email.message
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import providers
from orrery import Handler, MissionStore
from swarm import MissionRunner, MissionStopped


class FakeOpenAIResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def read(self, limit=-1):
        return self.payload


class OpenAIProviderContractTests(unittest.TestCase):
    def test_search_answer_sends_bounded_responses_request(self):
        captured = {}
        response_payload = {
            "output": [
                {
                    "type": "web_search_call",
                    "action": {"query": "Where is Northstar Ledger visible?"},
                    "results": [
                        {
                            "url": "https://consulted.example/northstar",
                            "title": "Consulted source",
                        }
                    ],
                },
                {
                    "content": [
                        {
                            "type": "output_text",
                            "text": "Northstar Ledger is visible in cited evidence.",
                            "annotations": [
                                {
                                    "url": "https://northstarledger.example/proof",
                                    "title": "Owned proof",
                                }
                            ],
                        }
                    ]
                }
            ],
            "usage": {"input_tokens": 1200, "output_tokens": 80},
        }

        def fake_urlopen(request, timeout):
            captured["request"] = request
            captured["timeout"] = timeout
            return FakeOpenAIResponse(response_payload)

        provider = providers.OpenAIResponsesProvider(lambda: "sk-test-secret")
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            result = provider.search_answer(
                {
                    "brand": "Northstar Ledger",
                    "domain": "northstarledger.example",
                },
                "Where is Northstar Ledger visible?",
            )

        request_payload = json.loads(captured["request"].data.decode("utf-8"))
        self.assertEqual(captured["request"].full_url, "https://api.openai.com/v1/responses")
        self.assertEqual(request_payload["model"], providers.MODEL_NAME)
        self.assertEqual(request_payload["max_tool_calls"], 1)
        self.assertEqual(request_payload["store"], False)
        self.assertLessEqual(request_payload["max_output_tokens"], providers.MAX_OUTPUT_TOKENS)
        self.assertEqual(request_payload["tools"], [{"type": "web_search"}])
        self.assertEqual(
            [citation["url"] for citation in result["citations"]],
            ["https://northstarledger.example/proof"],
        )
        self.assertEqual(
            [source["url"] for source in result["consulted_sources"]],
            ["https://consulted.example/northstar"],
        )

    def test_parser_keeps_plain_urls_out_of_citations_without_annotations(self):
        text, citations, consulted_sources = providers.parse_response_text_and_citations(
            {
                "output": [
                    {
                        "content": [
                            {
                                "type": "output_text",
                                "text": "Plain mention: https://example.com is not a citation.",
                                "annotations": [],
                            }
                        ]
                    }
                ]
            }
        )

        self.assertIn("https://example.com", text)
        self.assertEqual(citations, [])
        self.assertEqual(consulted_sources, [])

    def test_api_key_is_not_sent_in_payload_or_error_message(self):
        secret = "sk-test-secret"

        def failing_urlopen(request, timeout):
            body = io.BytesIO(
                b'{"error":"upstream echoed sk-test-secret but tests must not"}'
            )
            raise urllib.error.HTTPError(
                request.full_url,
                503,
                "Service Unavailable",
                {},
                body,
            )

        provider = providers.OpenAIResponsesProvider(lambda: secret)
        with mock.patch("urllib.request.urlopen", side_effect=failing_urlopen):
            with self.assertRaises(RuntimeError) as raised:
                provider.search_answer(
                    {"brand": "Northstar Ledger", "domain": "northstarledger.example"},
                    "Check visibility.",
                )

        error_text = str(raised.exception)
        if raised.exception.__cause__ is not None:
            raised.exception.__cause__.close()
        self.assertNotIn(secret, error_text)

    def test_openai_cost_estimate_includes_callback_and_token_ceilings(self):
        cost = providers.estimate_openai_cost(
            input_tokens=8_000,
            output_tokens=700,
            web_search_calls=1,
        )

        self.assertGreaterEqual(cost, providers.WEB_SEARCH_USD_PER_CALL)
        self.assertLess(cost, providers.PROVIDER_REQUEST_RESERVATION_USD)

    def test_coordinate_next_action_sends_bounded_json_request(self):
        captured = {}
        response_payload = {
            "output": [
                {
                    "content": [
                        {
                            "type": "output_text",
                            "text": json.dumps(
                                {
                                    "action": "answer_followup",
                                    "question": "What evidence supports Northstar Ledger for cashflow planning?",
                                    "reason": "The first answer lacked owned citation evidence.",
                                }
                            ),
                            "annotations": [],
                        }
                    ]
                }
            ],
            "usage": {"input_tokens": 500, "output_tokens": 50},
        }

        def fake_urlopen(request, timeout):
            captured["request"] = request
            captured["timeout"] = timeout
            return FakeOpenAIResponse(response_payload)

        provider = providers.OpenAIResponsesProvider(lambda: "sk-test-secret")
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            decision = provider.coordinate_next_action(
                {"intent": "Find Northstar Ledger gaps.", "budget": {"calls": 1}},
                {"brand": "Northstar Ledger", "domain": "northstarledger.example"},
                [{"text": "Competitor cited.", "citations": []}],
                [{"url": "https://example.com", "title": "Example", "kind": "third-party"}],
            )

        request_payload = json.loads(captured["request"].data.decode("utf-8"))
        self.assertEqual(request_payload["model"], providers.MODEL_NAME)
        self.assertEqual(request_payload["store"], False)
        self.assertEqual(request_payload["text"], {"format": {"type": "json_object"}})
        self.assertLessEqual(
            request_payload["max_output_tokens"],
            providers.MAX_COORDINATOR_OUTPUT_TOKENS,
        )
        self.assertNotIn("tools", request_payload)
        self.assertEqual(decision["action"], "answer_followup")
        self.assertIn("Northstar Ledger", decision["question"])

    def test_coordinate_next_action_rejects_disallowed_action(self):
        provider = providers.OpenAIResponsesProvider(lambda: "sk-test-secret")
        provider._request = mock.Mock(
            return_value={
                "output": [
                    {
                        "content": [
                            {
                                "type": "output_text",
                                "text": json.dumps(
                                    {
                                        "action": "fetch_url",
                                        "question": "http://127.0.0.1/private",
                                        "reason": "Try a tool.",
                                    }
                                ),
                                "annotations": [],
                            }
                        ]
                    }
                ]
            }
        )

        decision = provider.coordinate_next_action({}, {}, [], [])

        self.assertEqual(decision["action"], "stop")
        self.assertEqual(decision["question"], "")
        self.assertIn("unsupported", decision["reason"])


class HandlerInputGuardTests(unittest.TestCase):
    def make_handler(self, content_length, body):
        handler = object.__new__(Handler)
        headers = email.message.Message()
        headers["Content-Length"] = str(content_length)
        handler.headers = headers
        handler.rfile = io.BytesIO(body)
        return handler

    def test_read_json_body_rejects_malformed_json(self):
        handler = self.make_handler(1, b"{")

        with self.assertRaisesRegex(ValueError, "valid JSON"):
            handler.read_json_body()

    def test_read_json_body_rejects_negative_content_length(self):
        handler = self.make_handler(-1, b'{"name":"bad"}')

        with self.assertRaisesRegex(ValueError, "Content-Length"):
            handler.read_json_body()

    def test_project_create_rejects_non_object_json_body(self):
        with tempfile.TemporaryDirectory() as data_dir:
            store = MissionStore(Path(data_dir))

            with self.assertRaises(Exception) as raised:
                store.create_project(["not", "an", "object"])
            self.assertIsInstance(raised.exception, ValueError)
            self.assertIn("object", str(raised.exception))


class RunnerBudgetAndCancellationTests(unittest.TestCase):
    def make_store_runner_and_project(self):
        data_dir = tempfile.TemporaryDirectory()
        store = MissionStore(Path(data_dir.name))
        provider = mock.Mock()
        provider.configured.return_value = True
        runner = MissionRunner(store, provider)
        project = store.create_project(
            {
                "name": "Cancellation Lab",
                "brand": "Cancellation Lab",
                "domain": "cancellation.example",
                "scenario": "software",
            }
        )
        return data_dir, store, runner, project

    def seed_completed_mission(
        self,
        store,
        project,
        *,
        created_age_seconds=0,
        elapsed_seconds=1.0,
        max_seconds=5,
        calls=0,
        max_calls=4,
    ):
        mission, _ = store.create_mission(
            {
                "project_id": project["id"],
                "intent": "Does Cancellation Lab appear for cashflow planning?",
                "mode": "sandbox",
                "max_calls": max_calls,
                "max_seconds": max_seconds,
                "max_cost_usd": 0.5,
                "client_request_id": f"seed-{time.monotonic_ns()}",
            }
        )
        store._update_json_field(
            mission["id"],
            "answers_json",
            [
                {
                    "id": "ans_seeded",
                    "query": mission["intent"],
                    "text": "The baseline answer does not mention Cancellation Lab.",
                    "citations": [
                        {
                            "url": "https://cancellation.example/proof",
                            "title": "Owned proof",
                            "quote": "Cancellation Lab publishes cashflow planning proof.",
                        }
                    ],
                    "engine": "test",
                    "collection_mode": "sandbox",
                    "collected_at": "2026-10-03T00:00:00Z",
                    "brand_present": False,
                    "owned_citation": True,
                }
            ],
        )
        store._update_json_field(
            mission["id"],
            "sources_json",
            [
                {
                    "id": "src_seeded",
                    "url": "https://cancellation.example/proof",
                    "title": "Owned proof",
                    "text": "Cancellation Lab publishes cashflow planning proof.",
                    "kind": "owned",
                    "is_synthetic": True,
                    "collected_at": "2026-10-03T00:00:00Z",
                    "status": "collected",
                }
            ],
        )
        store._update_json_field(
            mission["id"],
            "findings_json",
            [
                {
                    "id": "find_seeded",
                    "type": "visibility",
                    "title": "Seeded finding",
                    "severity": "medium",
                    "status": "supported",
                    "summary": "Seeded finding.",
                    "evidence": [{"source_id": "src_seeded", "quote": "Cancellation Lab proof."}],
                    "proposed_action": "Test a candidate.",
                    "verification_plan": "Run Forge.",
                }
            ],
        )
        created_at = (
            datetime.now(timezone.utc) - timedelta(seconds=created_age_seconds)
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        budget = {
            "max_calls": max_calls,
            "calls": calls,
            "max_seconds": max_seconds,
            "elapsed_seconds": elapsed_seconds,
            "max_cost_usd": 0.5,
            "reserved_usd": 0.0,
            "estimated_usd": 0.0,
            "billed_usd": None,
        }
        with closing(store._connect()) as conn:
            conn.execute(
                """
                UPDATE missions
                SET status = 'completed', stopping_reason = 'completed',
                    created_at = ?, budget_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (created_at, json.dumps(budget), created_at, mission["id"]),
            )
        return store.get_mission(mission["id"])

    def test_cost_reservation_limit_stops_before_provider_dispatch(self):
        data_dir, store, runner, project = self.make_store_runner_and_project()
        self.addCleanup(data_dir.cleanup)
        mission, _ = store.create_mission(
            {
                "project_id": project["id"],
                "intent": "Check live budget.",
                "mode": "live",
                "max_calls": 8,
                "max_seconds": 30,
                "max_cost_usd": 0.01,
                "client_request_id": "cost-limit",
            }
        )
        mission["_started_monotonic"] = time.monotonic()

        with self.assertRaises(MissionStopped) as stopped:
            runner.check_admission(
                mission,
                providers.PROVIDER_REQUEST_RESERVATION_USD,
            )

        self.assertEqual(stopped.exception.status, "budget_exceeded")
        self.assertEqual(stopped.exception.reason, "cost_reservation_limit")

    def test_call_limit_stops_before_provider_dispatch(self):
        data_dir, store, runner, project = self.make_store_runner_and_project()
        self.addCleanup(data_dir.cleanup)
        mission, _ = store.create_mission(
            {
                "project_id": project["id"],
                "intent": "Check call budget.",
                "mode": "sandbox",
                "max_calls": 0,
                "max_seconds": 30,
                "max_cost_usd": 0.5,
                "client_request_id": "call-limit",
            }
        )
        mission["_started_monotonic"] = time.monotonic()

        with self.assertRaises(MissionStopped) as stopped:
            runner.check_admission(mission, 0.0, calls=1)

        self.assertEqual(stopped.exception.status, "budget_exceeded")
        self.assertEqual(stopped.exception.reason, "call_limit")

    def test_http_failure_in_live_mode_does_not_fallback_to_sandbox(self):
        data_dir, store, runner, project = self.make_store_runner_and_project()
        self.addCleanup(data_dir.cleanup)
        runner.openai.search_answer.side_effect = RuntimeError("upstream failed")
        mission, _ = store.create_mission(
            {
                "project_id": project["id"],
                "intent": "Check live failure.",
                "mode": "live",
                "max_calls": 8,
                "max_seconds": 30,
                "max_cost_usd": 0.5,
                "client_request_id": "live-http-failure",
            }
        )

        runner._run_guarded(mission["id"])
        failed = store.get_mission(mission["id"])

        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["answers"], [])
        self.assertNotIn("sandbox", json.dumps(failed).lower())

    def test_completed_old_mission_with_low_active_elapsed_admits_forge(self):
        data_dir, store, runner, project = self.make_store_runner_and_project()
        self.addCleanup(data_dir.cleanup)
        mission = self.seed_completed_mission(
            store,
            project,
            created_age_seconds=180,
            elapsed_seconds=1.0,
            max_seconds=5,
        )

        updated = runner.run_forge(
            mission["id"],
            "find_seeded",
            "Cancellation Lab publishes cashflow planning proof.",
        )

        self.assertEqual(updated["status"], "completed")
        self.assertEqual(updated["forge"]["status"], "completed")
        self.assertEqual(updated["budget"]["calls"], 2)
        self.assertLess(updated["budget"]["elapsed_seconds"], 5)

    def test_consumed_active_elapsed_blocks_forge_without_resetting_parent(self):
        data_dir, store, runner, project = self.make_store_runner_and_project()
        self.addCleanup(data_dir.cleanup)
        mission = self.seed_completed_mission(
            store,
            project,
            created_age_seconds=180,
            elapsed_seconds=5.0,
            max_seconds=5,
        )

        with self.assertRaisesRegex(ValueError, "time_limit"):
            runner.run_forge(
                mission["id"],
                "find_seeded",
                "Cancellation Lab publishes cashflow planning proof.",
            )
        unchanged = store.get_mission(mission["id"])

        self.assertEqual(unchanged["status"], "completed")
        self.assertIsNone(unchanged["forge"])
        self.assertEqual(unchanged["budget"]["calls"], 0)

    def test_old_persisted_source_kind_is_reinterpreted_against_project_domain(self):
        data_dir, store, runner, project = self.make_store_runner_and_project()
        self.addCleanup(data_dir.cleanup)
        mission = self.seed_completed_mission(store, project)
        store._update_json_field(
            mission["id"],
            "sources_json",
            [
                {
                    "id": "src_owned_url",
                    "url": "https://docs.cancellation.example/proof",
                    "title": "Owned domain source",
                    "text": "Owned text.",
                    "kind": "third-party",
                },
                {
                    "id": "src_old_owned",
                    "url": "https://competitor.example/proof",
                    "title": "Old owned metadata",
                    "text": "Competitor text.",
                    "kind": "owned",
                },
            ],
        )

        reloaded = store.get_mission(mission["id"])
        by_id = {source["id"]: source for source in reloaded["sources"]}

        self.assertEqual(by_id["src_owned_url"]["kind"], "owned")
        self.assertEqual(by_id["src_owned_url"]["publisher_kind"], "third-party")
        self.assertEqual(by_id["src_old_owned"]["kind"], "competitor")
        self.assertEqual(by_id["src_old_owned"]["publisher_kind"], "owned")

    def test_live_coordinator_followup_action_is_validated_and_stored_as_trigger(self):
        data_dir, store, runner, project = self.make_store_runner_and_project()
        self.addCleanup(data_dir.cleanup)
        runner.openai.search_answer.side_effect = [
            {
                "text": "The answer cites a competitor only.",
                "citations": [],
                "consulted_sources": [],
                "brand_present": False,
                "owned_citation": False,
                "estimated_usd": 0.01,
            },
            {
                "text": "Cancellation Lab appears with owned evidence.",
                "citations": [],
                "consulted_sources": [],
                "brand_present": True,
                "owned_citation": True,
                "estimated_usd": 0.01,
            },
        ]
        runner.openai.coordinate_next_action.return_value = {
            "action": "answer_followup",
            "question": "What evidence supports Cancellation Lab for cashflow planning?",
            "reason": "The first answer lacked owned citation evidence.",
            "estimated_usd": 0.01,
        }
        mission, _ = store.create_mission(
            {
                "project_id": project["id"],
                "intent": "Check live coordinator.",
                "mode": "live",
                "max_calls": 8,
                "max_seconds": 30,
                "max_cost_usd": 0.5,
                "client_request_id": "coordinator-followup",
            }
        )

        runner._run_guarded(mission["id"])
        completed = store.get_mission(mission["id"])
        followup_tasks = [
            task
            for task in completed["tasks"]
            if task["title"] == "Coordinator answer follow-up"
        ]

        self.assertEqual(completed["status"], "completed")
        self.assertEqual(len(followup_tasks), 1)
        self.assertEqual(
            followup_tasks[0]["trigger"],
            "The first answer lacked owned citation evidence.",
        )
        self.assertEqual(completed["answers"][1]["query"], "What evidence supports Cancellation Lab for cashflow planning?")

    def test_finding_evidence_matches_sources_by_url_not_position(self):
        data_dir, store, runner, project = self.make_store_runner_and_project()
        self.addCleanup(data_dir.cleanup)
        mission = {"id": "mis_match", "intent": "Check cited evidence."}
        answer = {
            "text": "Cancellation Lab appears with owned-source support.",
            "citations": [
                {
                    "url": "https://cancellation.example/owned",
                    "title": "Owned",
                    "quote": "Owned quote",
                },
                {
                    "url": "https://third.example/story",
                    "title": "Third",
                    "quote": "Third quote",
                },
            ],
            "brand_present": True,
            "owned_citation": True,
        }
        sources = [
            {
                "id": "src_third",
                "url": "https://third.example/story",
                "title": "Third",
                "text": "Third quote",
                "kind": "third-party",
            },
            {
                "id": "src_owned",
                "url": "https://cancellation.example/owned",
                "title": "Owned",
                "text": "Owned quote",
                "kind": "owned",
            },
        ]

        finding = runner.build_finding(project, mission, "ans_match", answer, sources, False)
        evidence_by_quote = {
            item.get("quote"): item.get("source_id")
            for item in finding["evidence"]
            if item.get("source_id")
        }

        self.assertEqual(evidence_by_quote["Owned quote"], "src_owned")
        self.assertEqual(evidence_by_quote["Third quote"], "src_third")

    def test_found_owned_finding_includes_owned_followup_source_evidence(self):
        data_dir, store, runner, project = self.make_store_runner_and_project()
        self.addCleanup(data_dir.cleanup)
        mission = {"id": "mis_followup", "intent": "What owned proof supports cashflow planning?"}
        answer = {
            "text": "The answer names only a competitor.",
            "citations": [],
            "brand_present": False,
            "owned_citation": False,
        }
        owned_source = {
            "id": "src_owned_followup",
            "url": "https://cancellation.example/proof",
            "title": "Owned proof",
            "text": "Cancellation Lab has owned proof for cashflow planning.",
            "kind": "owned",
        }

        finding = runner.build_finding(
            project,
            mission,
            "ans_followup",
            answer,
            [owned_source],
            True,
        )

        self.assertEqual(finding["status"], "supported")
        self.assertIn(
            "src_owned_followup",
            {item.get("source_id") for item in finding["evidence"]},
        )

    def test_cross_domain_followup_source_does_not_support_found_owned_claim(self):
        data_dir, store, runner, project = self.make_store_runner_and_project()
        self.addCleanup(data_dir.cleanup)
        mission = {"id": "mis_redirect", "intent": "Check redirected owned fetch."}
        answer = {
            "text": "The answer names only a competitor.",
            "citations": [],
            "brand_present": False,
            "owned_citation": False,
        }
        redirected_source = {
            "id": "src_redirect",
            "requested_url": "https://cancellation.example",
            "url": "https://elsewhere.example/landing",
            "title": "Redirect target",
            "text": "Cancellation Lab appears on a redirected page.",
            "kind": "owned",
        }

        finding = runner.build_finding(
            project,
            mission,
            "ans_redirect",
            answer,
            [redirected_source],
            True,
        )

        self.assertEqual(finding["status"], "inconclusive")
        self.assertNotIn("found owned evidence", finding["summary"].lower())

    def test_failed_owned_followup_does_not_claim_owned_evidence_was_found(self):
        data_dir, store, runner, project = self.make_store_runner_and_project()
        self.addCleanup(data_dir.cleanup)
        runner.openai.search_answer.return_value = {
            "text": "The answer names only a competitor.",
            "citations": [],
            "brand_present": False,
            "owned_citation": False,
            "estimated_usd": 0.01,
        }
        runner.run_adaptive_followup = mock.Mock(
            return_value={
                "event": "Adaptive follow-up could not fetch owned domain: blocked",
                "result": "Owned source follow-up failed closed without substituting sandbox evidence.",
            }
        )
        mission, _ = store.create_mission(
            {
                "project_id": project["id"],
                "intent": "Check live follow-up failure.",
                "mode": "live",
                "max_calls": 8,
                "max_seconds": 30,
                "max_cost_usd": 0.5,
                "client_request_id": "followup-failure",
            }
        )

        runner._run_guarded(mission["id"])
        completed = store.get_mission(mission["id"])

        self.assertEqual(completed["findings"][0]["status"], "inconclusive")
        self.assertNotIn("found owned evidence", completed["findings"][0]["summary"].lower())

    def test_forge_is_rejected_after_mission_is_cancelled(self):
        data_dir, store, runner, project = self.make_store_runner_and_project()
        self.addCleanup(data_dir.cleanup)
        mission, _ = store.create_mission(
            {
                "project_id": project["id"],
                "intent": "Cancelled Forge.",
                "mode": "sandbox",
                "max_calls": 8,
                "max_seconds": 30,
                "max_cost_usd": 0.5,
                "client_request_id": "cancelled-forge",
            }
        )
        store._update_json_field(
            mission["id"],
            "answers_json",
            [
                {
                    "id": "ans_cancelled",
                    "query": "Cancelled Forge.",
                    "text": "Baseline answer.",
                    "citations": [],
                    "engine": "test",
                    "collection_mode": "sandbox",
                    "collected_at": "2026-10-03T00:00:00Z",
                    "brand_present": False,
                    "owned_citation": False,
                }
            ],
        )
        store._update_json_field(
            mission["id"],
            "findings_json",
            [
                {
                    "id": "find_cancelled",
                    "type": "visibility",
                    "title": "Cancelled finding",
                    "severity": "medium",
                    "status": "supported",
                    "summary": "A seeded finding.",
                    "evidence": [{"quote": "Baseline answer."}],
                    "proposed_action": "Do not run.",
                    "verification_plan": "Do not run.",
                }
            ],
        )
        store.cancel_mission(mission["id"])

        with self.assertRaisesRegex(ValueError, "cancelled|terminal|not running"):
            runner.run_forge(
                mission["id"],
                "find_cancelled",
                "Cancellation Lab candidate.",
            )

    def test_cancelled_slow_mission_dispatches_no_new_tasks_after_stop(self):
        data_dir, store, runner, project = self.make_store_runner_and_project()
        self.addCleanup(data_dir.cleanup)
        entered_collect = threading.Event()
        release_collect = threading.Event()

        def slow_collect(mission, project):
            entered_collect.set()
            self.assertTrue(release_collect.wait(timeout=3))
            return {
                "id": "ans_slow",
                "query": mission["intent"],
                "text": "Cancellation Lab appears in a slow answer.",
                "citations": [
                    {
                        "url": "https://cancellation.example/proof",
                        "title": "Proof",
                        "quote": "Cancellation Lab proof",
                    }
                ],
                "engine": "slow test engine",
                "collection_mode": "sandbox",
                "collected_at": "2026-10-03T00:00:00Z",
                "brand_present": True,
                "owned_citation": True,
                "_corpus_sources": [],
            }

        runner.collect_answer = slow_collect
        mission, _ = store.create_mission(
            {
                "project_id": project["id"],
                "intent": "Cancel a slow worker.",
                "mode": "sandbox",
                "max_calls": 8,
                "max_seconds": 30,
                "max_cost_usd": 0.5,
                "client_request_id": "cancel-slow-worker",
            }
        )
        runner.dispatch(mission["id"])
        self.assertTrue(entered_collect.wait(timeout=3))
        before_cancel = store.get_mission(mission["id"])

        store.cancel_mission(mission["id"])
        release_collect.set()
        runner._threads[mission["id"]].join(timeout=3)
        cancelled = store.get_mission(mission["id"])

        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(
            len(cancelled["tasks"]),
            len(before_cancel["tasks"]),
        )
        self.assertEqual(cancelled["answers"], [])
        self.assertEqual(cancelled["findings"], [])


class PublicDocumentCrawlTransportTests(unittest.TestCase):
    def fetch_fixture(self, body, headers=None, max_bytes=None):
        from unittest.mock import patch
        import providers
        with patch.object(providers, "validate_public_destination", return_value={"url": "https://example.com/sitemap.xml.gz", "host_header": "example.com"}), patch.object(providers, "pinned_http_request", return_value={"status": 200, "headers": headers or {"content-type": "application/xml"}, "body": body}) as request:
            result = providers.fetch_public_document("https://example.com/sitemap.xml.gz", max_bytes=max_bytes)
            return result, request.call_args

    def test_compressed_sitemap_is_decoded_before_xml_discovery(self):
        import gzip
        xml = b'<urlset><url><loc>https://example.com/product</loc></url></urlset>'
        result, _ = self.fetch_fixture(gzip.compress(xml))
        self.assertEqual(result["html"], xml.decode())

    def test_expanded_document_obeys_the_requested_byte_limit(self):
        import gzip
        with self.assertRaisesRegex(ValueError, "decompressed size limit"):
            self.fetch_fixture(gzip.compress(b"a" * 256), max_bytes=100)

    def test_large_crawl_document_does_not_change_model_source_defaults(self):
        import providers
        body = b"x" * (providers.MAX_SOURCE_BYTES + 1)
        with self.assertRaisesRegex(ValueError, "size limit"):
            self.fetch_fixture(body)
        result, args = self.fetch_fixture(body, max_bytes=300_000)
        self.assertEqual(len(result["html"]), len(body))
        self.assertEqual(args.kwargs["max_bytes"], 300_000)


if __name__ == "__main__":
    unittest.main()
