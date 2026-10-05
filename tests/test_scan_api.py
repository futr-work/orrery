import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import orrery


class JsonResponse:
    def __init__(self, status, headers, body):
        self.status = status
        self.headers = headers
        self.body = body

    @property
    def json(self):
        if not self.body:
            return None
        return json.loads(self.body.decode("utf-8"))


class FakeSiteScanRunner:
    def __init__(self, hold=False):
        self.hold = hold
        self.dispatches = []
        self.store = None

    def close(self):
        pass

    def dispatch(self, scan_id):
        self.dispatches.append(scan_id)
        if self.hold:
            return
        scan = self.store.get_site_scan(scan_id)
        if "/fail" in scan["url"]:
            self.store.update_site_scan(
                scan_id,
                {
                    "status": "failed",
                    "stopping_reason": "fetch_failed",
                    "error": "fake fetch failure",
                    "completed_at": "2026-10-05T00:00:00Z",
                    "roles": [{"role": "Scanner", "status": "failed", "summary": "fake fetch failure"}],
                },
            )
            return
        self.store.update_site_scan(scan_id, completed_scan(scan))


def completed_scan(scan):
    return {
        "status": "completed",
        "completed_at": "2026-10-05T00:00:00Z",
        "progress": {"pages_scanned": 1, "requests": 2, "elapsed_seconds": 0.2},
        "pages": [
            {
                "id": "page_home",
                "url": scan["url"],
                "status_code": 200,
                "collected_at": "2026-10-05T00:00:00Z",
                "title": "Example Brand",
                "meta_description": "Example description",
                "canonical": scan["url"],
                "meta_robots": "index,follow",
                "h1": ["Example Brand"],
                "h2": ["Proof"],
                "schema_types": ["Organization"],
                "jsonld_errors": [],
                "word_count": 42,
                "content_hash": "hash-home",
                "text_excerpt": "Example Brand explains its service.",
                "internal_links": [],
                "content_type": "text/html",
                "raw_html_only": True,
            }
        ],
        "findings": [
            {
                "id": "finding_title",
                "category": "content",
                "title": "Title observed",
                "severity": "info",
                "status": "verified_observation",
                "summary": "The home page title was captured.",
                "evidence": [{"page_id": "page_home", "url": scan["url"], "field": "title", "observed": "Example Brand"}],
                "proposed_action": "Review the title for clarity.",
                "verification_plan": "Re-scan the same URL.",
                "impact_status": "unmeasured",
            }
        ],
        "buyer_questions": [
            {
                "question": "What does Example Brand do?",
                "rationale": "The page states the service but needs buyer framing.",
                "evidence_urls": [scan["url"]],
            }
        ],
        "resources": [],
        "roles": [{"role": "Scanner", "status": "completed", "summary": "Captured one page."}],
        "warnings": [],
        "stopping_reason": "completed",
        "error": None,
    }


class DeterministicSiteScanner:
    def __init__(self):
        self.calls = 0

    def scan(self, url, limits, update=None, cancelled=None):
        self.calls += 1
        title = "Before title" if self.calls == 1 else "After title"
        result = {
            "status": "completed",
            "completed_at": "2026-10-05T00:00:00Z",
            "progress": {"pages_scanned": 1, "requests": self.calls, "elapsed_seconds": 0.1 * self.calls},
            "pages": [
                {
                    "id": "page_home",
                    "url": url,
                    "status_code": 200,
                    "title": title,
                    "meta_description": "Same description",
                    "canonical": url,
                    "meta_robots": "",
                    "h1": [title],
                    "h2": [],
                    "schema_types": [],
                    "content_hash": f"hash-{self.calls}",
                    "raw_html_only": True,
                }
            ],
            "findings": [],
            "buyer_questions": [],
            "resources": [],
            "roles": [{"role": "Scanner", "status": "completed", "summary": title}],
            "warnings": [],
            "stopping_reason": "completed",
            "error": None,
            "project_hint": {"brand": "Example", "domain": "example.com", "scenario": "software"},
            "changes": None,
        }
        if update:
            update({"progress": result["progress"], "pages": result["pages"]})
        return result


