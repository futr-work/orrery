import json
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path

import orrery
import sitescan

from tests.test_growth_api import (
    FakeNativeGrowthProvider,
    HOME_INSURANCE_URL,
    InProcessGrowthServer,
    QUOTE_DOMAIN,
    gsc_csv,
    posthog_csv,
)
from tests.test_scan_api import InProcessOrreryServer


RAW_SPARSE_URL = f"https://{QUOTE_DOMAIN}/read/raw-home-insurance-shell/"
PRODUCT_URL = f"https://{QUOTE_DOMAIN}/home-insurance-quotes/"
OTHER_DOMAIN = "noscan.example"


def page_from_html(page_id, url, title, body, *, canonical=None, meta=None):
    html = f"""
    <html>
      <head>
        <title>{title}</title>
        <meta name="description" content="{meta or title}">
        <link rel="canonical" href="{canonical or url}">
        <script type="application/ld+json">{{"@context":"https://schema.org","@type":"Article","headline":"{title}"}}</script>
      </head>
      <body><main>{body}</main></body>
    </html>
    """
    record = sitescan.page_from_document({"html": html, "status_code": 200, "content_type": "text/html"}, url, 0, {QUOTE_DOMAIN}, {443})
    record["id"] = page_id
    return record


def backlinko_saved_scan(url=f"https://{QUOTE_DOMAIN}/"):
    product = page_from_html(
        "home_insurance_product",
        PRODUCT_URL,
        "Home Insurance Quotes | QuoteOtter",
        """
        <h1>Home Insurance Quotes</h1>
        <p>QuoteOtter helps homeowners compare coverage, deductibles, exclusions and carrier options before requesting quotes.</p>
        <p>Buyers should verify state licensing and carrier financial strength before choosing a policy.</p>
        <ul><li>Dwelling coverage</li><li>Deductible tradeoffs</li><li>Exclusion review</li></ul>
        <p>Check insurance department licensing at <a href="https://insurance.example/state-license">state licensing records</a>.</p>
        """,
        meta="Compare home insurance quote options before requesting quotes.",
    )
    guide = page_from_html(
        "home_insurance_guide",
        HOME_INSURANCE_URL,
        "Home Insurance Quote Comparison Guide | QuoteOtter",
        """
        <h1>Home insurance quote comparison guide</h1>
        <p>Compare dwelling limits, deductibles, exclusions, endorsements, insurer financial strength and claim service before requesting quotes.</p>
        <table><tr><th>Factor</th><th>What to compare</th></tr><tr><td>Deductible</td><td>Wind, hail and all-peril amounts</td></tr></table>
        <p>Verify carrier licensing with the <a href="https://insurance.example/state-license">state insurance department</a>.</p>
        """,
        meta="Compare home insurance quotes with evidence.",
    )
    raw_sparse = {
        "id": "raw_home_shell",
        "url": RAW_SPARSE_URL,
        "status_code": 200,
        "collected_at": "2026-10-10T00:00:00Z",
        "title": "Home Insurance Quotes | QuoteOtter",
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
        "content_evidence": {
            "scope": "main_or_article",
            "coverage": "partial",
            "word_count": 4,
            "paragraph_count": 1,
            "paragraphs": [{"section": "shell", "excerpt": "Loading quote guide.", "scope": "main_or_article"}],
            "table_count": 0,
            "external_source_count": 0,
            "list_item_count": 0,
        },
        "internal_links": [],
        "content_type": "text/html",
        "raw_html_only": True,
    }
    return {
        "status": "completed",
        "completed_at": "2026-10-10T00:00:00Z",
        "crawl_mode": "full",
        "progress": {"pages_scanned": 3, "requests": 5, "elapsed_seconds": 0.3},
        "coverage": {"complete": True, "discovered": 3, "checked": 3, "remaining": 0, "failed": 0, "blocked": 0, "skipped": 0},
        "pages": [product, guide, raw_sparse],
        "findings": [
            {
                "id": "raw_sparse_content",
                "category": "content",
                "title": "Raw HTML has only a loading shell",
                "severity": "high",
                "status": "verified_observation",
                "summary": "The captured raw HTML exposes only a short loading message for a quote guide.",
                "evidence": [{"page_id": "raw_home_shell", "url": RAW_SPARSE_URL, "field": "text_excerpt", "observed": "Loading quote guide."}],
                "proposed_action": "Expose the meaningful answer passage and comparison criteria in crawlable HTML before relying on AI-answer or SEO claims.",
                "verification_plan": "Re-scan the same URL and confirm body evidence, headings, source links and buyer questions are visible in raw HTML.",
                "impact_status": "unmeasured",
            }
        ],
        "buyer_questions": [{"question": "Which home insurance quote factors should homeowners compare before requesting quotes?", "evidence_urls": [HOME_INSURANCE_URL]}],
        "resources": [{"type": "sitemap", "url": f"https://{QUOTE_DOMAIN}/sitemap.xml", "status": "http_200"}],
        "roles": [{"role": "Scanner", "status": "completed", "summary": "Captured product, guide and sparse shell pages."}],
        "warnings": [],
        "stopping_reason": "completed",
        "error": None,
        "project_hint": {"brand": "QuoteOtter", "domain": QUOTE_DOMAIN, "scenario": "local"},
    }


