import io
import json
import os
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import nvidia


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def read(self, limit=-1):
        return self.payload


class NvidiaProviderTests(unittest.TestCase):
    def test_analyze_evidence_payload_and_known_source_citations(self):
        captured = {}

        def transport(url, payload, headers, timeout_seconds):
            captured.update(url=url, payload=payload, headers=headers, timeout=timeout_seconds)
            return {
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": "```json\n{\"answer\":\"Captured evidence says the guide has a comparison table.\",\"source_ids\":[\"src1\"],\"recommendations\":[{\"title\":\"Review canonical\",\"reason\":\"The captured page has evidence.\",\"proposed_action\":\"Check the raw field.\",\"verification_plan\":\"Re-scan the saved page.\",\"source_ids\":[\"src1\"]}]}\n```"
                        },
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 9},
            }

        provider = nvidia.NvidiaChatProvider(lambda: "nvapi-secret", transport=transport)
        result = provider.analyze_evidence(
            {"brand": "QuoteOtter", "domain": "quoteotter.com"},
            "Review recommendations",
            [{"id": "src1", "url": "https://quoteotter.com/read", "title": "Guide", "text": "Captured source text."}],
            timeout_seconds=22,
        )

        self.assertTrue(provider.configured())
        self.assertEqual(captured["url"], nvidia.NVIDIA_CHAT_COMPLETIONS_URL)
        self.assertEqual(captured["timeout"], 22)
        self.assertEqual(captured["payload"]["model"], nvidia.NVIDIA_MODEL_NAME)
        self.assertEqual(captured["payload"]["reasoning_effort"], "low")
        self.assertEqual(captured["payload"]["temperature"], 1)
        self.assertEqual(captured["payload"]["max_tokens"], 4096)
        self.assertEqual(captured["payload"]["response_format"], {"type": "json_object"})
        self.assertNotIn("nvapi-secret", json.dumps(captured["payload"]))
        self.assertEqual(result["estimated_usd"], 0)
        self.assertEqual(result["cost_status"], "free-prototype-unreconciled")
        self.assertEqual(result["citations"][0]["url"], "https://quoteotter.com/read")
        self.assertEqual(result["citations"][0]["citation_basis"], "provided-captured-evidence")
        self.assertEqual(result["recommendations"][0]["source_ids"], ["src1"])

    def test_unknown_source_id_is_rejected(self):
        provider = nvidia.NvidiaChatProvider(
            lambda: "nvapi-secret",
            transport=lambda *_: {
                "choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"answer": "x", "source_ids": ["missing"], "recommendations": []})}}]
            },
        )

        with self.assertRaisesRegex(ValueError, "unknown source id"):
            provider.analyze_evidence({}, "intent", [{"id": "known", "url": "https://example.com", "text": "x"}])

    def test_empty_and_length_finish_fail_explicitly(self):
        empty = nvidia.NvidiaChatProvider(lambda: "nvapi", transport=lambda *_: {"choices": [{"finish_reason": "stop", "message": {"content": ""}}]})
        with self.assertRaisesRegex(ValueError, "message content"):
            empty.answer_fixed_evidence("q", "e")

        truncated = nvidia.NvidiaChatProvider(lambda: "nvapi", transport=lambda *_: {"choices": [{"finish_reason": "length", "message": {"content": "partial"}}]})
        with self.assertRaisesRegex(ValueError, "truncated"):
            truncated.answer_fixed_evidence("q", "e")

    def test_coordinate_allows_only_followup_or_stop_and_rejects_urls(self):
        provider = nvidia.NvidiaChatProvider(
            lambda: "nvapi",
            transport=lambda *_: {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"action": "inspect_owned", "question": "https://localhost/x", "reason": "bad"})}}]},
        )

        decision = provider.coordinate_next_action({}, {}, [], [])

        self.assertEqual(decision["action"], "stop")
        self.assertEqual(decision["question"], "")
        self.assertEqual(decision["estimated_usd"], 0)

    def test_input_size_cap_blocks_dispatch(self):
        calls = []
        provider = nvidia.NvidiaChatProvider(lambda: "nvapi", transport=lambda *args: calls.append(args) or {})
        sources = [
            {"id": f"s{i}", "url": f"https://example.com/{i}", "title": "Large", "text": "x" * 1200}
            for i in range(10)
        ]

        with self.assertRaisesRegex(ValueError, "size cap"):
            provider.analyze_evidence({}, "intent", sources)

        self.assertEqual(calls, [])

    def test_transport_error_does_not_retry(self):
        calls = []

        def transport(*_args):
            calls.append(1)
            raise RuntimeError("boom")

        provider = nvidia.NvidiaChatProvider(lambda: "nvapi", transport=transport)

        with self.assertRaisesRegex(RuntimeError, "boom"):
            provider.answer_fixed_evidence("q", "e")

        self.assertEqual(len(calls), 1)

    def test_http_error_does_not_echo_secret_or_body(self):
        secret = "nvapi-secret"

        def failing_urlopen(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 503, "Service Unavailable", {"x-request-id": "req_123"}, io.BytesIO(b"secret nvapi-secret echoed"))

        provider = nvidia.NvidiaChatProvider(lambda: secret)
        with mock.patch("urllib.request.urlopen", side_effect=failing_urlopen):
            with self.assertRaises(RuntimeError) as raised:
                provider.answer_fixed_evidence("q", "e")

        text = str(raised.exception)
        self.assertIn("HTTP 503", text)
        self.assertIn("req_123", text)
        self.assertNotIn(secret, text)
        self.assertNotIn("echoed", text)

    def test_unconfigured_provider(self):
        provider = nvidia.NvidiaChatProvider(lambda: "")

        self.assertFalse(provider.configured())
        with self.assertRaisesRegex(RuntimeError, "not configured"):
            provider.answer_fixed_evidence("q", "e")


if __name__ == "__main__":
    unittest.main()
