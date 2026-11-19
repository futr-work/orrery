import json
import math
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import orrery
import quality
from tests.test_scan_api import JsonResponse


QUOTE_DOMAIN = "nvidiafixture.example"
ROOT_URL = f"https://{QUOTE_DOMAIN}/"
RAW_DRAFT_URL = f"https://{QUOTE_DOMAIN}/raw-draft/"
GUIDE_URL = f"https://{QUOTE_DOMAIN}/guide/"
SERVICE_URL = f"https://{QUOTE_DOMAIN}/service/"
NEARBY_URL = f"https://{QUOTE_DOMAIN}/nearby/"
DUPLICATE_TITLE = "Compare Fixture Providers by ZIP | NvidiaFixture"


def content_evidence(words, *, title, paragraphs=None, tables=None, sources=None, schema=None):
    return {
        "scope": "main_or_article",
        "coverage": "full",
        "word_count": words,
        "paragraph_count": len(paragraphs or [title]),
        "paragraphs": [
            {"section": title, "excerpt": excerpt, "scope": "main_or_article"}
            for excerpt in (paragraphs or [f"{title} explains public evidence for buyers."])
        ],
        "table_count": len(tables or []),
        "tables": tables or [],
        "external_source_count": len(sources or []),
        "external_sources": sources or [],
        "date_count": 0,
        "dates": [],
        "list_item_count": 4 if words >= 25 else 0,
        "criteria_terms": ["pricing", "warranty", "service", "proof"] if words >= 25 else [],
        "schema_observed": schema or [],
    }


def page(page_id, url, title, *, canonical=None, schema_types=None, words=120, paragraphs=None, tables=None, sources=None, h1=None):
    return {
        "id": page_id,
        "url": url,
        "status_code": 200,
        "collected_at": "2026-10-06T00:00:01Z",
        "title": title,
        "meta_description": f"Captured public evidence for {title}.",
        "canonical": canonical or url,
        "meta_robots": "index,follow",
        "h1": h1 if h1 is not None else [title],
        "h2": ["Service proof", "Quote criteria"] if words >= 25 else [],
        "schema_types": schema_types or [],
        "jsonld_errors": [],
        "word_count": words,
        "content_hash": f"hash-{page_id}",
        "text_excerpt": (paragraphs or [f"{title} public evidence."])[0],
        "content_evidence": content_evidence(words, title=title, paragraphs=paragraphs, tables=tables, sources=sources, schema=schema_types),
        "internal_links": [],
        "content_type": "text/html",
        "raw_html_only": True,
    }


def completed_scan(url, *, title="NVIDIA Fixture", suffix="one"):
    root = url.rstrip("/") + "/"
    guide_paragraphs = [
        "Article guide has comparison criteria.",
        "It already has table, source link and Article schema.",
    ]
    return {
        "status": "completed",
        "completed_at": f"2026-10-06T00:00:0{1 if suffix == 'one' else 2}Z",
        "crawl_mode": "full",
        "progress": {"pages_scanned": 4, "requests": 6, "elapsed_seconds": 0.3},
        "coverage": {"complete": True, "discovered": 4, "checked": 4, "remaining": 0, "failed": 0, "blocked": 0, "skipped": 0},
        "pages": [
            page(f"page_service_{suffix}", SERVICE_URL, DUPLICATE_TITLE, canonical=root, schema_types=[], words=70, paragraphs=["Canonical points to homepage; raw title is shared."]),
            page(f"page_nearby_{suffix}", NEARBY_URL, DUPLICATE_TITLE, schema_types=[], words=64, paragraphs=["Shared raw title on a separate route."]),
            page(
                f"page_guide_{suffix}",
                GUIDE_URL,
                "Compare Fixture Providers Pricing Proof Guide",
                schema_types=["Article", "BreadcrumbList"],
                words=216,
                paragraphs=guide_paragraphs,
                tables=[{"headers": ["Criterion", "What to verify"], "row_count": 3, "scope": "main_or_article"}],
                sources=[{"url": "https://evidence.example/licensing", "anchor": "licensing source", "near_text": "verify warranty and service proof", "scope": "main_or_article"}],
                h1=["How to compare fixture providers"],
            ),
            page(f"page_rawdraft_{suffix}", RAW_DRAFT_URL, "Raw draft holding page", schema_types=[], words=7, paragraphs=["Draft shell only."], h1=[]),
        ],
        "findings": [
            {
                "id": "finding_fixture_source",
                "category": "content",
                "title": "Captured service proof page",
                "severity": "info",
                "status": "verified_observation",
                "summary": "The saved scan captured service proof and comparison criteria.",
                "evidence": [{"page_id": f"page_guide_{suffix}", "url": GUIDE_URL, "field": "content_evidence", "observed": "Article guide has table, source link and comparison criteria"}],
                "proposed_action": "Use the captured proof as fixed evidence for model analysis.",
                "verification_plan": "Re-open the captured scan page and verify the same evidence fields.",
                "impact_status": "unmeasured",
            }
        ],
        "buyer_questions": [{"question": "Which fixture providers should buyers compare for pricing and proof?", "evidence_urls": [GUIDE_URL]}],
        "resources": [],
        "roles": [{"role": "Scanner", "status": "completed", "summary": "Captured NVIDIA fixture pages."}],
        "warnings": ["Raw draft route has sparse server-delivered body content."],
        "stopping_reason": "completed",
        "error": None,
        "project_hint": {"brand": "NvidiaFixture", "domain": QUOTE_DOMAIN, "scenario": "local"},
    }


