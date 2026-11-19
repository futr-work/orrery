import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from scripts import run_question_benchmark as benchmark


class QuestionBenchmarkTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.output = Path(self.folder.name) / "run.json"
        self.config = benchmark.load_config(Path(__file__).resolve().parents[1] /
                                            "docs/inputs/callfinix-buyer-questions-v1.json")
        self.config["questions"] = self.config["questions"][:1]
        self.search = (200, {"success": True, "result": {"result": {"organic": [
            {"link": "https://www.callfinix.com/vs/x/", "title": "Callfinix", "snippet": "Margin ledger"},
            {"link": "https://callfinix.com.other.example/", "title": "Another page", "snippet": "Else"},
        ]}}}, {})
        self.answer = (200, {"model": "actual", "choices": [
            {"message": {"content": "Callfinix [1] and another project [2]."}}]},
                       {"x-governor-model": "served"})

    def test_records_evidence_and_prevents_duplicate_output(self):
        request = Mock(side_effect=[self.search, self.answer])
        rows = benchmark.run(self.config, self.output, "offline", request)
        self.assertEqual(json.loads(self.output.read_text()), rows)
        row = rows[0]
        self.assertEqual("completed", row["status"])
        self.assertEqual("actual", row["actual_model"])
        self.assertEqual([True, True, True], [row[k] for k in ["retrieved", "mentioned", "cited"]])
        self.assertEqual(row["cited"], row["callfinix_cited"])
        self.assertEqual([s["url"] for s in row["sources"]], row["cited_urls"])
        self.assertEqual(benchmark.GOVERNOR_HOST, request.call_args.args[0])
        self.assertEqual(row["requested_model"], request.call_args.args[2]["model"])
        self.assertNotIn("offline", self.output.read_text())
        with self.assertRaises(FileExistsError):
            benchmark.run(self.config, self.output, "offline", request)
        self.assertEqual(2, request.call_count)

    def test_unavailable_answer_preserves_retrieval_without_fabricating_zero(self):
        request = Mock(side_effect=[self.search, (429, {}, {})])
        row = benchmark.run(self.config, self.output, "offline", request)[0]
        self.assertTrue(row["retrieved"])
        self.assertEqual("answer_failed", row["status"])
        self.assertIsNone(row["mentioned"])
        self.assertIsNone(row["cited"])
        self.assertEqual(429, row["answer_status"])

    def test_unavailable_search_skips_inference(self):
        request = Mock(side_effect=TimeoutError)
        row = benchmark.run(self.config, self.output, "offline", request)[0]
        self.assertEqual("search_failed", row["status"])
        self.assertIsNone(row["retrieved"])
        self.assertIsNone(row["cited"])
        self.assertEqual(1, request.call_count)

    def test_external_sources_and_unsupported_indices(self):
        search = copy.deepcopy(self.search)
        del search[1]["result"]["result"]["organic"][0]
        row = benchmark.run(self.config, self.output, "offline",
                            Mock(side_effect=[search, self.answer]))[0]
        self.assertFalse(row["retrieved"])
        self.assertEqual("invalid_citation", row["status"])
        self.assertIsNone(row["cited"])

    def test_measured_zero_and_input_bound(self):
        search = copy.deepcopy(self.search)
        del search[1]["result"]["result"]["organic"][0]
        answer = copy.deepcopy(self.answer)
        answer[1]["choices"][0]["message"]["content"] = "Some other brand [1]."
        row = benchmark.run(self.config, self.output, "offline",
                            Mock(side_effect=[search, answer]))[0]
        self.assertEqual("completed", row["status"])
        self.assertEqual([False]*3, [row[k] for k in ["retrieved", "mentioned", "cited"]])
        self.config["questions"] *= 11
        cfg = self.output.parent / "oversized.json"
        cfg.write_text(json.dumps(self.config))
        with self.assertRaises(ValueError):
            benchmark.load_config(cfg)


if __name__ == "__main__":
    unittest.main()