def seed_backlinko_fixture(store):
    quote = store.create_project({"name": "QuoteOtter Fixture", "brand": "QuoteOtter", "domain": QUOTE_DOMAIN, "scenario": "local"})
    other = store.create_project({"name": "No Scan Fixture", "brand": "NoScan", "domain": OTHER_DOMAIN, "scenario": "local"})
    scan, _ = store.create_site_scan({"url": f"https://{QUOTE_DOMAIN}/", "client_request_id": "backlinko-saved-scan", "crawl_mode": "full"})
    stored_scan = store.update_site_scan(scan["id"], backlinko_saved_scan(scan["url"]))
    return {"quote_project_id": quote["id"], "other_project_id": other["id"], "scan_id": stored_scan["id"]}


class NumericClaimProvider(FakeNativeGrowthProvider):
    def answer_fixed_evidence(self, question, evidence, timeout_seconds=35):
        self.calls.append({"question": question, "evidence": evidence, "timeout_seconds": timeout_seconds})
        return {
            "text": json.dumps(
                {
                    "revised_text": "QuoteOtter helps homeowners save 47% on every policy by choosing our recommended carrier.",
                    "evidence_refs": [{"id": "e1", "supporting_quote": "Home Insurance Quotes"}],
                }
            ),
            "usage": {"prompt_tokens": 1},
            "estimated_usd": 0,
        }


class KnowledgeApiTests(unittest.TestCase):
    def setUp(self):
        self.server = InProcessOrreryServer(self)
        self.server.start()
        self.seed = seed_backlinko_fixture(self.server.server.store)

    def tearDown(self):
        self.server.cleanup()

    def test_knowledge_endpoint_returns_reviewed_backlinko_principles(self):
        response = self.server.get("/api/knowledge")

        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        payload = response.json
        self.assertEqual(payload["status"], "active")
        self.assertEqual(payload["reviewed_sources"], 21)
        self.assertRegex(payload["version"], r"\d{4}-\d{2}-\d{2}|[0-9a-f]{8,}")
        self.assertEqual(len(payload["principles"]), 21)
        first = payload["principles"][0]
        self.assertTrue({"id", "area", "title", "principle", "source_url", "acceptance_criteria", "caveats"}.issubset(first))
        self.assertRegex(first["source_url"], r"^https://backlinko\.com/")
        self.assertGreaterEqual(len(first["acceptance_criteria"]), 1)
        self.assertNotIn("full_article_text", json.dumps(payload).lower())

    def test_no_scan_recommendations_do_not_invent_backlinko_findings(self):
        response = self.server.get(f"/api/projects/{self.seed['other_project_id']}/recommendations")

        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        payload = response.json
        self.assertEqual(payload["status"], "scan_needed")
        self.assertEqual(payload["actions"], [])
        self.assertEqual(payload["investigations"], [])
        self.assertEqual(payload.get("page_reviews", []), [])
        self.assertEqual(payload.get("knowledge", {}).get("status"), "active")

    def test_saved_scan_recommendations_are_source_linked_to_backlinko_principles(self):
        response = self.server.get(f"/api/projects/{self.seed['quote_project_id']}/recommendations")

        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        payload = response.json
        self.assertEqual(payload["status"], "ready")
        self.assertEqual(payload["knowledge"]["status"], "active")
        self.assertEqual(payload["knowledge"]["reviewed_sources"], 21)
        self.assertGreaterEqual(len(payload["actions"]), 1)
        self.assertGreaterEqual(len(payload["investigations"]), 1)
        first_action = payload["actions"][0]
        first_investigation = payload["investigations"][0]
        for item in (first_action, first_investigation):
            with self.subTest(item=item.get("id")):
                self.assertTrue(item.get("principles"), json.dumps(item, indent=2))
                self.assertRegex(item["principles"][0]["id"], r"^(TECH|AEO|CONTENT)-\d{2}$")
                self.assertRegex(item["principles"][0]["source_url"], r"^https://backlinko\.com/")
                self.assertIn("source_url", item["principles"][0])
                self.assertTrue(item.get("evidence"), json.dumps(item, indent=2))
        self.assertIn(RAW_SPARSE_URL, json.dumps(payload))
        self.assertRegex(json.dumps(payload), r"(?i)crawlable|raw html|answer passage|comparison")

    def test_page_reviews_separate_completeness_adequacy_intent_and_questions(self):
        response = self.server.get(f"/api/projects/{self.seed['quote_project_id']}/recommendations")

        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        reviews = response.json.get("page_reviews", [])
        self.assertTrue(reviews, response.body.decode("utf-8"))
        by_url = {item["url"]: item for item in reviews}
        review = by_url[RAW_SPARSE_URL]
        self.assertIn("evidence_completeness", review)
        self.assertIn("evidence_adequacy", review)
        self.assertNotEqual(review["evidence_completeness"], review["evidence_adequacy"])
        self.assertRegex(review["evidence_completeness"]["status"], r"sampled|unknown|complete_raw_samples")
        self.assertRegex(review["evidence_adequacy"]["status"], r"limited|sufficient_for_structural_review")
        self.assertRegex(review["intent"]["label"], r"(?i)home insurance|quote|compare|comparison")
        self.assertIn("questions", review)
        self.assertRegex(review["principles"][0]["source_url"], r"^https://backlinko\.com/")