class FakeNvidiaProvider:
    def __init__(self, *, fail=False, invalid_citations=False, coordinator_mode="catalog_complete", proposal_mode="all"):
        self.fail = fail
        self.invalid_citations = invalid_citations
        self.coordinator_mode = coordinator_mode
        self.proposal_mode = proposal_mode
        self.analysis_calls = []
        self.coordinator_calls = []
        self.fixed_evidence_calls = []

    def configured(self):
        return True

    def _catalog_by_type(self, sources):
        catalog = quality.build_issue_catalog(sources)
        by_type = {}
        for issue in catalog:
            by_type.setdefault(issue["issue_type"], issue)
        return catalog, by_type

    def _proposal_for_issue(self, issue):
        return {
            "issue_id": issue["issue_id"],
            "title": issue["title"],
            "reason": issue["summary"],
            "proposed_action": issue["proposed_action"],
            "verification_plan": issue["verification_plan"],
            "source_ids": [item["source_id"] for item in issue.get("evidence", []) if item.get("source_id")],
        }

    def analyze_evidence(self, project, intent, sources, timeout_seconds=45.0):
        self.analysis_calls.append({"project": project, "intent": intent, "sources": sources, "timeout_seconds": timeout_seconds})
        if self.fail:
            raise RuntimeError("fake NVIDIA transport failure")
        catalog, by_type = self._catalog_by_type(sources)
        known = sources[0]
        citation_ids = [known["id"]]
        if self.invalid_citations:
            citation_ids.append("not-a-real-source")
        issue_order = ("duplicate_raw_titles", "homepage_canonical_targets") if self.proposal_mode == "omit_raw" else ("duplicate_raw_titles", "homepage_canonical_targets", "raw_content_delivery")
        if self.proposal_mode == "only_remaining":
            first = self.analysis_calls[0]["intent"] if self.analysis_calls else intent
            if intent == first:
                issue_order = ("duplicate_raw_titles", "homepage_canonical_targets")
            else:
                issue_order = ("raw_content_delivery",)
        if self.proposal_mode == "repeat_only":
            issue_order = ("duplicate_raw_titles", "homepage_canonical_targets")
        valid = [self._proposal_for_issue(by_type[k]) for k in issue_order if k in by_type]
        duplicate_again = dict(valid[0]) if valid else {"title": "Duplicate title cleanup again", "reason": "same raw title", "source_ids": [known["id"]]}
        duplicate_again["title"] = "Repeat duplicate raw title recommendation"
        unsupported = [
            {"title": "Add 1200 words and Product schema", "reason": "minimum 1200 words and product schema will improve rankings", "proposed_action": "Publish boilerplate FAQ/Product schema.", "verification_plan": "Check rich results.", "source_ids": [known["id"]]},
            {"title": "Fix circular canonical", "reason": "The homepage canonical should not be circular", "proposed_action": "Rewrite canonicals for an unsupported cycle.", "verification_plan": "Re-scan canonical graph.", "source_ids": [known["id"]]},
        ]
        if self.proposal_mode == "bad_first4":
            recommendations = valid[:2] + unsupported[:2]
        elif self.proposal_mode == "only_remaining":
            recommendations = valid
        elif self.proposal_mode == "repeat_only":
            recommendations = valid if len(self.analysis_calls) <= 1 else valid[:1]
        else:
            recommendations = valid + [duplicate_again] + unsupported
        return {
            "text": "Trusted summary: saved scan evidence supports catalog-backed observations only. The healthy Article guide already has structured schema facts, comparison table evidence and source links; raw draft pages need review, not speculative word targets.",
            "citations": [
                {"id": source_id, "url": known["url"] if source_id == known["id"] else "https://invalid.example/", "citation_basis": "provided-captured-evidence"}
                for source_id in citation_ids
            ],
            "recommendations": recommendations,
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "estimated_usd": 0,
            "cost_status": "free-prototype-unreconciled",
        }

    def coordinate_next_action(self, mission, project, answers, sources, timeout_seconds=30.0):
        self.coordinator_calls.append({"mission": mission, "project": project, "answers": answers, "sources": sources, "timeout_seconds": timeout_seconds})
        if self.coordinator_mode == "human_clarification":
            return {"action": "answer_followup", "question": "Could you please specify which page should be changed?", "reason": "Bad clarification should be rejected.", "estimated_usd": 0}
        if self.coordinator_mode == "valid_remaining":
            issue_id = (mission.get("remaining_issue_ids") or [""])[0]
            return {"action": "answer_followup", "issue_id": issue_id, "question": "Check whether the raw rendered content issue remains on captured pages", "reason": "Bounded catalog follow-up.", "estimated_usd": 0}
        if self.coordinator_mode == "repeat_remaining":
            issue_id = (mission.get("remaining_issue_ids") or [""])[0]
            return {"action": "answer_followup", "issue_id": issue_id, "question": "Check whether the raw rendered content issue remains on captured pages", "reason": "Follow-up should not add repeated findings.", "estimated_usd": 0}
        if self.coordinator_mode == "useful_followup":
            return {"action": "answer_followup", "question": "Check whether the canonical mismatch appears on captured service routes", "reason": "Bounded catalog follow-up.", "estimated_usd": 0}
        return {"action": "stop", "question": "", "reason": "Catalog issues are complete; no further model call is needed.", "estimated_usd": 0}

    def answer_fixed_evidence(self, question, evidence, timeout_seconds=35.0):
        self.fixed_evidence_calls.append({"question": question, "evidence": evidence, "timeout_seconds": timeout_seconds})
        return {"text": "Fixed NVIDIA evidence answer cites only saved catalog-backed observations.", "estimated_usd": 0, "usage": {}}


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


