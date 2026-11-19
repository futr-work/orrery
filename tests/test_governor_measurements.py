from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from scripts.governor_measurements import BASELINE, governor_rows


class GovernorMeasurementTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "receipt.json"
        config = json.loads(BASELINE.read_text())
        self.row = dict(question=config["questions"][0]["question"], sources=[{"url": "https://callfinix.com/"}],
                        answer="Callfinix [1]", cited_urls=["https://callfinix.com/"], actual_model=config["model"],
                        time_utc="20261119045838", search_status=200)
        self.settings = {k:config[k] for k in ("domain", "brand", "country", "depth", "question_set", "version")}
        self.settings.update(status="completed", answer_status=200)

    def read(self, row, legacy=False, brand="Callfinix"):
        self.path.write_text(json.dumps([row]))
        return list(governor_rows(self.path, "callfinix.com", brand, legacy))

    def test_legacy_matches_new_methods_and_scores(self):
        old = self.read(self.row, legacy=True)
        new = self.read({**self.row, **self.settings})
        self.assertEqual(old, new)
        self.assertEqual([r["numerator"] for r in old], [1, 1, 1])
        changed = self.read({**self.row, **self.settings, "actual_model": "other-model"})
        self.assertEqual(new[0]["method"], changed[0]["method"])
        self.assertNotEqual(new[1]["method"], changed[1]["method"])

    def test_partial_result_preserves_only_observed_metrics(self):
        row = {**self.row, **self.settings}
        for status in ("answer_failed", "incomplete_answer"):
            series = self.read({**row, "status": status, "actual_model": None, "answer": None})
            self.assertEqual([r["metric"] for r in series], ["aeo_retrieval"])
        self.assertEqual(self.read({**row, "status":"search_failed", "sources":[]}), [])
        partial = self.read({**row, "status":"invalid_citation","answer":"Callfinix [2]", "cited_urls":[]})
        self.assertEqual([r["metric"] for r in partial], ["aeo_retrieval","aeo_mention"])

    def test_rejects_misattribution_and_unsupported_citations(self):
        row = {**self.row, **self.settings}
        for changes in [{"cited_urls":["https://internal.invalid/"]}, {"brand":"Different"}, {"domain":"elsewhere.com"},
                        {"cited_urls":[]}, {"mentioned":False}, {"retrieved":False}, {"cited":False}]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.read({**row, **changes})
        with self.assertRaises(ValueError):
            self.read(self.row, legacy=True, brand="another")

    def test_absent_domain_and_brand_is_measured_zero(self):
        row = {**self.row, **self.settings, "sources":[{"url":"https://callfinix.com.examples.org/"}],
               "answer":"Another company [1]", "cited_urls":["https://callfinix.com.examples.org/"]}
        self.assertEqual([item["numerator"] for item in self.read(row)], [0, 0, 0])
