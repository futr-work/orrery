import json
import os
import socket
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing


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
        self.stdout_log = None
        self.stderr_log = None

    def start(self):
        env = os.environ.copy()
        env["ORRERY_TEST_MODE"] = "1"
        self.stdout_log = tempfile.TemporaryFile(mode="w+t")
        self.stderr_log = tempfile.TemporaryFile(mode="w+t")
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
            stdout=self.stdout_log,
            stderr=self.stderr_log,
            text=True,
        )
        deadline = time.monotonic() + 8
        last_error = None
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                stdout, stderr = self.read_logs()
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
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
        self.process = None
        self.close_logs()

    def read_logs(self):
        def read_one(handle):
            if handle is None:
                return ""
            handle.flush()
            handle.seek(0)
            return handle.read()

        return read_one(self.stdout_log), read_one(self.stderr_log)

    def close_logs(self):
        for handle_name in ("stdout_log", "stderr_log"):
            handle = getattr(self, handle_name)
            if handle is not None:
                handle.close()
                setattr(self, handle_name, None)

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


class ProjectMutationApiTests(OrreryIntegrationCase):
    def post_project(self, name, brand, domain, scenario="software"):
        response = self.server.post(
            "/api/projects",
            {
                "name": name,
                "brand": brand,
                "domain": domain,
                "scenario": scenario,
            },
        )
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        return response.json

    def edit_project(self, project_id, name, brand, domain, scenario="software", csrf=True):
        return self.server.post(
            f"/api/projects/{project_id}",
            {
                "name": name,
                "brand": brand,
                "domain": domain,
                "scenario": scenario,
            },
            csrf=csrf,
        )

    def test_repeated_project_create_dedupes_case_and_host_normalization(self):
        first = self.post_project(
            "Northstar Original",
            "NorthStar Ledger",
            "https://Ledger.Example/path?utm=1",
            "software",
        )
        second = self.post_project(
            "Northstar Repeat",
            "northstar ledger",
            "ledger.example",
            "software",
        )
        projects = self.server.get("/api/projects").json

        self.assertEqual(second["id"], first["id"])
        self.assertEqual(
            [project["id"] for project in projects].count(first["id"]),
            1,
        )

    def test_repeated_project_create_with_conflicting_scenario_explains_edit(self):
        project = self.post_project(
            "Northstar Original",
            "Northstar Ledger",
            "ledger.example",
            "software",
        )

        response = self.server.post(
            "/api/projects",
            {
                "name": "Northstar Conflict",
                "brand": "NORTHSTAR LEDGER",
                "domain": "https://ledger.example/",
                "scenario": "product",
            },
        )

        self.assertEqual(response.status, 400)
        error = response.json["error"].lower()
        self.assertIn("saved brand", error)
        self.assertIn("edit", error)
        self.assertIn("business type", error)

    def test_project_edit_persists_after_restart(self):
        project = self.post_project(
            "Northstar Original",
            "Northstar Ledger",
            "ledger.example",
            "software",
        )

        response = self.edit_project(
            project["id"],
            "Northstar Edited",
            "Northstar Labs",
            "labs.example",
            "product",
        )
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        self.server.restart()
        projects = self.server.get("/api/projects").json
        edited = next(item for item in projects if item["id"] == project["id"])

        self.assertEqual(edited["name"], "Northstar Edited")
        self.assertEqual(edited["brand"], "Northstar Labs")
        self.assertEqual(edited["domain"], "labs.example")
        self.assertEqual(edited["scenario"], "product")

    def test_project_edit_requires_csrf_and_valid_scenario(self):
        project = self.post_project(
            "Northstar Original",
            "Northstar Ledger",
            "ledger.example",
            "software",
        )

        no_csrf = self.edit_project(
            project["id"],
            "Northstar Edited",
            "Northstar Labs",
            "labs.example",
            "product",
            csrf=False,
        )
        bad_scenario = self.edit_project(
            project["id"],
            "Northstar Edited",
            "Northstar Labs",
            "labs.example",
            "medical",
        )

        self.assertJsonError(no_csrf)
        self.assertJsonError(bad_scenario)

    def test_mission_snapshot_and_forge_use_original_project_after_edit(self):
        project = self.post_project(
            "Snapshot Original",
            "Snapshot Brand",
            "snapshot.example",
            "software",
        )
        mission = self.poll_mission(
            self.create_mission(
                project["id"],
                "snapshot-before-edit",
                intent="Research Snapshot Brand answer-engine visibility.",
            )["id"]
        )
        self.assertIn(mission["status"], {"completed", "partial"})
        finding_id = mission["findings"][0]["id"]

        edit = self.edit_project(
            project["id"],
            "Snapshot Edited",
            "Edited Brand",
            "edited.example",
            "product",
        )
        self.assertEqual(edit.status, 200, edit.body.decode("utf-8"))

        reloaded = self.server.get(f"/api/missions/{mission['id']}").json
        exported = self.server.get(f"/api/missions/{mission['id']}/export?format=json").json
        snapshot = reloaded["project_snapshot"]

        self.assertEqual(snapshot["brand"], "Snapshot Brand")
        self.assertEqual(snapshot["domain"], "snapshot.example")
        self.assertEqual(snapshot["scenario"], "software")
        self.assertEqual(exported["project_snapshot"], snapshot)

        forge_response = self.server.post(
            f"/api/missions/{mission['id']}/forge",
            {
                "finding_id": finding_id,
                "candidate": "Snapshot Brand publishes source-backed proof for answer engines.",
            },
        )
        self.assertEqual(forge_response.status, 200, forge_response.body.decode("utf-8"))
        forged = self.server.get(f"/api/missions/{mission['id']}").json["forge"]

        self.assertEqual(forged["status"], "completed")
        self.assertEqual(forged["candidate"], "Snapshot Brand publishes source-backed proof for answer engines.")
        self.assertEqual(urllib.parse.urlparse(forged["conditions"]["target_url"]).hostname, "snapshot.example")
        self.assertEqual(forged["result_status"], "inconclusive")
        self.assertEqual(forged["intervention_support_status"], "unknown")

    def test_legacy_null_project_snapshot_backfills_before_edit(self):
        project = self.post_project(
            "Legacy Snapshot",
            "Legacy Brand",
            "legacy.example",
            "software",
        )
        mission = self.poll_mission(
            self.create_mission(
                project["id"],
                "legacy-null-snapshot",
                intent="Research Legacy Brand answer-engine visibility.",
            )["id"]
        )
        with closing(sqlite3.connect(os.path.join(self.server.data_dir.name, "orrery.sqlite3"))) as conn:
            conn.execute("UPDATE missions SET project_json = NULL WHERE id = ?", (mission["id"],))

        edit = self.edit_project(
            project["id"],
            "Legacy Edited",
            "Edited Legacy",
            "edited-legacy.example",
            "local",
        )
        self.assertEqual(edit.status, 200, edit.body.decode("utf-8"))
        reloaded = self.server.get(f"/api/missions/{mission['id']}").json

        self.assertEqual(reloaded["project_snapshot"]["brand"], "Legacy Brand")
        self.assertEqual(reloaded["project_snapshot"]["domain"], "legacy.example")
        self.assertEqual(reloaded["project_snapshot"]["scenario"], "software")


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