def report_count(report, *names):
    for name in names:
        value = report.get(name) if isinstance(report, dict) else None
        if isinstance(value, int):
            return value
    raise AssertionError(f"quality_report missing any numeric count {names}: {report!r}")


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

    def seed_scan(self, project, *, suffix="one", title="NVIDIA Fixture"):
        scan, created = self.server.server.store.create_site_scan({"url": f"https://{project['domain']}/", "client_request_id": f"scan-{suffix}", "crawl_mode": "full"})
        self.assertTrue(created)
        return self.server.server.store.update_site_scan(scan["id"], completed_scan(scan["url"], title=title, suffix=suffix))

    def create_mission(self, project, request_id="nvidia-one", **extra):
        payload = {"project_id": project["id"], "intent": "Which fixture providers should buyers compare for pricing proof?", "mode": "nvidia", "max_calls": 5, "max_seconds": 15, "max_cost_usd": 0.1, "client_request_id": request_id}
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

    def completed_mission(self, request_id="nvidia-one", provider=None):
        if provider is not None:
            self.tearDown()
            self.provider = provider
            self.server = InProcessNvidiaServer(self, self.provider)
            self.server.start()
        project = self.create_project()
        self.configure_nvidia()
        scan = self.seed_scan(project)
        response = self.create_mission(project, request_id)
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        return project, scan, self.poll_mission(response.json["id"])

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
        original_scan = self.seed_scan(project, suffix="one", title="Original proof")
        response = self.create_mission(project, "frozen-sources")
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        mission = self.poll_mission(response.json["id"])
        later_scan = self.seed_scan(project, suffix="two", title="Newer scan")
        reloaded = self.server.get(f"/api/missions/{mission['id']}").json
        source_text = json.dumps(reloaded["sources"], sort_keys=True)

        self.assertEqual(reloaded["mode"], "nvidia")
        self.assertEqual(reloaded["source_scan_id"], original_scan["id"])
        self.assertEqual(reloaded["budget"]["source_scan_id"], original_scan["id"])
        self.assertEqual(reloaded["budget"]["evidence_mode"], "captured-source-api")
        self.assertIn(original_scan["id"], source_text)
        self.assertNotIn(later_scan["id"], source_text)
        self.assertNotIn("Newer scan must not replace frozen source", source_text)
        self.assertTrue(any(source["id"].endswith(":summary") for source in reloaded["sources"]))
        self.assertTrue(any(":page_service_one" in source["id"] for source in reloaded["sources"]))
        self.assertTrue(any(answer.get("collection_mode") == "captured-source-api" for answer in reloaded["answers"]))
        self.assertEqual(self.provider.analysis_calls[0]["sources"], reloaded["sources"])

    def test_quality_validates_catalog_backed_observations_and_rejects_unsupported_model_copy(self):
        _project, _scan, mission = self.completed_mission("quality-report")
        findings = mission.get("findings", [])
        findings_text = json.dumps(findings, sort_keys=True).lower()
        sources_text = json.dumps(mission.get("sources", []), sort_keys=True)
        report = mission.get("quality_report") or mission.get("budget", {}).get("quality_report")
        report_text = json.dumps(report, sort_keys=True).lower()
        accepted_types = {finding.get("issue_type") for finding in findings}

        self.assertEqual(mission["status"], "completed")
        self.assertIn("duplicate_raw_titles", accepted_types)
        self.assertIn("homepage_canonical_targets", accepted_types)
        self.assertIn("raw_content_delivery", accepted_types)
        self.assertTrue(all(finding.get("status") == "supported_observation" for finding in findings), findings)
        self.assertEqual([finding.get("issue_type") for finding in findings].count("duplicate_raw_titles"), 1, findings)
        self.assertIn("duplicate_catalog_issue", report_text)
        self.assertGreaterEqual(report_count(report, "catalog_count", "catalog_total", "total_catalog_issues", "supported_catalog_total"), 3)
        self.assertGreaterEqual(report_count(report, "accepted", "accepted_count", "accepted_proposals"), 3)
        self.assertGreaterEqual(report_count(report, "rejected", "rejected_count", "rejected_proposals"), 1)
        self.assertIn("Article", sources_text)
        self.assertIn("BreadcrumbList", sources_text)
        self.assertIn("table_count", sources_text)
        self.assertIn(RAW_DRAFT_URL, sources_text)
        self.assertIn("raw_body_words", sources_text)
        self.assertIn("Trusted summary", mission["answers"][0]["text"])
        self.assertFalse(mission["answers"][0]["owned_citation"])

    def test_quality_report_withholds_false_premise_proposals_within_provider_cap(self):
        provider = FakeNvidiaProvider(proposal_mode="bad_first4")
        _project, _scan, mission = self.completed_mission("unsupported-proposals", provider=provider)
        report = mission.get("quality_report") or mission.get("budget", {}).get("quality_report")
        report_text = json.dumps(report, sort_keys=True).lower()
        findings_text = json.dumps(mission.get("findings", []), sort_keys=True).lower()

        self.assertEqual(mission["status"], "completed")
        self.assertIn("false_premise_unsupported_by_catalog", report_text)
        self.assertRegex(report_text, r"word|schema|circular|false_premise")
        self.assertGreaterEqual(report_count(report, "rejected", "rejected_count", "rejected_proposals"), 2)
        self.assertNotIn("minimum 1200 words", findings_text)
        self.assertNotIn("product schema", findings_text)

    def test_human_clarification_followup_is_rejected_before_second_analyzer_call(self):
        provider = FakeNvidiaProvider(coordinator_mode="human_clarification", proposal_mode="omit_raw")
        _project, _scan, mission = self.completed_mission("bad-followup", provider=provider)
        event_text = json.dumps(mission.get("events", []) + mission.get("tasks", []), sort_keys=True).lower()

        self.assertEqual(mission["status"], "completed")
        self.assertEqual(len(provider.analysis_calls), 1)
        self.assertIn("human", event_text)
        self.assertIn("clarification", event_text)

    def test_complete_catalog_stops_without_wasted_coordinator_or_openai_fallback(self):
        _project, _scan, mission = self.completed_mission("catalog-complete")
        budget = mission["budget"]
        serialized = json.dumps(mission, sort_keys=True).lower()

        self.assertEqual(mission["status"], "completed")
        self.assertEqual(mission.get("stopping_reason"), "evidence_checks_complete")
        self.assertEqual(len(self.provider.analysis_calls), 1)
        self.assertEqual(self.provider.coordinator_calls, [])
        self.assertTrue(math.isfinite(float(budget.get("estimated_usd", 0))))
        self.assertTrue(math.isfinite(float(budget.get("reserved_usd", 0))))
        self.assertNotIn("sandbox", serialized)
        self.assertNotIn("api.openai.com", serialized)


    def test_valid_remaining_issue_followup_adds_one_check_and_stops_after_three_calls(self):
        provider = FakeNvidiaProvider(coordinator_mode="valid_remaining", proposal_mode="only_remaining")
        _project, _scan, mission = self.completed_mission("valid-remaining-followup", provider=provider)
        findings = mission.get("findings", [])
        accepted_types = [finding.get("issue_type") for finding in findings]

        self.assertEqual(mission["status"], "completed")
        self.assertEqual(mission.get("stopping_reason"), "bounded_followup_complete")
        self.assertEqual(len(provider.analysis_calls), 2)
        self.assertEqual(len(provider.coordinator_calls), 1)
        self.assertEqual(mission["budget"]["calls"], 3)
        self.assertIn("raw_content_delivery", accepted_types)
        self.assertEqual(accepted_types.count("raw_content_delivery"), 1)

    def test_repeat_only_followup_stops_without_second_loop_or_new_findings(self):
        provider = FakeNvidiaProvider(coordinator_mode="repeat_remaining", proposal_mode="repeat_only")
        _project, _scan, mission = self.completed_mission("repeat-only-followup", provider=provider)
        report = mission.get("quality_report") or mission.get("budget", {}).get("quality_report")
        accepted_types = [finding.get("issue_type") for finding in mission.get("findings", [])]

        self.assertEqual(mission["status"], "completed")
        self.assertEqual(mission.get("stopping_reason"), "no_new_supported_findings")
        self.assertEqual(len(provider.analysis_calls), 2)
        self.assertEqual(len(provider.coordinator_calls), 1)
        self.assertEqual(mission["budget"]["calls"], 3)
        self.assertNotIn("raw_content_delivery", accepted_types)
        self.assertEqual(report_count(report, "accepted_count", "accepted"), 2)
        self.assertGreaterEqual(report_count(report, "rejected_count", "rejected"), 1)

    def test_tight_one_call_budget_completes_catalog_without_coordinator(self):
        project = self.create_project()
        self.configure_nvidia()
        self.seed_scan(project)
        response = self.create_mission(project, "one-call-complete", max_calls=1)
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        mission = self.poll_mission(response.json["id"])

        self.assertEqual(mission["status"], "completed")
        self.assertEqual(mission.get("stopping_reason"), "evidence_checks_complete")
        self.assertEqual(mission["budget"]["calls"], 1)
        self.assertEqual(len(self.provider.analysis_calls), 1)
        self.assertEqual(self.provider.coordinator_calls, [])

    def test_captured_source_pack_is_bounded_json_and_retains_sparse_and_healthy_controls(self):
        scan = {"id": "scan_pack", "url": ROOT_URL, "created_at": "2026-10-06T00:00:00Z"}
        scan.update(completed_scan(ROOT_URL))
        sources = orrery.captured_scan_sources(scan, {"domain": QUOTE_DOMAIN}, "Which fixture providers should buyers compare for pricing proof?")
        encoded = json.dumps(sources, ensure_ascii=False).encode("utf-8")
        source_ids = [source["id"] for source in sources]

        self.assertLessEqual(len(encoded), 6500)
        self.assertIn("scan_pack:summary", source_ids)
        self.assertIn("scan_pack:page_guide_one", source_ids)
        self.assertIn("scan_pack:page_rawdraft_one", source_ids)
        for source in sources:
            parsed = json.loads(source["text"])
            self.assertIsInstance(parsed, dict)
        guide = next(source for source in sources if source["id"].endswith(":page_guide_one"))
        raw = next(source for source in sources if source["id"].endswith(":page_rawdraft_one"))
        self.assertIn("Article", guide["text"])
        self.assertEqual(raw["facts"]["raw_body_words"], 7)

    def test_captured_source_pack_uses_origin_root_for_nonroot_scan_start(self):
        scan = {"id": "scan_nonroot", "url": f"https://{QUOTE_DOMAIN}/about/", "created_at": "2026-10-06T00:00:00Z"}
        scan.update(completed_scan(scan["url"]))
        # The fixture's service page canonicalizes to the origin home page, not /about/.
        scan["pages"][0]["canonical"] = ROOT_URL
        sources = orrery.captured_scan_sources(scan, {"domain": QUOTE_DOMAIN}, "Which fixture providers should buyers compare for pricing proof?")
        summary = json.loads(next(source["text"] for source in sources if source["id"].endswith(":summary")))

        self.assertEqual(summary["root_canonical_count"], 1)
        self.assertEqual(summary["root_canonical_pages"][0]["url"], SERVICE_URL)
        self.assertEqual(summary["root_canonical_pages"][0]["canonical"], ROOT_URL)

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
        self.assertIn("supported_observation", findings_text)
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
        self.assertNotIn("api.openai.com", json.dumps(mission).lower())

    def test_forge_can_compare_a_selected_owned_capture(self):
        project = self.create_project()
        self.configure_nvidia("test-placeholder")
        self.seed_scan(project)
        mission = self.poll_mission(self.create_mission(project, "page-forge").json["id"])
        source = next(item for item in mission["sources"] if item["kind"] == "owned" and not item["id"].endswith(":summary"))
        route = f"/api/missions/{mission['id']}/forge"
        payload = {"source_id": source["id"], "candidate": "Review the call margin for this campaign."}
        invalid = self.server.post(route, {**payload, "source_id": "missing"})
        self.assertEqual(invalid.status, 400)
        result = self.server.post(route, payload)
        self.assertEqual(result.status, 200, result.body)
        self.assertEqual(result.json["forge"]["conditions"]["target_source_id"], source["id"])

    def test_nvidia_export_and_forge_use_frozen_sources_without_secret_leakage(self):
        project = self.create_project()
        self.configure_nvidia("test-placeholder")
        self.seed_scan(project)
        response = self.create_mission(project, "export-forge")
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        mission = self.poll_mission(response.json["id"])
        ambiguous = next(item for item in mission["findings"] if len(item.get("affected_urls", [])) > 1)
        refused = self.server.post(f"/api/missions/{mission['id']}/forge", {"finding_id": ambiguous["id"], "candidate": "Candidate"})
        self.assertEqual(refused.status, 400)
        self.assertIn("owned target", refused.json["error"])
        self.assertEqual(self.provider.fixed_evidence_calls, [])
        finding = next(item for item in mission["findings"] if len(item.get("affected_urls", [])) == 1)
        finding_id = finding["id"]
        forge = self.server.post(f"/api/missions/{mission['id']}/forge", {"finding_id": finding_id, "candidate": "Update the raw title and canonical exactly as supported by the saved evidence."})
        self.assertEqual(forge.status, 200, forge.body.decode("utf-8"))
        exported = self.server.get(f"/api/missions/{mission['id']}/export?format=json")
        exported_text = exported.body.decode("utf-8")

        self.assertEqual(exported.status, 200)
        self.assertIn('"mode": "nvidia"', exported_text)
        self.assertIn("nvidia", exported_text.lower())
        self.assertIn("captured-source-api", exported_text)
        self.assertIn("forge", exported_text.lower())
        self.assertIn("supported_observation", exported_text)
        self.assertEqual(exported.json["forge"]["conditions"]["target_url"], finding["affected_urls"][0])
        self.assertEqual(exported.json["forge"]["result_status"], "inconclusive")
        self.assertNotIn("test-placeholder", exported_text)
        markdown = self.server.get(f"/api/missions/{mission['id']}/export?format=markdown")
        self.assertEqual(markdown.status, 200)
        report_text = markdown.body.decode("utf-8")
        self.assertIn("Claims status: unchecked model draft", report_text)
        self.assertIn("Withheld proposals:", report_text)
        self.assertIn("Impact status: unmeasured", report_text)
        self.assertIn("Search impact requires separate measurement", report_text)
        self.assertNotIn("test-placeholder", report_text)
        self.assertEqual(len(self.provider.fixed_evidence_calls), 2)
        self.assertIn(mission["sources"][0]["text"][:80], self.provider.fixed_evidence_calls[0]["evidence"])


if __name__ == "__main__":
    unittest.main()
