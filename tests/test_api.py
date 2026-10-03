import json
import os
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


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


class OrreryServer:
    def __init__(self, test_case):
        self.test_case = test_case
        self.port = _free_port()
        self.data_dir = tempfile.TemporaryDirectory()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.process = None
        self.csrf_token = None

    def start(self):
        env = os.environ.copy()
        env["ORRERY_TEST_MODE"] = "1"
        self.process = subprocess.Popen(
            [
                "python3",
                "orrery.py",
                "--port",
                str(self.port),
                "--data-dir",
                self.data_dir.name,
            ],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.monotonic() + 8
        last_error = None
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                stdout, stderr = self.process.communicate(timeout=1)
                self.test_case.fail(
                    "Orrery server exited during startup\n"
                    f"stdout:\n{stdout}\nstderr:\n{stderr}"
                )
            try:
                bootstrap = self.get("/api/bootstrap").json
                self.csrf_token = bootstrap["csrf_token"]
                return
            except Exception as exc:  # pragma: no cover - only used for diagnostics
                last_error = exc
                time.sleep(0.05)
        self.stop()
        self.test_case.fail(f"Orrery server did not become ready: {last_error!r}")

    def restart(self):
        self.stop()
        self.port = _free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.start()

    def stop(self):
        if self.process is None:
            return
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.communicate(timeout=3)
        else:
            self.process.communicate(timeout=1)
        self.process = None

    def cleanup(self):
        self.stop()
        self.data_dir.cleanup()

    def request(self, method, path, payload=None, headers=None, csrf=True):
        body = None
        request_headers = {
            "Accept": "application/json",
            "Host": f"127.0.0.1:{self.port}",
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
                return JsonResponse(
                    response.status,
                    dict(response.headers.items()),
                    response.read(),
                )
        except urllib.error.HTTPError as exc:
            try:
                return JsonResponse(exc.code, dict(exc.headers.items()), exc.read())
            finally:
                exc.close()

    def get(self, path, headers=None):
        return self.request("GET", path, headers=headers)

    def post(self, path, payload, headers=None, csrf=True):
        return self.request("POST", path, payload=payload, headers=headers, csrf=csrf)


class OrreryIntegrationCase(unittest.TestCase):
    def setUp(self):
        self.server = OrreryServer(self)
        self.server.start()

    def tearDown(self):
        self.server.cleanup()

    def assertJsonError(self, response):
        self.assertGreaterEqual(response.status, 400)
        payload = response.json
        self.assertIsInstance(payload, dict)
        self.assertIn("error", payload)
        self.assertIsInstance(payload["error"], str)
        self.assertNotIn("sk-", payload["error"])

    def create_project(self, name="Acme Search", scenario="software"):
        response = self.server.post(
            "/api/projects",
            {
                "name": name,
                "brand": name,
                "domain": f"{name.lower().replace(' ', '')}.example",
                "scenario": scenario,
            },
        )
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        return response.json

    def create_mission(
        self,
        project_id,
        client_request_id,
        mode="sandbox",
        intent="Find answer-engine visibility gaps for this project.",
        max_calls=8,
        max_seconds=30,
        max_cost_usd=0.5,
    ):
        response = self.server.post(
            "/api/missions",
            {
                "project_id": project_id,
                "intent": intent,
                "mode": mode,
                "max_calls": max_calls,
                "max_seconds": max_seconds,
                "max_cost_usd": max_cost_usd,
                "client_request_id": client_request_id,
            },
        )
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        return response.json

    def poll_mission(self, mission_id, timeout=12):
        terminal = {
            "completed",
            "partial",
            "cancelled",
            "budget_exceeded",
            "failed",
        }
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            response = self.server.get(f"/api/missions/{mission_id}")
            self.assertEqual(response.status, 200, response.body.decode("utf-8"))
            last = response.json
            if last["status"] in terminal:
                return last
            time.sleep(0.05)
        self.fail(f"mission {mission_id} did not finish; last state: {last!r}")


class BootstrapApiTests(OrreryIntegrationCase):
    def test_bootstrap_returns_csrf_and_local_capabilities(self):
        bootstrap = self.server.get("/api/bootstrap").json

        self.assertIsInstance(bootstrap["csrf_token"], str)
        self.assertTrue(bootstrap["csrf_token"])
        self.assertIsInstance(bootstrap["projects"], list)
        self.assertEqual(bootstrap["capabilities"]["local_only"], True)
        self.assertIn("live_available", bootstrap["capabilities"])

    def test_create_project_persists_after_restart(self):
        project = self.create_project("Northstar Analytics", "software")

        self.server.restart()
        projects = self.server.get("/api/projects").json

        self.assertIn(project["id"], {item["id"] for item in projects})

    def test_mission_lists_are_scoped_to_project(self):
        first = self.create_project("Northstar Analytics", "software")
        second = self.create_project("Market Lane", "product")
        mission = self.create_mission(first["id"], "scope-one")

        first_missions = self.server.get(f"/api/projects/{first['id']}/missions").json
        second_missions = self.server.get(f"/api/projects/{second['id']}/missions").json

        self.assertIn(mission["id"], {item["id"] for item in first_missions})
        self.assertNotIn(mission["id"], {item["id"] for item in second_missions})

    def test_duplicate_client_request_id_returns_existing_mission(self):
        project = self.create_project("Northstar Analytics", "software")

        first = self.create_mission(project["id"], "same-request")
        second = self.create_mission(project["id"], "same-request")
        missions = self.server.get(f"/api/projects/{project['id']}/missions").json

        self.assertEqual(second["id"], first["id"])
        self.assertEqual(
            [item["id"] for item in missions].count(first["id"]),
            1,
        )

    def test_new_client_request_id_creates_new_mission(self):
        project = self.create_project("Northstar Analytics", "software")

        first = self.create_mission(project["id"], "request-one")
        second = self.create_mission(project["id"], "request-two")

        self.assertNotEqual(second["id"], first["id"])

    def test_decision_persists_after_restart(self):
        project = self.create_project("Northstar Analytics", "software")
        mission = self.create_mission(project["id"], "decision-request")

        response = self.server.post(
            f"/api/missions/{mission['id']}/decision",
            {"status": "accepted", "note": "Use this as the next content brief."},
        )
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))

        self.server.restart()
        persisted = self.server.get(f"/api/missions/{mission['id']}").json

        self.assertEqual(persisted["decision"]["status"], "accepted")
        self.assertEqual(
            persisted["decision"]["note"],
            "Use this as the next content brief.",
        )

    def test_zero_budget_refuses_mission_admission(self):
        project = self.create_project("Northstar Analytics", "software")

        response = self.server.post(
            "/api/missions",
            {
                "project_id": project["id"],
                "intent": "Run without any admitted calls.",
                "mode": "sandbox",
                "max_calls": 0,
                "max_seconds": 30,
                "max_cost_usd": 0.5,
                "client_request_id": "zero-call-budget",
            },
        )

        if response.status >= 400:
            self.assertJsonError(response)
            return
        mission = self.poll_mission(response.json["id"])
        self.assertIn(mission["status"], {"budget_exceeded", "failed", "cancelled"})
        self.assertNotEqual(mission["status"], "completed")

    def test_live_mission_without_key_fails_closed(self):
        project = self.create_project("Northstar Analytics", "software")

        response = self.server.post(
            "/api/missions",
            {
                "project_id": project["id"],
                "intent": "Use live search without configured credentials.",
                "mode": "live",
                "max_calls": 2,
                "max_seconds": 10,
                "max_cost_usd": 0.5,
                "client_request_id": "live-without-key",
            },
        )

        if response.status >= 400:
            self.assertJsonError(response)
            return
        mission = self.poll_mission(response.json["id"])
        self.assertEqual(mission["mode"], "live")
        self.assertIn(mission["status"], {"failed", "partial", "budget_exceeded"})
        answer_modes = {answer.get("collection_mode") for answer in mission["answers"]}
        self.assertNotIn("sandbox", answer_modes)
        self.assertNotIn("rehearsal", answer_modes)

    def test_export_json_includes_mode_and_omits_api_key(self):
        project = self.create_project("Northstar Analytics", "software")
        mission = self.poll_mission(
            self.create_mission(project["id"], "json-export")["id"]
        )

        response = self.server.get(f"/api/missions/{mission['id']}/export?format=json")
        exported_text = response.body.decode("utf-8")
        exported = json.loads(exported_text)

        self.assertEqual(response.status, 200)
        self.assertEqual(exported["mode"], "sandbox")
        self.assertIn("answers", exported)
        self.assertNotIn("openai_api_key", exported_text)
        self.assertNotIn("sk-", exported_text)


