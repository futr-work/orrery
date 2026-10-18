import copy
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import patch

import orrery
from growth import GrowthService
from worker_integration import WorkerIntegrationService


class EvidenceGapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = orrery.MissionStore(orrery.Path(self.tmp.name))
        self.project = self.store.create_project({"name": "Example", "brand": "Example", "domain": "brand.example", "scenario": "local"})
        self.project_id = self.project["id"]
        self.service = WorkerIntegrationService(self.store, GrowthService(self.store), fetcher=lambda url: self.fail("evidence workflow must never fetch"))
        self.payload = {"target_url": "/comparison", "buyer_intent": "Compare deployment capabilities", "criterion": "Demonstrated deployment capability", "claim": "The service supports controlled deployments", "sources": []}

    def tearDown(self):
        self.tmp.cleanup()

    def save(self, **updates):
        return self.service.save_evidence_gap(self.project_id, {**self.payload, **updates})

    def source(self, domain="editor.example", **updates):
        return {"source_url": f"https://{domain}/article", "supporting_quote": "Controlled deployments are available", "relationship": "independent_editorial", "stance": "support", **updates}

    def update(self, gap, **updates):
        fields = {key: gap[key] for key in self.payload}
        fields.update({"id": gap["id"], "expected_version": gap["version"], **updates})
        return self.service.save_evidence_gap(self.project_id, fields)

    def test_statuses_and_explicit_provenance(self):
        empty = self.save()
        self.assertEqual(empty["status"], "no_sources")
        self.assertEqual(empty["evidence_type"], "capability")
        self.assertEqual(empty["basis"], "operator-reported")
        self.assertEqual(empty["semantic_adequacy"], "unverified")
        self.assertNotIn("engine_citation", empty)
        for relationship in ("unknown", "owned", "controlled", "customer_partner", "sponsored"):
            with self.subTest(relationship=relationship):
                gap = self.save(sources=[self.source(relationship=relationship)])
                self.assertEqual(gap["status"], "needs_independent_evidence")
                self.assertEqual(gap["metrics"]["independent_editorial_groups"], 0)
        support = self.save(sources=[self.source()])
        self.assertEqual(support["status"], "evidence_recorded")
        contradicted = self.save(sources=[self.source(stance="contradict")])
        self.assertEqual(contradicted["status"], "contradicted")
        unknown = self.save(sources=[self.source(stance="unknown")])
        self.assertEqual(unknown["status"], "needs_independent_evidence")

    def test_syndication_connected_components_and_common_owner(self):
        sources = [self.source("a.example", publisher_group="Owner A"),
                   self.source("b.example", supporting_quote="CONTROLLED deployments are available!", origin_group="Original research"),
                   self.source("c.example", supporting_quote="A different excerpt", publisher_group="Original research"),
                   self.source("d.example", supporting_quote="Yet another excerpt", publisher_group="owner a"),
                   self.source("e.example", supporting_quote="Separate reporting")]
        gap = self.save(sources=sources)
        self.assertEqual(gap["metrics"]["source_count"], 5)
        self.assertEqual(gap["metrics"]["distinct_declared_groups"], 2)
        self.assertEqual(gap["metrics"]["independent_editorial_groups"], 2)
        self.assertIn("unverified", gap["metrics"]["basis"])
        sources[1]["relationship"] = "sponsored"
        mixed = self.save(sources=sources)
        self.assertEqual(mixed["metrics"]["independent_editorial_groups"], 1)
        same_host = self.save(sources=[self.source(), self.source(supporting_quote="Different quote")])
        self.assertEqual(same_host["metrics"]["distinct_declared_groups"], 1)

    def test_input_validation_and_public_url_boundary(self):
        invalid = [None, [], {**self.payload, "buyer_intent": []}, {**self.payload, "criterion": ""},
                   {**self.payload, "claim": "password=do-not-store"}, {**self.payload, "sources": {}},
                   {**self.payload, "sources": [self.source()] * 11}, {**self.payload, "evidence_type": "press_release"},
                   {**self.payload, "engine_citation": True}, {**self.payload, "qualification": {}}]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.service.save_evidence_gap(self.project_id, value)
        for url in ("https://user:pass@source.example/", "http://localhost/", "http://127.0.0.2/", "http://10.1.2.3/", "http://169.254.169.254/", "http://[::1]/", "http://[fc00::1]/", "http://2130706433/", "http://127.1/", "http://0x7f000001/", "http://source.local/", "https://source.example/?access_token=abc", "https://source.example/?api_key=abc", "https://source.example:invalid/", "file:///etc/passwd"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.save(sources=[self.source(source_url=url)])
        for updates in ({"relationship": "trusted"}, {"stance": "yes"}, {"date": "2026-02-30"}, {"date": "yesterday"}, {"date": "2026-10-18T12:30:00+12:99"}, {"date": 20261018}, {"supporting_quote": ""}, {"source_url": []}, {"engine_citation": True}):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                self.save(sources=[self.source(**updates)])
        gap = self.save(sources=[self.source(date="2026-10-18T12:30:00Z"), self.source("other.example", date="2026-10-18")])
        self.assertEqual(gap["sources"][0]["date"], "2026-10-18T12:30:00Z")
        with self.assertRaises(ValueError):
            self.save(target_url="https://another.example/page")

    def test_idempotence_stale_versions_and_cross_project_ids(self):
        first = self.save(request_id="capture-1")
        self.assertEqual(first, self.save(request_id="capture-1"))
        self.assertEqual(first, self.save(id=first["id"]))
        second = self.update(first, claim="The deployment process requires review", request_id="capture-2")
        self.assertEqual(second["version"], 2)
        self.assertEqual(second["history"][0]["claim"], first["claim"])
        self.assertEqual(first, self.save(request_id="capture-1"))
        with self.assertRaisesRegex(ValueError, "request_id"):
            self.save(request_id="capture-1", claim="Changed")
        with self.assertRaisesRegex(ValueError, "expected_version"):
            self.update(first, claim="Late writer")
        with self.assertRaisesRegex(ValueError, "expected_version"):
            self.save(id=first["id"], claim="Missing concurrency control")
        other = self.store.create_project({"name": "Other", "brand": "Other", "domain": "other.example", "scenario": "local"})
        with self.assertRaisesRegex(ValueError, "another project"):
            self.service.save_evidence_gap(other["id"], {**self.payload, "id": first["id"], "target_url": "https://other.example/"})
        with self.assertRaisesRegex(ValueError, "selected project"):
            self.service.prepare_evidence_brief(other["id"], first["id"], {"expected_version": 2})
        with self.assertRaises(ValueError):
            self.save(project_id=other["id"])

    def test_identical_save_remembers_new_request_token(self):
        first = self.save(id="operator-gap", request_id="first")
        self.assertEqual(first, self.save(id=first["id"], request_id="second"))
        self.assertEqual(first, self.save(request_id="second"))
        with self.assertRaisesRegex(ValueError, "request_id"):
            self.save(request_id="second", claim="different")

    def test_request_receipts_are_bounded_for_changed_and_identical_saves(self):
        gap = self.save(id="retained-gap", request_id="first")
        for index in range(25):
            gap = self.update(gap, claim=f"Changed claim {index}", request_id=f"changed-{index}")
        for index in range(25):
            fields = {key: gap[key] for key in self.payload}
            gap = self.service.save_evidence_gap(self.project_id, {**fields, "id": gap["id"], "request_id": f"identical-{index}"})
        with closing(self.store._connect()) as conn:
            internal = self.service._gap_from_row(conn, self.project_id, gap["id"])
        self.assertEqual(len(internal["request_receipts"]), 20)
        self.assertEqual(len(internal["history"]), 10)
        self.assertNotIn("first", internal["request_receipts"])
        self.assertIn("identical-24", internal["request_receipts"])
        self.assertEqual(self.service.evidence_gap_overview(self.project_id)["limits"]["request_receipt_retention"], 20)
        self.assertEqual(gap, self.service.save_evidence_gap(self.project_id, {**fields, "id": gap["id"], "request_id": "identical-24"}))

    def test_project_owned_host_cannot_be_declared_independent(self):
        for domain in ("brand.example", "www.brand.example", "news.brand.example"):
            with self.subTest(domain=domain):
                gap = self.save(sources=[self.source(domain)])
                self.assertEqual(gap["metrics"]["independent_editorial_groups"], 0)
                self.assertEqual(gap["status"], "needs_independent_evidence")
        gap = self.save(sources=[self.source("brand.example"), self.source("editor.example")])
        self.assertEqual(gap["metrics"]["independent_editorial_groups"], 0)

    def test_bound_and_read_only_overview(self):
        for index in range(40):
            self.save(claim=f"Claim {index}")
        before = self.service.evidence_gap_overview(self.project_id)
        self.assertEqual(len(before["gaps"]), 40)
        self.assertEqual(before["limits"]["max_sources"], 10)
        with self.assertRaisesRegex(ValueError, "limit"):
            self.save(claim="Claim overflow")
        statements = []
        connect = self.store._connect
        def traced_connect():
            conn = connect()
            conn.set_trace_callback(statements.append)
            return conn
        with patch.object(self.store, "_connect", traced_connect):
            after = self.service.evidence_gap_overview(self.project_id)
        self.assertEqual(before, after)
        self.assertTrue(all(statement.lstrip().upper().startswith("SELECT") for statement in statements))

    def test_publisher_fit_each_type_is_a_disclosed_heuristic(self):
        formats = set()
        for evidence_type in ("case_study", "capability", "comparison", "award", "research"):
            gap = self.save(evidence_type=evidence_type)
            recommendation = gap["recommendation"]
            formats.add(recommendation["format"])
            for key in ("publisher_type", "format", "why", "evidence_needed", "acceptance_criteria", "basis"):
                self.assertTrue(recommendation[key])
            self.assertIn("heuristic", recommendation["basis"])
            self.assertNotIn("http", str(recommendation))
        self.assertEqual(len(formats), 5)

    def test_brief_freezes_context_references_and_narrow_applicability(self):
        gap = self.save(sources=[self.source()])
        brief = self.service.prepare_evidence_brief(self.project_id, gap["id"], {"expected_version": 1})
        frozen = copy.deepcopy(brief["evidence_request"])
        self.assertEqual(brief["evidence_request"], gap)
        self.assertEqual(brief["facts"], [])
        self.assertEqual(brief["external_evidence"][0]["supporting_quote"], gap["sources"][0]["supporting_quote"])
        quotes = self.service._cited_quotes(brief, {"evidence_refs": [{"id": "gap-source-1", "supporting_quote": "Controlled deployments"}]})
        self.assertEqual(quotes, ["Controlled deployments"])
        self.assertEqual(self.service._current_source_hash(brief), brief["source_hash"])
        self.assertEqual(brief["id"], self.service.prepare_evidence_brief(self.project_id, gap["id"], {"expected_version": 1})["id"])
        normal = self.service.create_brief(self.project_id, {**self.payload, "client_request_id": "normal-brief"})
        self.assertNotIn("evidence_request", normal)
        unrelated = self.save(claim="A separate claim")
        self.update(unrelated, claim="An unrelated change")
        self.assertEqual(self.service.get_brief(self.project_id, brief["id"])["applicability"]["status"], "current")
        gap2 = self.update(gap, qualification="Applies to the documented deployment path only")
        old = self.service.get_brief(self.project_id, brief["id"])
        self.assertEqual(old["evidence_request"], frozen)
        self.assertEqual(old["applicability"]["change_types"], ["evidence_gap"])
        self.assertNotEqual(self.service._current_source_hash(old), old["source_hash"])
        self.assertEqual(self.service.get_brief(self.project_id, normal["id"])["applicability"]["status"], "current")
        with self.assertRaisesRegex(ValueError, "expected_version"):
            self.service.prepare_evidence_brief(self.project_id, gap["id"], {"expected_version": 1})
        with self.assertRaisesRegex(ValueError, "expected_version"):
            self.service.prepare_evidence_brief(self.project_id, gap["id"], {})
        newer = self.service.prepare_evidence_brief(self.project_id, gap["id"], {"expected_version": 2})
        self.assertEqual(newer["evidence_request"]["version"], gap2["version"])
        self.assertNotEqual(newer["source_hash"], brief["source_hash"])
        self.assertNotEqual(newer["id"], brief["id"])

    def test_normal_brief_cannot_use_reserved_evidence_request_namespace(self):
        gap = self.save()
        with self.assertRaisesRegex(ValueError, "reserved evidence-gap namespace"):
            self.service.create_brief(self.project_id, {**self.payload, "client_request_id": f"evidence-gap:{gap['id']}:v1"})
        self.assertEqual(self.service.overview(self.project_id)["briefs"], [])

    def test_legacy_request_collision_cannot_return_unbound_brief(self):
        gap = self.save()
        normal = self.service.create_brief(self.project_id, {**self.payload, "client_request_id": "legacy-normal"})
        reserved = f"evidence-gap:{gap['id']}:v1"
        normal["client_request_id"] = reserved
        with self.store._lock, closing(self.store._connect()) as conn, conn:
            conn.execute("UPDATE worker_briefs SET client_request_id = ?, data_json = ? WHERE id = ?", (reserved, json.dumps(normal), normal["id"]))
        with self.assertRaisesRegex(ValueError, "conflicts with the frozen evidence gap"):
            self.service.prepare_evidence_brief(self.project_id, gap["id"], {"expected_version": 1})
        stored = self.service.get_brief(self.project_id, normal["id"])
        self.assertNotIn("evidence_request", stored)

    def test_replay_rejects_mismatched_frozen_gap_context(self):
        gap = self.save()
        brief = self.service.prepare_evidence_brief(self.project_id, gap["id"], {"expected_version": 1})
        for key, bad_value in (("id", "another-gap"), ("version", 2), ("source_hash", "mismatched"), ("target_url", "https://brand.example/another-page")):
            with self.subTest(key=key):
                corrupt = copy.deepcopy(brief)
                corrupt["evidence_request"][key] = bad_value
                with self.store._lock, closing(self.store._connect()) as conn, conn:
                    conn.execute("UPDATE worker_briefs SET data_json = ? WHERE id = ?", (json.dumps(corrupt), brief["id"]))
                with self.assertRaisesRegex(ValueError, "conflicts with the frozen evidence gap"):
                    self.service.prepare_evidence_brief(self.project_id, gap["id"], {"expected_version": 1})
        with self.store._lock, closing(self.store._connect()) as conn, conn:
            conn.execute("UPDATE worker_briefs SET data_json = ? WHERE id = ?", (json.dumps(brief), brief["id"]))
        self.assertEqual(self.service.prepare_evidence_brief(self.project_id, gap["id"], {"expected_version": 1})["id"], brief["id"])

    def test_prepare_holds_write_lock_until_frozen_brief_is_inserted(self):
        gap = self.save()
        create = self.service.create_brief
        def inspect_transaction(*args, **kwargs):
            self.assertTrue(kwargs["_conn"].in_transaction)
            with closing(sqlite3.connect(self.store.db_path, timeout=0)) as other:
                with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                    other.execute("BEGIN IMMEDIATE")
            return create(*args, **kwargs)
        with patch.object(self.service, "create_brief", inspect_transaction):
            brief = self.service.prepare_evidence_brief(self.project_id, gap["id"], {"expected_version": 1})
        self.assertEqual(brief["evidence_request"]["version"], 1)

    def test_concurrent_versioned_writers_allow_one_update(self):
        gap = self.save()
        other_store = orrery.MissionStore(orrery.Path(self.tmp.name))
        other_service = WorkerIntegrationService(other_store, GrowthService(other_store))
        def write(service, claim):
            try:
                return service.save_evidence_gap(self.project_id, {**self.payload, "id": gap["id"], "expected_version": 1, "claim": claim})
            except ValueError as exc:
                return str(exc)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda pair: write(*pair), [(self.service, "Writer one"), (other_service, "Writer two")]))
        self.assertEqual(sum(isinstance(result, dict) for result in results), 1)
        self.assertTrue(any("expected_version" in result for result in results if isinstance(result, str)))
        self.assertEqual(self.service.evidence_gap_overview(self.project_id)["gaps"][0]["version"], 2)


if __name__ == "__main__":
    unittest.main()
