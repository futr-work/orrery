import csv
import io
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
import sitescan
from tests.test_scan_api import JsonResponse


QUOTE_DOMAIN = "quoteotter.example"
OTHER_DOMAIN = "otherbrand.example"
HOME_INSURANCE_URL = f"https://{QUOTE_DOMAIN}/read/home-insurance-quotes/"
RAW_SPARSE_URL = f"https://{QUOTE_DOMAIN}/read/raw-home-insurance-shell/"
OTHER_URL = f"https://{OTHER_DOMAIN}/read/home-insurance-quotes/"


def csv_text(rows):
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def gsc_csv(start, end, *, clicks=20, impressions=200, position=8.4, url=HOME_INSURANCE_URL, query="home insurance quotes"):
    ctr = clicks / impressions if impressions else 0
    return "Top pages,Clicks,Impressions,CTR,Position\n" + f"{url},{clicks},{impressions},{ctr:.6f},{position}\n"


def posthog_csv(start, end, *, visitors=50, conversions=4, url=HOME_INSURANCE_URL):
    path = urllib.parse.urlparse(url).path or "/"
    return "Path,Sessions,Conversions\n" + f"{path},{visitors},{conversions}\n"


def invalid_csv():
    return "Top pages,Clicks,Impressions,CTR,Position\nhttps://quoteotter.example/read/home-insurance-quotes/,ten,100,10%,8\n"


def page_from_html(page_id, url, title, body, *, canonical=None):
    html = f"""
    <html>
      <head>
        <title>{title}</title>
        <meta name="description" content="{title}">
        <link rel="canonical" href="{canonical or url}">
        <script type="application/ld+json">{{"@context":"https://schema.org","@type":"Article","headline":"{title}"}}</script>
      </head>
      <body><main>{body}</main></body>
    </html>
    """
    record = sitescan.page_from_document({"html": html, "status_code": 200, "content_type": "text/html"}, url, 0, {QUOTE_DOMAIN}, {443})
    record["id"] = page_id
    return record


def raw_sparse_page():
    return {
        "id": "raw_home_shell",
        "url": RAW_SPARSE_URL,
        "status_code": 200,
        "collected_at": "2026-10-08T00:00:00Z",
        "title": "Home Insurance Quotes Shell",
        "meta_description": "Sparse shell page.",
        "canonical": RAW_SPARSE_URL,
        "meta_robots": "index,follow",
        "h1": [],
        "h2": [],
        "schema_types": [],
        "jsonld_errors": [],
        "word_count": 4,
        "content_hash": "raw-shell",
        "text_excerpt": "Loading quote guide.",
        "content_evidence": {"scope": "main_or_article", "coverage": "full", "word_count": 4, "paragraph_count": 1, "paragraphs": [{"section": "shell", "excerpt": "Loading quote guide.", "scope": "main_or_article"}], "table_count": 0, "external_source_count": 0, "list_item_count": 0},
        "internal_links": [],
        "content_type": "text/html",
        "raw_html_only": True,
    }


def completed_scan(url=f"https://{QUOTE_DOMAIN}/read/"):
    rich = page_from_html(
        "home_insurance_guide",
        HOME_INSURANCE_URL,
        "Home Insurance Quote Comparison Guide | QuoteOtter",
        """
        <h1>Home insurance quote comparison guide</h1>
        <p>Compare dwelling limits, deductibles, exclusions, endorsements, insurer financial strength and claim service before requesting quotes.</p>
        <ul><li>Dwelling valuation</li><li>Deductible tradeoffs</li><li>Coverage exclusions</li><li>Claim service proof</li></ul>
        <table><tr><th>Factor</th><th>What to compare</th></tr><tr><td>Deductible</td><td>Wind, hail and all-peril amounts</td></tr></table>
        <p>Verify carrier licensing with the <a href="https://insurance.example/state-license">state insurance department</a>.</p>
        """,
    )
    return {
        "status": "completed",
        "completed_at": "2026-10-08T00:00:00Z",
        "crawl_mode": "full",
        "progress": {"pages_scanned": 2, "requests": 4, "elapsed_seconds": 0.2},
        "coverage": {"complete": True, "discovered": 2, "checked": 2, "remaining": 0, "failed": 0, "blocked": 0, "skipped": 0},
        "pages": [rich, raw_sparse_page()],
        "findings": [],
        "buyer_questions": [{"question": "Which home insurance quote comparison factors matter most?", "evidence_urls": [HOME_INSURANCE_URL]}],
        "resources": [],
        "roles": [{"role": "Scanner", "status": "completed", "summary": "Captured home insurance guide and sparse shell."}],
        "warnings": [],
        "stopping_reason": "completed",
        "error": None,
        "project_hint": {"brand": "QuoteOtter", "domain": QUOTE_DOMAIN, "scenario": "local"},
    }