class ApiGuardTests(OrreryIntegrationCase):
    def test_mutation_without_csrf_token_is_rejected(self):
        response = self.server.post(
            "/api/projects",
            {
                "name": "No CSRF",
                "brand": "No CSRF",
                "domain": "nocsrf.example",
                "scenario": "software",
            },
            csrf=False,
        )

        self.assertJsonError(response)

    def test_foreign_origin_mutation_is_rejected(self):
        response = self.server.post(
            "/api/projects",
            {
                "name": "Foreign Origin",
                "brand": "Foreign Origin",
                "domain": "foreign.example",
                "scenario": "software",
            },
            headers={"Origin": "https://attacker.example"},
        )

        self.assertJsonError(response)

    def test_foreign_host_is_rejected(self):
        response = self.server.get(
            "/api/bootstrap",
            headers={"Host": "attacker.example"},
        )

        self.assertGreaterEqual(response.status, 400)

    def test_invalid_project_scenario_is_rejected(self):
        response = self.server.post(
            "/api/projects",
            {
                "name": "Bad Scenario",
                "brand": "Bad Scenario",
                "domain": "bad.example",
                "scenario": "medical",
            },
        )

        self.assertJsonError(response)

    def test_static_path_traversal_is_rejected(self):
        response = self.server.get("/%2e%2e/docs/mvp-build.md")

        self.assertGreaterEqual(response.status, 400)


if __name__ == "__main__":
    unittest.main()
