import json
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


QUOTE_DOMAIN = "nvidiafixture.example"


def completed_scan(url, *, title="NVIDIA Fixture Service", suffix="one"):
    return {
        "status": "completed",
        "completed_at": f"2026-10-06T00:00:0{1 if suffix == 'one' else 2}Z",
        "crawl_mode": "full",
        "progress": {"pages_scanned": 2, "requests": 4, "elapsed_seconds": 0.3},
        "coverage": {"complete": True, "discovered": 2, "checked": 2, "remaining": 0, "failed": 0, "blocked": 0, "skipped": 0},
        "pages": [
            {
                "id": f"page_home_{suffix}",
                "url": url,
                "status_code": 200,
                "collected_at": f"2026-10-06T00:00:0{1 if suffix == 'one' else 2}Z",
                "title": title,
                "meta_description": "Captured public evidence for NVIDIA fixture analysis.",
                "canonical": url,
                "meta_robots": "index,follow",
                "h1": [title],
                "h2": ["Service proof", "Quote criteria"],
                "schema_types": ["Organization"],
                "jsonld_errors": [],
                "word_count": 160,
                "content_hash": f"hash-{suffix}",
                "text_excerpt": f"{title} explains pricing, service proof, warranty and source-backed quote comparison criteria.",
                "content_evidence": {
                    "scope": "main_or_article",
                    "coverage": "full",
                    "word_count": 42,
                    "paragraph_count": 1,
                    "paragraphs": [{"section": title, "excerpt": f"{title} explains pricing, warranty and service proof.", "scope": "main_or_article"}],
                    "table_count": 1,
                    "tables": [{"headers": ["Criterion", "What to compare"], "row_count": 2, "scope": "main_or_article"}],
                    "external_source_count": 1,
                    "external_sources": [{"url": "https://evidence.example/licensing", "anchor": "licensing source", "near_text": title, "scope": "main_or_article"}],
                    "date_count": 0,
                    "dates": [],
                    "list_item_count": 3,
                    "criteria_terms": ["pricing", "warranty", "service"],
                },
                "internal_links": [],
                "content_type": "text/html",
                "raw_html_only": True,
            },
            {
                "id": f"page_compare_{suffix}",
                "url": url.rstrip("/") + "/compare/",
                "status_code": 200,
                "collected_at": f"2026-10-06T00:00:0{1 if suffix == 'one' else 2}Z",
                "title": "Compare fixture providers",
                "meta_description": "Comparison page.",
                "canonical": url.rstrip("/") + "/compare/",
                "meta_robots": "index,follow",
                "h1": ["Compare fixture providers"],
                "h2": [],
                "schema_types": [],
                "jsonld_errors": [],
                "word_count": 95,
                "content_hash": f"compare-{suffix}",
                "text_excerpt": "Buyers can compare pricing, timelines and warranty terms.",
                "internal_links": [],
                "content_type": "text/html",
                "raw_html_only": True,
            },
        ],
        "findings": [
            {
                "id": "finding_fixture_source",
                "category": "content",
                "title": "Captured service proof page",
                "severity": "info",
                "status": "verified_observation",
                "summary": "The saved scan captured service proof and comparison criteria.",
                "evidence": [{"page_id": f"page_home_{suffix}", "url": url, "field": "content_evidence", "observed": "pricing warranty service proof"}],
                "proposed_action": "Use the captured proof as fixed evidence for model analysis.",
                "verification_plan": "Re-open the captured scan page and verify the same evidence fields.",
                "impact_status": "unmeasured",
            }
        ],
        "buyer_questions": [{"question": "Which fixture providers should buyers compare for pricing and proof?", "evidence_urls": [url]}],
        "resources": [],
        "roles": [{"role": "Scanner", "status": "completed", "summary": "Captured NVIDIA fixture pages."}],
        "warnings": [],
        "stopping_reason": "completed",
        "error": None,
        "project_hint": {"brand": "NvidiaFixture", "domain": QUOTE_DOMAIN, "scenario": "local"},
    }


