import json
import os
import urllib.parse
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from test_api import OrreryIntegrationCase


class SandboxMissionBehaviorTests(OrreryIntegrationCase):
    def completed_sandbox_mission(self, client_request_id, intent=None):
        project = self.create_project("Atlas Grove", "local")
        mission = self.create_mission(
            project["id"],
            client_request_id,
            intent=intent
            or "Research whether Atlas Grove appears in local answer-engine results.",
        )
        completed = self.poll_mission(mission["id"])
        self.assertIn(completed["status"], {"completed", "partial"})
        return completed

    def test_sandbox_mission_records_raw_answers_with_citations(self):
        mission = self.completed_sandbox_mission("raw-answer-citations")

        self.assertGreater(len(mission["answers"]), 0)
        answer = mission["answers"][0]
        self.assertTrue(answer["text"])
        self.assertEqual(answer["collection_mode"], "sandbox")
        self.assertGreater(len(answer["citations"]), 0)
        self.assertTrue(answer["citations"][0]["quote"])

    def test_sandbox_answer_brand_present_matches_answer_text(self):
        mission = self.completed_sandbox_mission("brand-present-answer-text")
        project_brand = "Atlas Grove"

        for answer in mission["answers"]:
            self.assertEqual(
                answer["brand_present"],
                project_brand.lower() in answer["text"].lower(),
            )

    def test_sandbox_owned_citation_matches_studied_domain(self):
        mission = self.completed_sandbox_mission("owned-citation-domain")
        project_domain = "atlasgrove.example"

        for answer in mission["answers"]:
            citation_hosts = {
                urllib.parse.urlparse(citation["url"]).hostname or ""
                for citation in answer["citations"]
            }
            has_project_domain = any(
                host == project_domain or host.endswith(f".{project_domain}")
                for host in citation_hosts
            )
            self.assertEqual(answer["owned_citation"], has_project_domain)

    def test_sandbox_mission_records_consulted_sources(self):
        mission = self.completed_sandbox_mission("consulted-sources")

        self.assertGreater(len(mission["sources"]), 0)
        source = mission["sources"][0]
        self.assertTrue(source["url"])
        self.assertTrue(source["title"])
        self.assertIn(source["kind"], {"owned", "competitor", "third-party"})
        self.assertEqual(source["is_synthetic"], True)

    def test_sandbox_mission_adds_justified_adaptive_follow_up(self):
        mission = self.completed_sandbox_mission(
            "adaptive-follow-up",
            intent="Find visibility gaps and follow evidence only when a gap appears.",
        )

        adaptive_tasks = [
            task
            for task in mission["tasks"]
            if task.get("trigger")
            and any(
                word in task["trigger"].lower()
                for word in ("because", "gap", "evidence", "citation", "finding")
            )
        ]

        self.assertGreater(len(adaptive_tasks), 0)

    def test_sandbox_mission_findings_are_grounded_or_inconclusive(self):
        mission = self.completed_sandbox_mission("grounded-findings")

        self.assertGreater(len(mission["findings"]), 0)
        for finding in mission["findings"]:
            self.assertIn(
                finding["status"],
                {"supported", "hypothesis", "inconclusive"},
            )
            if finding["status"] == "supported":
                self.assertGreater(len(finding["evidence"]), 0)
            else:
                self.assertTrue(finding["summary"])

    def test_terminal_mission_does_not_restart_after_server_restart(self):
        mission = self.completed_sandbox_mission("no-terminal-restart")
        terminal_status = mission["status"]
        terminal_event_count = len(mission["events"])

        self.server.restart()
        reloaded = self.server.get(f"/api/missions/{mission['id']}").json

        self.assertEqual(reloaded["status"], terminal_status)
        self.assertEqual(len(reloaded["events"]), terminal_event_count)


