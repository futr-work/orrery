import json
import unittest
from unittest.mock import patch
import urllib.request
import urllib.error

import orrery
from tests.test_scan_api import InProcessOrreryServer


class AuditApiTests(unittest.TestCase):
    def setUp(self):
        self.server = InProcessOrreryServer(self)
        self.server.start()
        self.base_url = self.server.base_url

    def tearDown(self):
        self.server.stop()
        self.server.cleanup()

    def test_direct_audit_requires_url(self):
        req = urllib.request.Request(
            f"{self.base_url}/api/audit",
            data=json.dumps({}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": self.server.csrf_token},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req)
        self.assertEqual(ctx.exception.code, 400)

    @patch("sitescan.SiteScanner.scan")
    def test_direct_audit_success(self, mock_scan):
        mock_scan.return_value = {
            "status": "completed",
            "pages": [
                {
                    "url": "https://example.com/",
                    "title": "Example Home",
                    "schema_types": ["Organization", "WebSite"],
                }
            ],
            "resources": [{"type": "robots", "url": "https://example.com/robots.txt", "status": "available"}],
            "findings": [
                {
                    "issue_type": "title-too-short",
                    "severity": "info",
                    "title": "Page title too short",
                }
            ],
        }

        req = urllib.request.Request(
            f"{self.base_url}/api/audit",
            data=json.dumps({"url": "https://example.com/", "max_pages": 3}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": self.server.csrf_token},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(data["url"], "https://example.com/")
            self.assertEqual(data["pages_crawled"], 1)
            self.assertIs(data["summary"]["has_robots_txt"], True)
            self.assertEqual(data["summary"]["has_schema"], True)
            self.assertIn("Organization", data["summary"]["schema_types_found"])
            self.assertEqual(len(data["findings"]), 1)

        mock_scan.return_value["resources"][0]["status"] = "missing"
        with urllib.request.urlopen(req) as response:
            self.assertIs(json.load(response)["summary"]["has_robots_txt"], False)


if __name__ == "__main__":
    unittest.main()