class InProcessOrreryServer:
    def __init__(self, test_case, runner=None, data_dir=None):
        self.test_case = test_case
        self.data_dir = data_dir or tempfile.TemporaryDirectory()
        self.runner = runner or FakeSiteScanRunner()
        self.server = None
        self.thread = None
        self.base_url = None
        self.csrf_token = None

    def start(self):
        self.server = orrery.build_server(0, Path(self.data_dir.name))
        self.runner.store = self.server.store
        self.server.scan_runner = self.runner
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address
        self.base_url = f"http://{host}:{port}"
        deadline = time.monotonic() + 4
        last_error = None
        while time.monotonic() < deadline:
            try:
                bootstrap = self.get("/api/bootstrap").json
                self.csrf_token = bootstrap["csrf_token"]
                return
            except Exception as exc:
                last_error = exc
                time.sleep(0.02)
        self.stop()
        self.test_case.fail(f"in-process Orrery server did not start: {last_error!r}")

    def stop(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        if self.thread is not None:
            self.thread.join(timeout=2)
            self.thread = None

    def cleanup(self):
        self.stop()
        self.data_dir.cleanup()

    def restart(self, runner=None):
        self.stop()
        if runner is not None:
            self.runner = runner
        self.start()

    def request(self, method, path, payload=None, headers=None, csrf=True):
        body = None
        request_headers = {
            "Accept": "application/json",
            "Host": urllib.parse.urlparse(self.base_url).netloc,
        }
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        if csrf and method not in {"GET", "HEAD"} and self.csrf_token:
            request_headers["X-CSRF-Token"] = self.csrf_token
        if headers:
            request_headers.update(headers)
        req = urllib.request.Request(
            self.base_url + path,
            data=body,
            headers=request_headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=4) as response:
                return JsonResponse(response.status, dict(response.headers.items()), response.read())
        except urllib.error.HTTPError as exc:
            try:
                return JsonResponse(exc.code, dict(exc.headers.items()), exc.read())
            finally:
                exc.close()

    def get(self, path, headers=None):
        return self.request("GET", path, headers=headers)

    def post(self, path, payload, headers=None, csrf=True):
        return self.request("POST", path, payload=payload, headers=headers, csrf=csrf)


class SiteScanApiTests(unittest.TestCase):
    def setUp(self):
        self.runner = FakeSiteScanRunner()
        self.server = InProcessOrreryServer(self, self.runner)
        self.server.start()

    def tearDown(self):
        self.server.cleanup()

    def assertJsonError(self, response):
        self.assertGreaterEqual(response.status, 400)
        self.assertIsInstance(response.json, dict)
        self.assertIn("error", response.json)

    def start_scan(self, url="https://example.com/?utm=1#top", request_id="scan-one", **limits):
        payload = {
            "url": url,
            "client_request_id": request_id,
            **limits,
        }
        response = self.server.post("/api/site-scans", payload)
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        return response.json


    def test_real_site_scan_manager_persists_comparison_from_injected_scanner(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            store = orrery.MissionStore(Path(tmpdir))
            scanner = DeterministicSiteScanner()
            manager = orrery.SiteScanManager(store, scanner=scanner)
            try:
                first, created = store.create_site_scan({"url": "https://example.com/", "client_request_id": "manager-one"})
                self.assertTrue(created)
                manager.dispatch(first["id"])
                first_done = self.wait_for_scan_status(store, first["id"], "completed")

                second, created = store.create_site_scan({"url": "https://example.com/", "client_request_id": "manager-two"})
                self.assertTrue(created)
                manager.dispatch(second["id"])
                second_done = self.wait_for_scan_status(store, second["id"], "completed")
            finally:
                manager.close()

        self.assertIsNone(first_done.get("changes"))
        self.assertEqual(second_done["changes"]["baseline_id"], first["id"])
        self.assertIn(
            {"url": "https://example.com/", "field": "title", "before": "Before title", "after": "After title"},
            second_done["changes"]["items"],
        )

    def wait_for_scan_status(self, store, scan_id, status):
        deadline = time.monotonic() + 4
        last = None
        while time.monotonic() < deadline:
            last = store.get_site_scan(scan_id)
            if last["status"] == status:
                return last
            time.sleep(0.02)
        self.fail(f"scan {scan_id} did not reach {status}; last={last}")

    def test_site_scan_create_dedupes_persists_and_exports(self):
        first = self.start_scan(max_pages=5, max_requests=12, max_seconds=30)
        second = self.start_scan(url="https://example.com/#again", request_id="scan-one")
        listed = self.server.get("/api/site-scans?url=https%3A%2F%2Fexample.com%2F").json

        self.assertEqual(second["id"], first["id"])
        self.assertEqual(self.runner.dispatches.count(first["id"]), 1)
        self.assertEqual(listed[0]["id"], first["id"])

        next_runner = FakeSiteScanRunner()
        self.server.restart(next_runner)
        reloaded = self.server.get(f"/api/site-scans/{first['id']}").json
        json_export = self.server.get(f"/api/site-scans/{first['id']}/export?format=json")
        markdown_export = self.server.get(f"/api/site-scans/{first['id']}/export?format=markdown")

        self.assertEqual(reloaded["status"], "completed")
        self.assertEqual(next_runner.dispatches, [])
        self.assertEqual(json_export.status, 200)
        self.assertIn("public-html", json_export.body.decode("utf-8"))
        self.assertEqual(markdown_export.status, 200)
        self.assertIn("Example Brand", markdown_export.body.decode("utf-8"))

    def test_site_scan_guards_and_failure_state(self):
        no_csrf = self.server.post(
            "/api/site-scans",
            {"url": "https://example.com/", "client_request_id": "guard"},
            csrf=False,
        )
        foreign_origin = self.server.post(
            "/api/site-scans",
            {"url": "https://example.com/", "client_request_id": "origin"},
            headers={"Origin": "https://attacker.example"},
        )
        failed = self.start_scan("https://example.com/fail", "scan-fail")
        reloaded = self.server.get(f"/api/site-scans/{failed['id']}").json

        self.assertJsonError(no_csrf)
        self.assertJsonError(foreign_origin)
        self.assertEqual(reloaded["status"], "failed")
        self.assertIn("fake fetch failure", reloaded["error"])

    def test_cancel_held_site_scan_stops_new_work_and_keeps_progress(self):
        held_runner = FakeSiteScanRunner(hold=True)
        self.server.restart(held_runner)
        scan = self.start_scan("https://example.com/", "scan-cancel")

        cancelled = self.server.post(f"/api/site-scans/{scan['id']}/cancel", {}).json
        reloaded = self.server.get(f"/api/site-scans/{scan['id']}").json

        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(reloaded["status"], "cancelled")
        self.assertEqual(held_runner.dispatches, [scan["id"]])


    def test_cancelled_site_scan_keeps_terminal_state_but_accounts_late_progress(self):
        held_runner = FakeSiteScanRunner(hold=True)
        self.server.restart(held_runner)
        scan = self.start_scan("https://example.com/", "scan-cancel-accounting")

        cancelled = self.server.post(f"/api/site-scans/{scan['id']}/cancel", {}).json
        updated = self.server.server.store.update_site_scan(
            scan["id"],
            {
                "status": "completed",
                "progress": {"pages_scanned": 7, "requests": 9, "elapsed_seconds": 2.5},
                "pages": [{"id": "late_page", "url": "https://example.com/late"}],
            },
        )

        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(updated["status"], "cancelled")
        self.assertEqual(updated["stopping_reason"], "cancelled")
        self.assertEqual(updated["progress"]["requests"], 9)
        self.assertEqual(updated["progress"]["elapsed_seconds"], 2.5)
        self.assertEqual(updated["pages"], [])

    def test_restart_marks_running_scan_partial_without_redispatch(self):
        held_runner = FakeSiteScanRunner(hold=True)
        self.server.restart(held_runner)
        scan = self.start_scan("https://example.com/", "scan-restart")

        next_runner = FakeSiteScanRunner()
        self.server.restart(next_runner)
        reloaded = self.server.get(f"/api/site-scans/{scan['id']}").json

        self.assertEqual(reloaded["status"], "partial")
        self.assertEqual(reloaded["stopping_reason"], "server_restarted")
        self.assertEqual(next_runner.dispatches, [])


if __name__ == "__main__":
    unittest.main()