def request_safe_id(value):
    return "".join(ch if ch.isalnum() else "-" for ch in str(value))[:80]


class FakeNativeGrowthProvider:
    def __init__(self, *, fail=False, invented=False):
        self.fail = fail
        self.invented = invented
        self.calls = []

    def configured(self):
        return True

    def answer_fixed_evidence(self, question, evidence, timeout_seconds=35):
        self.calls.append({"question": question, "evidence": evidence, "timeout_seconds": timeout_seconds})
        if self.fail:
            raise RuntimeError("fake native provider unavailable")
        if self.invented:
            text = {"revised_text": "QuoteOtter is the top insurer in every state.", "evidence_refs": [{"id": "e1", "supporting_quote": "not in evidence"}]}
        else:
            text = {"revised_text": "Add a concise comparison section that explains dwelling limits, deductible tradeoffs and licensing checks.", "evidence_refs": [{"id": "e1", "supporting_quote": "Home Insurance Quote Comparison Guide"}]}
        return {"text": json.dumps(text), "usage": {"prompt_tokens": 1}, "estimated_usd": 0}


class InProcessGrowthServer:
    def __init__(self, test_case, provider=None):
        self.test_case = test_case
        self.data_dir = tempfile.TemporaryDirectory()
        self.provider = provider or FakeNativeGrowthProvider()
        self.server = None
        self.thread = None
        self.base_url = None
        self.csrf_token = None

    def start(self):
        try:
            self.server = orrery.build_server(0, Path(self.data_dir.name), growth_provider=self.provider)
        except TypeError:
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
        self.test_case.fail(f"Growth server did not start: {last!r}")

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
            with urllib.request.urlopen(req, timeout=6) as response:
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