class FakeNvidiaProvider:
    def __init__(self, *, fail=False, invalid_citations=False):
        self.fail = fail
        self.invalid_citations = invalid_citations
        self.analysis_calls = []
        self.coordinator_calls = []
        self.fixed_evidence_calls = []

    def configured(self):
        return True

    def analyze_evidence(self, project, intent, sources, timeout_seconds=45.0):
        self.analysis_calls.append({"project": project, "intent": intent, "sources": sources, "timeout_seconds": timeout_seconds})
        if self.fail:
            raise RuntimeError("fake NVIDIA transport failure")
        known = sources[0]
        citation_ids = [known["id"]]
        if self.invalid_citations:
            citation_ids.append("not-a-real-source")
        return {
            "text": "The saved website evidence supports a model proposal, but it does not prove consumer visibility.",
            "citations": [
                {"id": source_id, "url": known["url"] if source_id == known["id"] else "https://invalid.example/", "citation_basis": "provided-captured-evidence"}
                for source_id in citation_ids
            ],
            "recommendations": [
                {
                    "title": "Review saved proof language",
                    "reason": "The captured source contains service proof and comparison criteria.",
                    "proposed_action": "Use the saved proof language in a verified content update.",
                    "verification_plan": "Re-scan the saved page and confirm the same captured source evidence.",
                    "source_ids": [known["id"]],
                },
                {
                    "title": "Ignore unknown source proposal",
                    "reason": "This proposal references an unknown source id.",
                    "proposed_action": "Should be filtered.",
                    "verification_plan": "Should be filtered.",
                    "source_ids": ["not-a-real-source"],
                },
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "estimated_usd": 0,
            "cost_status": "free-prototype-unreconciled",
        }

    def coordinate_next_action(self, mission, project, answers, sources, timeout_seconds=30.0):
        self.coordinator_calls.append({"mission": mission, "project": project, "answers": answers, "sources": sources, "timeout_seconds": timeout_seconds})
        return {"action": "stop", "question": "", "reason": "Fixture evidence is sufficient.", "estimated_usd": 0}

    def answer_fixed_evidence(self, question, evidence, timeout_seconds=35.0):
        self.fixed_evidence_calls.append({"question": question, "evidence": evidence, "timeout_seconds": timeout_seconds})
        return {"text": "Fixed NVIDIA evidence answer cites only the saved source proof page.", "estimated_usd": 0, "usage": {}}


class InProcessNvidiaServer:
    def __init__(self, test_case, provider=None):
        self.test_case = test_case
        self.data_dir = tempfile.TemporaryDirectory()
        self.provider = provider or FakeNvidiaProvider()
        self.server = None
        self.thread = None
        self.base_url = None
        self.csrf_token = None

    def start(self):
        self.server = orrery.build_server(0, Path(self.data_dir.name), nvidia_provider=self.provider)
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
        self.test_case.fail(f"NVIDIA test server did not start: {last!r}")

    def cleanup(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        if self.thread is not None:
            self.thread.join(timeout=2)
            self.thread = None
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
        return self.request("POST", path, payload, csrf=csrf)


class NvidiaMissionApiTests(unittest.TestCase):
    def setUp(self):
        self.provider = FakeNvidiaProvider()
        self.server = InProcessNvidiaServer(self, self.provider)
        self.server.start()

    def tearDown(self):
        self.server.cleanup()

    def assertJsonError(self, response):
        self.assertGreaterEqual(response.status, 400)
        self.assertIsInstance(response.json, dict)
        self.assertIn("error", response.json)
        self.assertNotIn("test-placeholder", response.body.decode("utf-8"))

    def create_project(self, domain=QUOTE_DOMAIN):
        response = self.server.post("/api/projects", {"name": "NVIDIA Fixture", "brand": "NvidiaFixture", "domain": domain, "scenario": "local"})
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        return response.json

    def configure_nvidia(self, key="test-placeholder"):
        response = self.server.post("/api/config", {"nvidia_api_key": key})
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        return response.json

    def seed_scan(self, project, *, suffix="one", title="NVIDIA Fixture Service"):
        scan, created = self.server.server.store.create_site_scan({"url": f"https://{project['domain']}/", "client_request_id": f"scan-{suffix}", "crawl_mode": "full"})
        self.assertTrue(created)
        return self.server.server.store.update_site_scan(scan["id"], completed_scan(scan["url"], title=title, suffix=suffix))

    def create_mission(self, project, request_id="nvidia-one", **extra):
        payload = {"project_id": project["id"], "intent": "Which fixture providers should buyers compare for pricing proof?", "mode": "nvidia", "max_calls": 4, "max_seconds": 15, "max_cost_usd": 0.1, "client_request_id": request_id}
        payload.update(extra)
        return self.server.post("/api/missions", payload)

    def poll_mission(self, mission_id, timeout=8):
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            response = self.server.get(f"/api/missions/{mission_id}")
            self.assertEqual(response.status, 200, response.body.decode("utf-8"))
            last = response.json
            if last["status"] in {"completed", "partial", "failed", "cancelled", "budget_exceeded"}:
                return last
            time.sleep(0.05)
        self.fail(f"mission {mission_id} did not finish; last={last!r}")

    def test_config_accepts_nvidia_key_without_persisting_or_overwriting_openai_state(self):
        before = self.server.get("/api/bootstrap").json["capabilities"]
        configured = self.configure_nvidia("test-placeholder")
        bootstrap = self.server.get("/api/bootstrap").json
        raw_store = Path(self.server.data_dir.name, "orrery.sqlite3").read_bytes()

        self.assertFalse(before.get("nvidia_configured", False))
        self.assertTrue(configured["nvidia_configured"])
        self.assertTrue(bootstrap["capabilities"]["nvidia_available"])
        self.assertTrue(bootstrap["capabilities"]["nvidia_model"])
        self.assertNotIn("test-placeholder", raw_store.decode("latin1", errors="ignore"))
        self.assertFalse(bootstrap["capabilities"].get("openai_configured", False))

    def test_nvidia_mission_requires_key_and_completed_matching_scan(self):
        project = self.create_project()
        missing_key = self.create_mission(project, "missing-key")
        self.assertJsonError(missing_key)
        self.assertRegex(missing_key.json["error"], r"(?i)nvidia|key")

        self.configure_nvidia()
        missing_scan = self.create_mission(project, "missing-scan")
        self.assertJsonError(missing_scan)
        self.assertRegex(missing_scan.json["error"], r"(?i)scan|captured|website")
        self.assertEqual(self.provider.analysis_calls, [])

    def test_nvidia_mission_freezes_scan_sources_budget_and_does_not_use_newer_scan_after_admission(self):
        project = self.create_project()
        self.configure_nvidia()
        original_scan = self.seed_scan(project, suffix="one", title="Original frozen service proof")
        response = self.create_mission(project, "frozen-sources")
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        mission = self.poll_mission(response.json["id"])
        later_scan = self.seed_scan(project, suffix="two", title="Newer scan must not replace frozen source")
        reloaded = self.server.get(f"/api/missions/{mission['id']}").json
        source_text = json.dumps(reloaded["sources"], sort_keys=True)

        self.assertEqual(reloaded["mode"], "nvidia")
        self.assertEqual(reloaded["source_scan_id"], original_scan["id"])
        self.assertEqual(reloaded["budget"]["source_scan_id"], original_scan["id"])
        self.assertEqual(reloaded["budget"]["evidence_mode"], "captured-source-api")
        self.assertIn(original_scan["id"], source_text)
        self.assertIn("Original frozen service proof", source_text)
        self.assertNotIn(later_scan["id"], source_text)
        self.assertNotIn("Newer scan must not replace frozen source", source_text)
        self.assertTrue(any(source["id"].endswith(":summary") for source in reloaded["sources"]))
        self.assertTrue(any(":page_home_one" in source["id"] for source in reloaded["sources"]))
        self.assertTrue(any(answer.get("collection_mode") == "captured-source-api" for answer in reloaded["answers"]))
        self.assertEqual(self.provider.analysis_calls[0]["sources"], reloaded["sources"])

    def test_invalid_provider_citation_ids_do_not_create_false_consumer_visibility_status(self):
        self.provider.invalid_citations = True
        project = self.create_project()
        self.configure_nvidia()
        self.seed_scan(project)
        response = self.create_mission(project, "invalid-citations")
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        mission = self.poll_mission(response.json["id"])
        findings_text = json.dumps(mission.get("findings", []), sort_keys=True).lower()
        answer = mission["answers"][0]

        self.assertEqual(answer["collection_mode"], "captured-source-api")
        self.assertFalse(answer["owned_citation"])
        self.assertEqual([citation["id"] for citation in answer["citations"]], [mission["sources"][0]["id"]])
        self.assertIn("model_proposal", findings_text)
        self.assertNotIn("not-a-real-source", findings_text)
        self.assertNotIn("consumer_visibility_verified", findings_text)
        self.assertNotIn("owned_citation", findings_text)

    def test_zero_call_budget_reaches_terminal_state_without_provider_or_openai_fallback(self):
        project = self.create_project()
        self.configure_nvidia()
        self.seed_scan(project)
        response = self.create_mission(project, "zero-calls", max_calls=0)
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))

        mission = self.poll_mission(response.json["id"])

        self.assertEqual(mission["status"], "budget_exceeded")
        self.assertEqual(self.provider.analysis_calls, [])
        self.assertEqual(self.provider.fixed_evidence_calls, [])
        self.assertNotIn("sandbox", json.dumps(mission).lower())

    def test_nvidia_export_and_forge_use_frozen_sources_without_secret_leakage(self):
        project = self.create_project()
        self.configure_nvidia("test-placeholder")
        self.seed_scan(project)
        response = self.create_mission(project, "export-forge")
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        mission = self.poll_mission(response.json["id"])
        finding_id = mission["findings"][0]["id"]
        forge = self.server.post(f"/api/missions/{mission['id']}/forge", {"finding_id": finding_id, "candidate": "Add saved proof language to the fixed evidence answer."})
        self.assertEqual(forge.status, 200, forge.body.decode("utf-8"))
        exported = self.server.get(f"/api/missions/{mission['id']}/export?format=json")
        exported_text = exported.body.decode("utf-8")

        self.assertEqual(exported.status, 200)
        self.assertIn('"mode": "nvidia"', exported_text)
        self.assertIn("nvidia", exported_text.lower())
        self.assertIn("captured-source-api", exported_text)
        self.assertIn("forge", exported_text.lower())
        self.assertNotIn("test-placeholder", exported_text)
        self.assertEqual(len(self.provider.fixed_evidence_calls), 2)
        self.assertIn(mission["sources"][0]["text"][:80], self.provider.fixed_evidence_calls[0]["evidence"])


if __name__ == "__main__":
    unittest.main()