class KnowledgeGrowthCycleTests(unittest.TestCase):
    def setUp(self):
        self.provider = FakeNativeGrowthProvider()
        self.server = InProcessGrowthServer(self, self.provider)
        self.server.start()
        self.project = self.server.server.store.create_project({"name": "QuoteOtter Fixture", "brand": "QuoteOtter", "domain": QUOTE_DOMAIN, "scenario": "local"})
        scan, created = self.server.server.store.create_site_scan({"url": f"https://{QUOTE_DOMAIN}/", "client_request_id": "backlinko-growth-scan", "crawl_mode": "full"})
        self.assertTrue(created)
        self.scan = self.server.server.store.update_site_scan(scan["id"], backlinko_saved_scan(scan["url"]))

    def tearDown(self):
        self.server.cleanup()

    def import_metric(self, kind, csv_payload, *, start="2026-09-01", end="2026-09-14", request_id=None):
        payload = {"source_kind": kind, "start_date": start, "end_date": end, "csv": csv_payload, "source_domain": QUOTE_DOMAIN, "client_request_id": request_id or f"{kind}-{start}"}
        if kind == "posthog":
            payload.update({"conversion_goal": "lead_submit", "traffic_segment": "organic_search"})
        return self.server.post(f"/api/projects/{self.project['id']}/growth/import", payload)

    def create_ready_cycle(self, *, request_id="backlinko-cycle"):
        gsc = self.import_metric("gsc", gsc_csv("2026-09-01", "2026-09-14", clicks=18, impressions=260, position=9.8), request_id=request_id + "-gsc")
        posthog = self.import_metric("posthog", posthog_csv("2026-09-01", "2026-09-14", visitors=75, conversions=3), request_id=request_id + "-ph")
        self.assertEqual(gsc.status, 200, gsc.body.decode("utf-8"))
        self.assertEqual(posthog.status, 200, posthog.body.decode("utf-8"))
        draft = self.server.post(f"/api/projects/{self.project['id']}/growth/drafts", {"page_url": PRODUCT_URL, "mode": "manual", "client_request_id": request_id + "-draft"})
        self.assertEqual(draft.status, 200, draft.body.decode("utf-8"))
        return draft.json

    def test_draft_cycle_includes_backlinko_editorial_guidance_and_unknown_revision_delta(self):
        cycle = self.create_ready_cycle()

        self.assertEqual(cycle["status"], "draft_requires_human_review")
        self.assertTrue(cycle["editorial_guidance"])
        self.assertRegex(cycle["editorial_guidance"][0]["source_url"], r"^https://backlinko\.com/")
        self.assertIn("revision_delta", cycle["versions"][-1])
        self.assertEqual(cycle["versions"][-1]["revision_delta"]["status"], "unknown")
        self.assertRegex(cycle["versions"][-1]["revision_delta"]["summary"], r"(?i)not reviewed|not compared|unknown")

    def test_approval_marks_unchanged_manual_packet_reviewed_without_claiming_delta(self):
        cycle = self.create_ready_cycle(request_id="delta-cycle")
        current = cycle["versions"][-1]

        unchanged = self.server.post(
            f"/api/projects/{self.project['id']}/growth/cycles/{cycle['id']}/approve",
            {"expected_hash": current["hash"], "expected_version": current["version"], "revised_text": current["text"], "reviewer": "api-test"},
        )
        self.assertEqual(unchanged.status, 200, unchanged.body.decode("utf-8"))
        unchanged_delta = unchanged.json["versions"][-1]["revision_delta"]
        self.assertEqual(unchanged_delta["status"], "unknown")
        self.assertTrue(unchanged_delta["reviewed_by_human"])
        self.assertRegex(unchanged_delta["summary"], r"(?i)reviewed|approval|unknown")

        latest = unchanged.json["versions"][-1]
        changed = self.server.post(
            f"/api/projects/{self.project['id']}/growth/cycles/{cycle['id']}/approve",
            {"expected_hash": latest["hash"], "expected_version": latest["version"], "revised_text": latest["text"] + "\n\nHuman edit: add a licensing verification note.", "reviewer": "api-test"},
        )
        self.assertEqual(changed.status, 200, changed.body.decode("utf-8"))
        self.assertEqual(changed.json["versions"][-1]["revision_delta"]["status"], "changed")
        self.assertRegex(changed.json["versions"][-1]["revision_delta"]["summary"], r"(?i)licensing|human edit|changed")

    def test_fake_numeric_native_claim_is_held(self):
        self.server.cleanup()
        self.provider = NumericClaimProvider()
        self.server = InProcessGrowthServer(self, self.provider)
        self.server.start()
        self.project = self.server.server.store.create_project({"name": "QuoteOtter Fixture", "brand": "QuoteOtter", "domain": QUOTE_DOMAIN, "scenario": "local"})
        scan, _ = self.server.server.store.create_site_scan({"url": f"https://{QUOTE_DOMAIN}/", "client_request_id": "numeric-scan", "crawl_mode": "full"})
        self.server.server.store.update_site_scan(scan["id"], backlinko_saved_scan(scan["url"]))
        self.import_metric("gsc", gsc_csv("2026-09-01", "2026-09-14"), request_id="numeric-gsc")
        self.import_metric("posthog", posthog_csv("2026-09-01", "2026-09-14"), request_id="numeric-ph")

        held = self.server.post(f"/api/projects/{self.project['id']}/growth/drafts", {"page_url": PRODUCT_URL, "mode": "nvidia", "client_request_id": "numeric-draft"})

        self.assertEqual(held.status, 200, held.body.decode("utf-8"))
        self.assertEqual(held.json["status"], "draft_held")
        self.assertRegex(json.dumps(held.json), r"(?i)unsupported numerical claims|held")

    def test_export_and_restart_persist_source_references(self):
        cycle = self.create_ready_cycle(request_id="persist-cycle")
        data_dir = Path(self.server.data_dir.name)
        self.server.server.shutdown()
        self.server.server.server_close()
        self.server.thread.join(timeout=2)
        self.server.server = orrery.build_server(0, data_dir, nvidia_provider=self.provider)
        self.server.thread = threading.Thread(target=self.server.server.serve_forever, daemon=True)
        self.server.thread.start()
        host, port = self.server.server.server_address
        self.server.base_url = f"http://{host}:{port}"
        self.server.csrf_token = self.server.get("/api/bootstrap").json["csrf_token"]

        reloaded = self.server.get(f"/api/projects/{self.project['id']}/growth/cycles/{cycle['id']}")
        exported = self.server.get(f"/api/projects/{self.project['id']}/growth/cycles/{cycle['id']}/export?format=json")

        self.assertEqual(reloaded.status, 200, reloaded.body.decode("utf-8"))
        self.assertEqual(exported.status, 200, exported.body.decode("utf-8"))
        blob = json.dumps(exported.json)
        self.assertRegex(blob, r"backlinko\.com")
        self.assertTrue(reloaded.json.get("editorial_guidance"))
        self.assertRegex(json.dumps(reloaded.json["editorial_guidance"]), r"backlinko\.com")


def run_fixture_server(port, data_dir):
    server = orrery.build_server(int(port), Path(data_dir))
    seed = seed_backlinko_fixture(server.store)
    print(f"Orrery knowledge fixture listening on http://127.0.0.1:{port} seed={seed}", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    unittest.main()
