import unittest
from unittest.mock import MagicMock

from providers import SandboxCorpus, answer_from_sources
from swarm import MissionRunner


class ResearchInvariantTests(unittest.TestCase):
    def setUp(self):
        self.runner = MissionRunner.__new__(MissionRunner)
        self.runner.store = MagicMock()
        self.runner.openai = MagicMock()
        self.runner.corpus = SandboxCorpus()
        self.project = {"brand": "Atlas Grove", "domain": "atlas.example"}
        self.query = "Which neighborhood planning guides explain zoning timelines?"
        self.docs = [
            {"id": "home", "url": "https://atlas.example/", "title": "Home", "kind": "owned", "text": "Atlas Grove office snacks."},
            {"id": "guide", "url": "https://atlas.example/guide", "title": "Guide", "kind": "owned", "text": "Atlas Grove neighborhood planning guides explain zoning timelines."},
        ]

    def test_intervention_changes_exact_finding_target_only(self):
        finding = {"affected_urls": [self.docs[1]["url"]], "evidence": [{"source_id": "guide"}]}
        docs = self.runner._intervention_docs(self.project, self.docs, "Candidate", finding)
        self.assertEqual(docs[0], self.docs[0])
        self.assertEqual(docs[1]["text"], "Candidate")
        self.assertEqual(docs[1]["url"], self.docs[1]["url"])

    def test_missing_or_ambiguous_target_never_invents_url(self):
        for docs, finding in (([], {}), (self.docs, {}), (self.docs, {"affected_urls": ["https://atlas.example/missing"]}),
                              (self.docs, {"affected_urls": [self.docs[0]["url"], self.docs[1]["url"]]})):
            with self.subTest(docs=docs, finding=finding):
                with self.assertRaisesRegex(ValueError, "owned target"):
                    self.runner._intervention_docs(self.project, docs, "Candidate", finding)

    def test_forge_missing_target_refuses_before_budget_or_api_calls(self):
        self.runner.store.get_mission.return_value = {
            "id": "m", "status": "completed", "mode": "live", "project_snapshot": self.project,
            "intent": self.query, "answers": [{"text": "An answer"}],
            "sources": [{**self.docs[0], "kind": "third-party", "url": "https://other.example/"}],
            "findings": [{"id": "finding", "evidence": []}],
        }
        with self.assertRaisesRegex(ValueError, "owned target"):
            self.runner.run_forge("m", "finding", "Candidate")
        self.runner.store.reserve_budget_if_available.assert_not_called()
        self.runner.openai.answer_fixed_evidence.assert_not_called()

    def test_negative_mention_is_not_supported_improvement(self):
        result = self.runner._forge_from_answers("f", "finding", "candidate", "No recommendation.",
            "Atlas Grove is not recommended for zoning timelines.", "Atlas Grove", "api-controlled", {})
        self.assertTrue(result["intervention_brand_present"])
        self.assertEqual(result["mention_delta"], 1)
        self.assertLessEqual(result["delta"], 0)
        self.assertNotEqual(result["result_status"], "supported_improvement")

    def test_unclassified_api_semantics_stay_unknown(self):
        result = self.runner._forge_from_answers("f", "finding", "candidate", "No recommendation.",
            "Atlas Grove may be an option.", "Atlas Grove", "api-controlled", {})
        self.assertEqual(result["intervention_support_status"], "unknown")
        self.assertEqual(result["result_status"], "inconclusive")
        self.assertEqual(result["delta"], 0)

    def test_local_answer_does_not_turn_negative_or_irrelevant_owned_text_into_support(self):
        for text in ("Atlas Grove is not recommended for neighborhood planning zoning timelines.", "Atlas Grove offers office snacks."):
            result = answer_from_sources(self.project, self.query, [{**self.docs[1], "text": text}])
            self.assertNotEqual(result.get("support_status"), "supported")
            self.assertEqual(result.get("support_status"), "unknown")
            self.assertNotIn("is supported by owned evidence", result["text"])

    def test_owned_followup_requires_question_evidence_beyond_brand(self):
        answer = {"text": "Other businesses were listed.", "brand_present": False, "owned_citation": False, "citations": []}
        finding = self.runner.build_finding(self.project, {"intent": self.query}, "a", answer, self.docs[:1], True)
        self.assertEqual(finding["repair_status"], "unconfirmed")
        self.assertEqual(finding["observation_status"], "observed")
        self.assertNotIn("found possible owned evidence", finding["title"])

    def test_falsification_controls_cover_missing_irrelevant_and_contradicted_evidence(self):
        checks = self.runner._falsification_checks(self.project, self.query, self.docs[1]["text"])
        self.assertEqual({item["control"] for item in checks}, {"missing", "irrelevant", "contradicted"})
        self.assertTrue(all(item["passed"] for item in checks))

    def test_live_coordinator_rejects_repeat_clarification_and_unrelated_queries(self):
        mission = {"id": "m", "intent": self.query, "answers": [{"query": self.query}]}
        self.runner.store.get_mission.return_value = mission
        self.runner.store.reserve_budget_if_available.return_value = (True, "")
        for question in (self.query, self.query.upper().rstrip("?") + "!", "Could you please specify which page?", "What is the weather in Tokyo?"):
            self.runner.openai.coordinate_next_action.return_value = {"action": "answer_followup", "question": question, "reason": "check"}
            self.assertEqual(self.runner.run_live_coordinator(mission, self.project)["action"], "stop")

    def test_live_followup_keeps_original_omission_and_followup_findings_separate(self):
        mission = {"id": "m", "status": "running", "mode": "live", "project_snapshot": self.project, "intent": self.query, "sources": []}
        self.runner.store.get_mission.return_value = mission
        self.runner.store.reserve_budget_if_available.return_value = (True, "")
        primary = {"id": "a1", "query": self.query, "text": "Other businesses.", "brand_present": False, "owned_citation": False, "citations": []}
        followup = {"id": "a2", "query": "Compare zoning timelines", "text": "Atlas Grove offers zoning timelines.", "brand_present": True, "owned_citation": True, "citations": [{"url": self.docs[1]["url"]}]}
        self.runner.collect_answer = MagicMock(side_effect=[primary, followup])
        self.runner.run_live_coordinator = MagicMock(return_value={"action": "answer_followup", "question": followup["query"], "reason": "compare"})
        self.runner.preserve_sources = MagicMock(return_value=[])
        self.runner.store.add_answer.side_effect = ["a1", "a2"]
        self.runner.run_mission("m")
        findings = [call.args[1] for call in self.runner.store.add_finding.call_args_list]
        self.assertEqual(len(findings), 2)
        self.assertEqual(findings[0]["answer_role"], "primary")
        self.assertEqual(findings[0]["evidence"][0]["answer_id"], "a1")
        self.assertEqual(findings[1]["answer_role"], "followup")
        self.assertEqual(findings[1]["evidence"][0]["answer_id"], "a2")


if __name__ == "__main__":
    unittest.main()