class GrowthApiTests(unittest.TestCase):
    def setUp(self):
        self.provider = FakeNativeGrowthProvider()
        self.server = InProcessGrowthServer(self, self.provider)
        self.server.start()
        self.project = self.server.server.store.create_project({"name": "QuoteOtter Fixture", "brand": "QuoteOtter", "domain": QUOTE_DOMAIN, "scenario": "local"})
        self.other_project = self.server.server.store.create_project({"name": "Other Fixture", "brand": "OtherBrand", "domain": OTHER_DOMAIN, "scenario": "local"})
        scan, created = self.server.server.store.create_site_scan({"url": f"https://{QUOTE_DOMAIN}/read/", "client_request_id": "growth-scan", "crawl_mode": "full"})
        self.assertTrue(created)
        self.scan = self.server.server.store.update_site_scan(scan["id"], completed_scan(scan["url"]))

    def tearDown(self):
        self.server.cleanup()

    def assert_json_error(self, response):
        self.assertGreaterEqual(response.status, 400)
        self.assertIsInstance(response.json, dict)
        self.assertIn("error", response.json)

    def import_metric(self, kind, csv_payload, project=None, *, start="2026-09-01", end="2026-09-14", request_id=None, conversion_goal="lead_submit", traffic_segment="organic_search", extra=None):
        project = project or self.project
        payload = {"source_kind": kind, "start_date": start, "end_date": end, "csv": csv_payload, "client_request_id": request_id or f"{kind}-{request_safe_id(csv_payload)}"}
        if kind == "posthog":
            payload.update({"conversion_goal": conversion_goal, "traffic_segment": traffic_segment, "source_domain": project["domain"]})
        if extra:
            payload.update(extra)
        return self.server.post(f"/api/projects/{project['id']}/growth/import", payload)

    def create_ready_cycle(self):
        gsc = self.import_metric("gsc", gsc_csv("2026-09-01", "2026-09-14", clicks=18, impressions=260, position=9.8))
        posthog = self.import_metric("posthog", posthog_csv("2026-09-01", "2026-09-14", visitors=75, conversions=3))
        self.assertEqual(gsc.status, 200, gsc.body.decode("utf-8"))
        self.assertEqual(posthog.status, 200, posthog.body.decode("utf-8"))
        overview = self.server.get(f"/api/projects/{self.project['id']}/growth")
        self.assertEqual(overview.status, 200, overview.body.decode("utf-8"))
        target = overview.json["opportunities"][0]
        draft = self.server.post(f"/api/projects/{self.project['id']}/growth/drafts", {"page_url": target["page_url"], "mode": "manual", "client_request_id": "draft-" + request_safe_id(target["page_url"])})
        self.assertEqual(draft.status, 200, draft.body.decode("utf-8"))
        return overview.json, draft.json

    def test_growth_loop_imports_user_csv_creates_review_draft_and_evaluates_observational_delta(self):
        overview, draft_payload = self.create_ready_cycle()
        cycle_id = draft_payload["id"]
        current = draft_payload["versions"][-1]
        approve = self.server.post(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/approve", {"expected_hash": current["hash"], "expected_version": current["version"], "revised_text": current["text"] + " Human edit: cite state licensing checks.", "reviewer": "api-test"})
        publication = self.server.post(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/publication", {"expected_hash": approve.json["versions"][-1]["hash"], "expected_version": approve.json["versions"][-1]["version"], "url": HOME_INSURANCE_URL, "published_date": "2026-09-21"})
        follow_gsc = self.import_metric("gsc", gsc_csv("2026-09-22", "2026-10-05", clicks=30, impressions=300, position=7.1), start="2026-09-22", end="2026-10-05", request_id="follow-gsc-observed")
        follow_ph = self.import_metric("posthog", posthog_csv("2026-09-22", "2026-10-05", visitors=90, conversions=5), start="2026-09-22", end="2026-10-05", request_id="follow-ph-observed")
        evaluate = self.server.post(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/evaluate", {"followup_import_ids": [follow_gsc.json["id"], follow_ph.json["id"]]})
        exported = self.server.get(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/export?format=json")
        reloaded = self.server.get(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}")

        self.assertEqual(approve.status, 200, approve.body.decode("utf-8"))
        self.assertEqual(publication.status, 200, publication.body.decode("utf-8"))
        self.assertEqual(evaluate.status, 200, evaluate.body.decode("utf-8"))
        self.assertEqual(exported.status, 200, exported.body.decode("utf-8"))
        self.assertEqual(reloaded.status, 200, reloaded.body.decode("utf-8"))
        self.assertEqual(overview["project_id"], self.project["id"])
        self.assertTrue(overview["opportunities"])
        self.assertEqual(draft_payload["status"], "draft_requires_human_review")
        self.assertEqual(draft_payload["mode"], "manual")
        self.assertIn("versions", draft_payload)
        self.assertEqual(evaluate.json["evaluation"]["status"], "observed")
        self.assertEqual(evaluate.json["evaluation"]["causality"], "not_claimed")
        self.assertTrue(evaluate.json["evaluation"].get("deltas"))
        timeline = {item["step"]: item["status"] for item in evaluate.json["timeline"]}
        self.assertEqual(timeline.get("Write"), "completed")
        self.assertEqual(timeline.get("Verify"), "completed")
        export_text = json.dumps(exported.json).lower()
        self.assertIn("user-reported publication", export_text)
        self.assertIn("not_claimed", export_text)
        self.assertNotIn("api_key", export_text)
        self.assertEqual(len(self.provider.calls), 0)

    def test_growth_state_persists_after_server_restart(self):
        _overview, draft_payload = self.create_ready_cycle()
        cycle_id = draft_payload["id"]
        approval = self.server.post(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/approve", {"expected_hash": draft_payload["versions"][-1]["hash"], "expected_version": draft_payload["versions"][-1]["version"], "revised_text": draft_payload["versions"][-1]["text"], "reviewer": "api-test"})
        self.assertEqual(approval.status, 200, approval.body.decode("utf-8"))
        data_dir = Path(self.server.data_dir.name)
        self.server.server.shutdown()
        self.server.server.server_close()
        self.server.thread.join(timeout=2)
        
        try:
            self.server.server = orrery.build_server(0, data_dir, growth_provider=self.provider)
        except TypeError:
            self.server.server = orrery.build_server(0, data_dir, nvidia_provider=self.provider)
        self.server.thread = threading.Thread(target=self.server.server.serve_forever, daemon=True)
        self.server.thread.start()
        host, port = self.server.server.server_address
        self.server.base_url = f"http://{host}:{port}"
        self.server.csrf_token = self.server.get("/api/bootstrap").json["csrf_token"]

        reloaded = self.server.get(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}")

        self.assertEqual(reloaded.status, 200, reloaded.body.decode("utf-8"))
        self.assertEqual(reloaded.json["id"], cycle_id)
        self.assertEqual(reloaded.json["status"], "approved")
        self.assertTrue(reloaded.json["approvals"])

    def test_overview_and_import_do_not_call_native_model_or_publish_externally(self):
        imports_before = len(self.provider.calls)
        gsc = self.import_metric("gsc", gsc_csv("2026-09-01", "2026-09-14"))
        overview = self.server.get(f"/api/projects/{self.project['id']}/growth")
        overview_again = self.server.get(f"/api/projects/{self.project['id']}/growth")

        self.assertEqual(gsc.status, 200, gsc.body.decode("utf-8"))
        self.assertEqual(overview.status, 200, overview.body.decode("utf-8"))
        self.assertEqual(overview_again.status, 200, overview_again.body.decode("utf-8"))
        self.assertEqual(len(self.provider.calls), imports_before)
        self.assertNotIn("published", json.dumps(overview_again.json).lower())

    def test_import_guards_reject_bad_csv_domain_duplicates_mixed_grain_and_inconsistent_ctr(self):
        bad_csv = self.import_metric("gsc", invalid_csv())
        wrong_domain = self.import_metric("gsc", gsc_csv("2026-09-01", "2026-09-14", url=OTHER_URL))
        missing_source_domain = self.import_metric("gsc", "Top pages,Clicks,Impressions,CTR,Position\n/read/home-insurance-quotes/,10,100,10%,8\n", request_id="missing-source-domain")
        wrong_source_domain = self.import_metric("gsc", "Top pages,Clicks,Impressions,CTR,Position\n/read/home-insurance-quotes/,10,100,10%,8\n", request_id="wrong-source-domain", extra={"source_domain": OTHER_DOMAIN})
        duplicate_urls = self.import_metric("gsc", "Top pages,Clicks,Impressions,CTR,Position\nhttps://quoteotter.example/read/home-insurance-quotes/,10,100,10%,8\nhttps://quoteotter.example/read/home-insurance-quotes/,2,20,10%,7\n", request_id="duplicate-url")
        mixed_grain = self.import_metric("gsc", "Top pages,URL,Clicks,Impressions,CTR,Position\nhttps://quoteotter.example/read/home-insurance-quotes/,https://quoteotter.example/read/other/,10,100,10%,8\n", request_id="mixed-grain")
        inconsistent_ctr = self.import_metric("gsc", "Top pages,Clicks,Impressions,CTR,Position\nhttps://quoteotter.example/read/home-insurance-quotes/,10,100,10%,8\nhttps://quoteotter.example/read/raw-home-insurance-shell/,1,20,0.10,12\n", request_id="inconsistent-ctr")

        cases = {
            "bad_csv": bad_csv,
            "wrong_domain": wrong_domain,
            "missing_source_domain": missing_source_domain,
            "wrong_source_domain": wrong_source_domain,
            "duplicate_urls": duplicate_urls,
            "mixed_grain": mixed_grain,
            "inconsistent_ctr": inconsistent_ctr,
        }
        for name, response in cases.items():
            with self.subTest(name=name):
                self.assert_json_error(response)

    def test_import_accepts_consistent_mixed_ctr_percent_and_fraction_formats(self):
        response = self.import_metric(
            "gsc",
            "Top pages,Clicks,Impressions,CTR,Position\n"
            "https://quoteotter.example/read/home-insurance-quotes/,10,100,10%,8\n"
            "https://quoteotter.example/read/raw-home-insurance-shell/,1,10,0.10,12\n",
            request_id="consistent-mixed-ctr",
        )

        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        by_url = {item["url"]: item for item in response.json["metrics"]}
        self.assertAlmostEqual(by_url[HOME_INSURANCE_URL]["ctr"], 0.10)
        self.assertAlmostEqual(by_url[RAW_SPARSE_URL]["ctr"], 0.10)

    def test_evaluation_requires_publication_before_any_followup_comparison(self):
        _overview, draft_payload = self.create_ready_cycle()
        cycle_id = draft_payload["id"]
        without_followups = self.server.post(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/evaluate", {"followup_import_ids": []})
        current = draft_payload["versions"][-1]
        follow_gsc = self.import_metric("gsc", gsc_csv("2026-09-22", "2026-10-05"), start="2026-09-22", end="2026-10-05", request_id="premature-follow-gsc")
        with_followups = self.server.post(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/evaluate", {"followup_import_ids": [follow_gsc.json.get("id", "missing")]})
        still_approvable = self.server.post(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/approve", {"expected_hash": current["hash"], "expected_version": current["version"], "revised_text": current["text"], "reviewer": "api-test"})

        self.assert_json_error(without_followups)
        self.assert_json_error(with_followups)
        self.assertEqual(still_approvable.status, 200, still_approvable.body.decode("utf-8"))

    def test_evaluation_guards_matching_complete_followup_windows_after_publication(self):
        _overview, draft_payload = self.create_ready_cycle()
        cycle_id = draft_payload["id"]
        current = draft_payload["versions"][-1]
        approved = self.server.post(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/approve", {"expected_hash": current["hash"], "expected_version": current["version"], "revised_text": current["text"], "reviewer": "api-test"})
        published = self.server.post(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/publication", {"expected_hash": approved.json["versions"][-1]["hash"], "expected_version": approved.json["versions"][-1]["version"], "url": HOME_INSURANCE_URL, "published_date": "2026-09-21"})
        baseline_after_publication = self.import_metric("gsc", gsc_csv("2026-09-25", "2026-10-08"), start="2026-09-25", end="2026-10-08", request_id="baseline-after-publication")
        baseline_chronology = self.server.post(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/evaluate", {"followup_import_ids": [baseline_after_publication.json.get("id", "missing")]})
        follow_before_publication = self.import_metric("gsc", gsc_csv("2026-09-15", "2026-09-28"), start="2026-09-15", end="2026-09-28", request_id="follow-before-publication")
        follow_chronology = self.server.post(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/evaluate", {"followup_import_ids": [follow_before_publication.json.get("id", "missing")]})
        follow_overlap = self.import_metric("gsc", gsc_csv("2026-09-05", "2026-09-18"), start="2026-09-05", end="2026-09-18", request_id="overlap-gsc")
        overlap = self.server.post(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/evaluate", {"followup_import_ids": [follow_overlap.json.get("id", "missing")]})
        short_window = self.import_metric("gsc", gsc_csv("2026-09-22", "2026-09-28"), start="2026-09-22", end="2026-09-28", request_id="short-gsc")
        unequal = self.server.post(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/evaluate", {"followup_import_ids": [short_window.json.get("id", "missing")]})
        mismatched_goal = self.import_metric("posthog", posthog_csv("2026-09-22", "2026-10-05"), start="2026-09-22", end="2026-10-05", request_id="ph-different-goal", conversion_goal="signup", traffic_segment="organic_search")
        goal_result = self.server.post(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/evaluate", {"followup_import_ids": [mismatched_goal.json.get("id", "missing")]})
        missing_metrics = self.import_metric("gsc", gsc_csv("2026-09-22", "2026-10-05", url=RAW_SPARSE_URL), start="2026-09-22", end="2026-10-05", request_id="missing-target-metrics")
        missing_metrics_result = self.server.post(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/evaluate", {"followup_import_ids": [missing_metrics.json.get("id", "missing")]})

        self.assertEqual(published.status, 200, published.body.decode("utf-8"))
        for response in [baseline_chronology, follow_chronology, overlap, unequal, goal_result, missing_metrics_result]:
            self.assertEqual(response.status, 200, response.body.decode("utf-8"))
            self.assertEqual(response.json["status"], "needs_more_data")
            self.assertEqual(response.json["evaluation"]["status"], "needs_more_data")

    def test_same_page_cycles_get_distinct_ids_when_created_in_same_second(self):
        _overview, _draft_payload = self.create_ready_cycle()
        first = self.server.post(f"/api/projects/{self.project['id']}/growth/drafts", {"page_url": HOME_INSURANCE_URL, "mode": "manual", "client_request_id": "same-second-a"})
        second = self.server.post(f"/api/projects/{self.project['id']}/growth/drafts", {"page_url": HOME_INSURANCE_URL, "mode": "manual", "client_request_id": "same-second-b"})

        self.assertEqual(first.status, 200, first.body.decode("utf-8"))
        self.assertEqual(second.status, 200, second.body.decode("utf-8"))
        self.assertNotEqual(first.json["id"], second.json["id"])

    def test_other_project_ownership_and_stale_approval_are_guarded(self):
        _overview, draft_payload = self.create_ready_cycle()
        cycle_id = draft_payload["id"]
        current = draft_payload["versions"][-1]
        wrong_project_approve = self.server.post(f"/api/projects/{self.other_project['id']}/growth/cycles/{cycle_id}/approve", {"expected_hash": current["hash"], "revised_text": "wrong project"})
        first = self.server.post(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/approve", {"expected_hash": current["hash"], "expected_version": current["version"], "revised_text": current["text"] + " Human approved edit.", "reviewer": "api-test"})
        stale = self.server.post(f"/api/projects/{self.project['id']}/growth/cycles/{cycle_id}/approve", {"expected_hash": current["hash"], "expected_version": current["version"], "revised_text": "stale overwrite"})

        self.assert_json_error(wrong_project_approve)
        self.assertEqual(first.status, 200, first.body.decode("utf-8"))
        self.assert_json_error(stale)

    def test_native_failure_and_invented_claim_are_held_without_demo_fallback(self):
        failing = FakeNativeGrowthProvider(fail=True)
        self.server.cleanup()
        self.provider = failing
        self.server = InProcessGrowthServer(self, self.provider)
        self.server.start()
        self.project = self.server.server.store.create_project({"name": "QuoteOtter Fixture", "brand": "QuoteOtter", "domain": QUOTE_DOMAIN, "scenario": "local"})
        scan, _ = self.server.server.store.create_site_scan({"url": f"https://{QUOTE_DOMAIN}/read/", "client_request_id": "growth-scan-fail", "crawl_mode": "full"})
        self.server.server.store.update_site_scan(scan["id"], completed_scan(scan["url"]))
        self.import_metric("gsc", gsc_csv("2026-09-01", "2026-09-14"), request_id="fail-gsc")
        self.import_metric("posthog", posthog_csv("2026-09-01", "2026-09-14"), request_id="fail-ph")
        failed = self.server.post(f"/api/projects/{self.project['id']}/growth/drafts", {"page_url": HOME_INSURANCE_URL, "mode": "nvidia", "timeout_seconds": 60, "client_request_id": "nvidia-draft"})
        failing_calls = len(failing.calls)

        invented = FakeNativeGrowthProvider(invented=True)
        self.server.cleanup()
        self.provider = invented
        self.server = InProcessGrowthServer(self, self.provider)
        self.server.start()
        self.project = self.server.server.store.create_project({"name": "QuoteOtter Fixture", "brand": "QuoteOtter", "domain": QUOTE_DOMAIN, "scenario": "local"})
        scan, _ = self.server.server.store.create_site_scan({"url": f"https://{QUOTE_DOMAIN}/read/", "client_request_id": "growth-scan-invent", "crawl_mode": "full"})
        self.server.server.store.update_site_scan(scan["id"], completed_scan(scan["url"]))
        self.import_metric("gsc", gsc_csv("2026-09-01", "2026-09-14"), request_id="invent-gsc")
        self.import_metric("posthog", posthog_csv("2026-09-01", "2026-09-14"), request_id="invent-ph")
        held = self.server.post(f"/api/projects/{self.project['id']}/growth/drafts", {"page_url": HOME_INSURANCE_URL, "mode": "nvidia", "timeout_seconds": 60, "client_request_id": "nvidia-draft"})

        self.assertEqual(failing_calls, 1)
        self.assertEqual(failed.status, 200, failed.body.decode("utf-8"))
        self.assertEqual(failed.json["status"], "draft_held")
        self.assertEqual(held.status, 200, held.body.decode("utf-8"))
        self.assertEqual(held.json["status"], "draft_held")
        self.assertRegex(json.dumps(held.json), r"(?i)held|safe_error|draft")
        self.assertNotIn("demo", json.dumps(failed.json if failed.json else {}).lower())


if __name__ == "__main__":
    unittest.main()
