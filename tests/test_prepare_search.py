import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from scripts.prepare_search import prepare


class SearchImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.pages = self.csv("pages", 'https://a.test/guide,20,"1,000",2%,4.2\nhttps://a.test/,1,4,25%,2')

    def csv(self, name, text, dimension="Top pages"):
        path = self.directory / (name + ".csv")
        path.write_text(f"{dimension},Clicks,Impressions,CTR,Position\n{text}\n", encoding="utf-8-sig")
        return path

    def test_matches_only_exact_pages_and_queries(self):
        prior = self.csv("prior", "https://a.test/guide,10,250,4%,6\nhttp://a.test/,1,2,50%,1")
        queries = self.csv("queries", '"gear, trail",4,16,25%,2.3\npack,2,8,25%,4', "Top queries")
        old = self.csv("old", '"gear, trail",2,16,12.5%,6.2', "Top queries")
        result = prepare(self.pages, "Northwind", "2026-12-23", prior, queries, old)
        guide, home = result["searchConsole"]["pages"]
        self.assertEqual(guide["impressions"], 1000)
        self.assertEqual(guide["previous"]["clicks"], 10)
        self.assertIsNone(home["previous"])
        self.assertNotIn("query", guide)
        gear, pack = result["keywords"]
        self.assertEqual(gear, {"query": "gear, trail", "position": 2.3, "previous": 6.2,
                                "clicks": 4, "impressions": 16, "volume": None,
                                "market": "All", "device": "All", "competitors": {}})
        self.assertIsNone(pack["previous"])

    def test_omits_query_parameters_without_blending_counts(self):
        page = self.csv("params", "https://a.test/?key=private,20,40,50%,2\nhttps://a.test/,1,4,25%,2")
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            result = prepare(page, "A", "2026-04-30")
        self.assertNotIn("private", json.dumps(result) + errors.getvalue())
        self.assertEqual(result["searchConsole"]["pages"][0]["clicks"], 1)
        self.assertIn("Excluded 1", errors.getvalue())
        self.assertEqual(result["keywords"], [])

    def test_rejects_invalid_rows_and_incompatible_inputs(self):
        for text in ("https://a.test,9,1,900%,1", "https://a.test,1,2,50%,nan",
                     "https://a.test,1,2,50%,1\nhttp://a.test,1,2,50%,2",
                     "https://user:private@a.test,1,2,50%,1", "https://a.test,1,2,50%,1,2"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                prepare(self.csv("bad", text), "A", "2026-01-01")
        with self.assertRaises(ValueError):
            prepare(self.pages, "A", "2026-01-01", previous_queries=self.pages)
        with self.assertRaises(ValueError):
            prepare(self.pages, "A", "2026-02-31")
        with self.assertRaises(ValueError):
            prepare(self.pages, "A", "2026-01-01", queries=self.pages)