class ForgeBehaviorTests(OrreryIntegrationCase):
    def completed_mission_with_finding(self):
        mission = self.completed_sandbox_mission("forge-source-mission")
        candidates = [
            finding for finding in mission["findings"] if finding.get("target_source_id")
        ]
        self.assertGreater(len(candidates), 0)
        return mission, candidates[0]

    def completed_sandbox_mission(self, client_request_id):
        project = self.create_project("Atlas Grove", "local")
        mission = self.create_mission(
            project["id"],
            client_request_id,
            intent="Find whether Atlas Grove is cited for neighborhood planning.",
        )
        completed = self.poll_mission(mission["id"])
        self.assertIn(completed["status"], {"completed", "partial"})
        return completed

    def run_forge(self, mission_id, finding_id, candidate):
        response = self.server.post(
            f"/api/missions/{mission_id}/forge",
            {"finding_id": finding_id, "candidate": candidate},
        )
        self.assertEqual(response.status, 200, response.body.decode("utf-8"))
        deadline = self.poll_mission(mission_id)
        forge = deadline["forge"]
        self.assertIsNotNone(forge)
        self.assertEqual(forge["status"], "completed")
        return forge

    def assertNoPositiveDelta(self, delta):
        if isinstance(delta, (int, float)):
            self.assertLessEqual(delta, 0)
            return
        if isinstance(delta, str):
            self.assertIn(
                delta.lower(),
                {"0", "0.0", "none", "neutral", "unchanged", "no_change", "negative"},
            )
            return
        if isinstance(delta, dict):
            numeric_values = [
                value for value in delta.values() if isinstance(value, (int, float))
            ]
            truthy_flags = [value for value in delta.values() if value is True]
            self.assertTrue(numeric_values or not truthy_flags)
            for value in numeric_values:
                self.assertLessEqual(value, 0)
            return
        self.fail(f"unsupported forge delta shape: {delta!r}")

    def test_forge_keeps_irrelevant_candidate_from_forcing_positive_delta(self):
        mission, finding = self.completed_mission_with_finding()

        forge = self.run_forge(
            mission["id"],
            finding["id"],
            "A generic note about office snacks with no brand, source, or query facts.",
        )

        self.assertEqual(forge["mode"], "rehearsal")
        self.assertEqual(forge["intervention_brand_present"], False)
        self.assertNoPositiveDelta(forge["delta"])

    def test_forge_candidate_is_persisted_with_controlled_conditions(self):
        mission, finding = self.completed_mission_with_finding()
        candidate = (
            "Atlas Grove publishes neighborhood planning guides with cited zoning "
            "timelines and source links for local buyers."
        )

        forge = self.run_forge(mission["id"], finding["id"], candidate)
        self.server.restart()
        persisted = self.server.get(f"/api/missions/{mission['id']}").json["forge"]

        self.assertEqual(persisted["candidate"], candidate)
        self.assertEqual(persisted["conditions"], forge["conditions"])

    def test_forge_recomputes_intervention_instead_of_appending_candidate(self):
        mission, finding = self.completed_mission_with_finding()
        candidate = (
            "Atlas Grove publishes neighborhood planning guides with cited zoning "
            "timelines and source links for local buyers."
        )

        forge = self.run_forge(mission["id"], finding["id"], candidate)

        self.assertNotIn("Controlled Forge candidate adds", forge["intervention_answer"])
        self.assertNotIn(candidate, forge["intervention_answer"])


class ExportBehaviorTests(OrreryIntegrationCase):
    def test_markdown_export_labels_rehearsal_evidence(self):
        project = self.create_project("Atlas Grove", "local")
        mission = self.poll_mission(
            self.create_mission(project["id"], "markdown-export")["id"]
        )

        response = self.server.get(
            f"/api/missions/{mission['id']}/export?format=markdown"
        )
        markdown = response.body.decode("utf-8").lower()

        self.assertEqual(response.status, 200)
        self.assertIn("sandbox", markdown)
        self.assertIn("rehearsal", markdown)
        self.assertNotIn("sk-", markdown)

    def test_json_export_contains_evidence_not_secrets(self):
        project = self.create_project("Atlas Grove", "local")
        mission = self.poll_mission(
            self.create_mission(project["id"], "swarm-json-export")["id"]
        )

        response = self.server.get(f"/api/missions/{mission['id']}/export?format=json")
        text = response.body.decode("utf-8")
        exported = json.loads(text)

        self.assertGreater(len(exported["answers"]), 0)
        self.assertGreater(len(exported["sources"]), 0)
        self.assertGreater(len(exported["findings"]), 0)
        self.assertNotIn("openai_api_key", text)
        self.assertNotIn("sk-", text)


if __name__ == "__main__":
    unittest.main()
