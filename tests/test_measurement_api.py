import base64
import hashlib
import io
import unittest
import zipfile

from tests.test_scan_api import InProcessOrreryServer


class MeasurementApiTests(unittest.TestCase):
    def setUp(self):
        self.http = InProcessOrreryServer(self)
        self.http.start()
        self.addCleanup(self.http.cleanup)
        self.addCleanup(self.http.stop)
        self.receipt = {
            "domain": "callfinix.com", "metric": "gsc_clicks", "scope": "property",
            "method": "gsc_web", "start_date": "2026-11-01", "end_date": "2026-11-07",
            "numerator": 0, "evidence": "test-export", "run_id": "week-one",
        }

    def test_post_requires_csrf_and_get_reads_recorded_zero(self):
        self.assertEqual(self.http.post("/api/measurement", self.receipt, csrf=False).status, 403)
        response = self.http.post("/api/measurement", self.receipt)
        self.assertEqual(response.status, 200, response.body)
        overview = self.http.get("/api/measurement")
        self.assertEqual(overview.status, 200)
        properties = {r["domain"]: r for r in overview.json["properties"]}
        row = properties["callfinix.com"]["series"][0]
        self.assertEqual(row["value"], 0)
        self.assertIsNone(row["previous"])
        self.assertIn("gsc_clicks", properties["mediwells.com"]["missing_metrics"])

    def test_batch_is_atomic_and_can_be_retried(self):
        invalid = self.http.post("/api/measurement", {"observations": [self.receipt, {}]})
        self.assertEqual(invalid.status, 400)
        second = dict(self.receipt, start_date="2026-11-08", end_date="2026-11-14", numerator=3, run_id="week-two")
        payload = {"observations": [self.receipt, second]}
        for _ in range(2):
            response = self.http.post("/api/measurement", payload)
            self.assertEqual(response.status, 200, response.body)
        prop = next(r for r in self.http.get("/api/measurement").json["properties"] if r["domain"] == "callfinix.com")
        row = prop["series"][0]
        self.assertEqual((row["previous"], row["value"], row["delta"]), (0, 3, 3))
        self.assertEqual(len(row["history"]), 2)

    def test_receipt_upload_and_protected_evidence_readback(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("Chart.csv", "Date,Clicks,Impressions,CTR,Position\n2026-11-01,1,2,50%,3\n")
            archive.writestr("Pages.csv", "Top pages,Clicks,Impressions,CTR,Position\nhttps://callfinix.com/,1,2,50%,3\n")
            archive.writestr("Queries.csv", "Top queries,Clicks,Impressions,CTR,Position\ncallfinix,1,2,50%,3\n")
            archive.writestr("Filters.csv", "Filter,Value\nSearch type,Web\n")
        body = stream.getvalue()
        payload = {"kind": "gsc", "domain": "callfinix.com", "property": "https://callfinix.com/",
                   "filename": "search.zip", "data": base64.b64encode(body).decode()}
        route = "/api/measurement/import"
        self.assertEqual(self.http.post(route, payload, csrf=False).status, 403)
        self.assertEqual(self.http.post(route, {**payload, "data": "invalid!"}).status, 400)
        self.assertEqual(self.http.post(route, {**payload, "data": base64.b64encode(bytes(44 * 1024 + 1)).decode()}).status, 400)
        first = self.http.post(route, payload)
        self.assertEqual(first.status, 200, first.body)
        self.assertGreater(first.json["inserted"], 0)
        again = self.http.post(route, payload)
        self.assertEqual(again.json["duplicates"], first.json["inserted"])
        digest = hashlib.sha256(body).hexdigest()
        evidence = self.http.get("/api/measurement/evidence/" + digest)
        self.assertEqual(evidence.status, 200)
        self.assertEqual(evidence.body, body)
        self.assertEqual(evidence.headers["Cache-Control"], "no-store")
        self.assertEqual(evidence.headers["Content-Disposition"], f'attachment; filename="{digest}.zip"')
        self.assertEqual(self.http.get("/api/measurement/evidence/" + "0" * 64).status, 404)
