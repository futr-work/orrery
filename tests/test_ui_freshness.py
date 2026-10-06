import json
import re
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import orrery
from tests.test_scan_api import JsonResponse


class InProcessUiVersionServer:
    def __init__(self, test_case):
        self.test_case = test_case
        self.data_dir = tempfile.TemporaryDirectory()
        self.original_ui_version = orrery.ui_version
        self.version = "test-ui-v1"
        self.server = None
        self.thread = None
        self.base_url = None
        self.csrf_token = None

    def start(self):
        orrery.ui_version = lambda: self.version
        self.server = orrery.build_server(0, Path(self.data_dir.name))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address
        self.base_url = f"http://{host}:{port}"
        deadline = time.monotonic() + 4
        last = None
        while time.monotonic() < deadline:
            try:
                bootstrap = self.get("/api/bootstrap").json
                self.csrf_token = bootstrap["csrf_token"]
                return
            except Exception as exc:
                last = exc
                time.sleep(0.02)
        self.cleanup()
        self.test_case.fail(f"UI freshness server did not start: {last!r}")

    def cleanup(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        if self.thread is not None:
            self.thread.join(timeout=2)
            self.thread = None
        if self.original_ui_version is not None:
            orrery.ui_version = self.original_ui_version
        self.data_dir.cleanup()

    def request(self, method, path, payload=None, csrf=True):
        body = None
        headers = {"Accept": "application/json", "Host": urllib.parse.urlparse(self.base_url).netloc}
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if csrf and method not in {"GET", "HEAD"} and self.csrf_token:
            headers["X-CSRF-Token"] = self.csrf_token
        req = urllib.request.Request(self.base_url + path, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                return JsonResponse(response.status, dict(response.headers.items()), response.read())
        except urllib.error.HTTPError as exc:
            try:
                return JsonResponse(exc.code, dict(exc.headers.items()), exc.read())
            finally:
                exc.close()

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, payload, csrf=True):
        return self.request("POST", path, payload=payload, csrf=csrf)


class UiFreshnessApiTests(unittest.TestCase):
    def setUp(self):
        self.server = InProcessUiVersionServer(self)
        self.server.start()

    def tearDown(self):
        self.server.cleanup()

    def test_ui_version_endpoint_matches_bootstrap_and_index_meta_without_side_effects(self):
        bootstrap_before = self.server.get("/api/bootstrap").json
        projects_before = self.server.get("/api/projects").json

        version = self.server.get("/api/ui-version")
        index = self.server.get("/")
        bootstrap_after = self.server.get("/api/bootstrap").json
        projects_after = self.server.get("/api/projects").json

        self.assertEqual(version.status, 200, version.body.decode("utf-8"))
        self.assertEqual(version.json, {"version": "test-ui-v1"})
        self.assertEqual(bootstrap_before["ui_version"], "test-ui-v1")
        self.assertEqual(bootstrap_after["ui_version"], "test-ui-v1")
        self.assertEqual(projects_after, projects_before)
        html = index.body.decode("utf-8")
        self.assertIn('name="orrery-ui-version"', html)
        self.assertIn('content="test-ui-v1"', html)
        self.assertNotIn("__ORRERY_UI_VERSION__", html)

    def test_reported_ui_version_tracks_a_changed_server_version(self):
        first = self.server.get("/api/ui-version").json["version"]
        self.server.version = "test-ui-v2"
        second = self.server.get("/api/ui-version").json["version"]

        self.assertEqual(first, "test-ui-v1")
        self.assertEqual(second, "test-ui-v2")
        self.assertRegex(second, r"^test-ui-v2$")


if __name__ == "__main__":
    unittest.main()
