import io
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path

from measurement import MeasurementService
from measurement_import import import_receipt
from orrery import MissionStore


def export(gap=False):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        chart = ["Date,Clicks,Impressions,CTR,Position"]
        for i in range(14):
            if gap and i == 2:
                continue
            day = date(2026, 11, 2) + timedelta(days=i)
            values = "0,0,," if i == 0 else "1,10,10%,2.5"
            chart.append(f"{day},{values}")
        z.writestr("Chart.csv", "\n".join(chart))
        z.writestr("Pages.csv", "Top pages,Clicks,Impressions,CTR,Position\nhttps://sample.com/,4,44,9%,2")
        z.writestr("Queries.csv", "Top queries,Clicks,Impressions,CTR,Position\nexample query,2,15,13%,3")
        z.writestr("Filters.csv", "Filter,Value\nSearch type,Web (text-based)\nDate,Last 3 months")
    return data.getvalue()


class MeasurementImportTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.service = MeasurementService(MissionStore(Path(self.folder.name)))

    def ingest(self, data, domain="sample.com"):
        return import_receipt(self.service, data, "gsc", domain, "sc-domain:" + domain, None)

    def sample_row(self):
        return next(p for p in self.service.overview()["weekly_search"]["properties"] if p["domain"] == "sample.com")

    def test_property_totals_use_chart_and_replay_is_idempotent(self):
        data = export()
        first = self.ingest(data)
        second = self.ingest(data)
        self.assertEqual(first["inserted"], second["duplicates"])
        self.assertEqual(second["inserted"], 0)
        row = self.sample_row()
        self.assertEqual((row["clicks"], row["impressions"], row["previous_clicks"], row["previous_impressions"]),
                         (7, 70, 6, 60))

    def test_incomplete_week_is_unknown(self):
        self.ingest(export(gap=True))
        self.assertIsNone(self.sample_row()["previous_impressions"])

    def test_foreign_property_refused_before_writing(self):
        with self.assertRaises(ValueError):
            self.ingest(export(), domain="other.com")
        self.assertIsNone(self.service.overview()["weekly_search"])

    def test_capacity_refusal_rolls_back_source_and_measurements(self):
        self.service.max_db_bytes = 1
        with self.assertRaisesRegex(ValueError, "capacity"):
            self.ingest(export())
        self.assertIsNone(self.service.overview()["weekly_search"])
        # Use actual stored count; ZIP timestamps can differ between exports.
        with self.service.store._connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM measurement_sources").fetchone()[0], 0)
