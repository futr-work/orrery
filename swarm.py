from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
import threading
import time
import urllib.parse
import uuid
from typing import Any

from providers import (
    CorpusSource,
    OpenAIResponsesProvider,
    PROVIDER_REQUEST_RESERVATION_USD,
    SandboxCorpus,
    answer_from_sources,
    excerpt,
    fetch_public_page,
    normalize_space,
    passage_support_status,
    source_record_from_corpus,
    tokenize,
    url_matches_domain,
)


def iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def evidence_url_key(url: str) -> str:
    parsed = urllib.parse.urlparse(url or "")
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return (url or "").strip()
    netloc = host
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    path = parsed.path.rstrip("/") or "/"
    return urllib.parse.urlunparse((parsed.scheme.lower(), netloc, path, "", parsed.query, ""))


class MissionStopped(Exception):
    def __init__(self, status: str, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


class FutureJoinHandle:
    def __init__(self, future: Future) -> None:
        self.future = future

    def join(self, timeout: float | None = None) -> None:
        try:
            self.future.result(timeout=timeout)
        except Exception:
            return


class MissionRunner:
    def __init__(self, store, openai_provider: OpenAIResponsesProvider, nvidia_provider=None) -> None:  # type: ignore[no-untyped-def]
        self.store = store
        self.openai = openai_provider
        self.nvidia = nvidia_provider
        self.corpus = SandboxCorpus()
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="orrery-mission")
        self._futures: dict[str, Future] = {}
        self._threads: dict[str, FutureJoinHandle] = {}
        self._lock = threading.RLock()

    def dispatch(self, mission_id: str) -> None:
        with self._lock:
            current = self._futures.get(mission_id)
            if current and not current.done():
                return
            future = self._executor.submit(self._run_guarded, mission_id)
            self._futures[mission_id] = future
            self._threads[mission_id] = FutureJoinHandle(future)

    def _run_guarded(self, mission_id: str) -> None:
        try:
            self.run_mission(mission_id)
        except MissionStopped as stop:
            self.store.finish_mission(mission_id, stop.status, stop.reason, None)
        except Exception as exc:  # pragma: no cover - surfaced through API state.
            self.store.add_event(mission_id, "Coordinator", "Mission failed before completion.", "error")
            message = str(exc)
            safe_error = message if message.startswith(("NVIDIA Chat API ", "NVIDIA response ", "NVIDIA request exceeded", "NVIDIA API key is not configured")) else "mission_failed"
            self.store.finish_mission(mission_id, "failed", "error", safe_error)

    def check_admission(self, mission: dict[str, Any], reserve_usd: float, calls: int = 1) -> None:
        ok, reason = self.store.reserve_budget_if_available(mission["id"], calls, reserve_usd, {"queued", "running"})
        if not ok:
            status = "cancelled" if reason == "mission_not_admitting_work" else "budget_exceeded"
            if reason == "time_limit":
                status = "partial"
            raise MissionStopped(status, reason)

    def ensure_not_cancelled(self, mission_id: str) -> None:
        fresh = self.store.get_mission(mission_id)
        if fresh["status"] == "cancelled":
            raise MissionStopped("cancelled", "cancelled")

    def run_mission(self, mission_id: str) -> None:
        mission = self.store.get_mission(mission_id)
        self.store.mark_running(mission_id)
        mission = self.store.get_mission(mission_id)
        if mission["status"] != "running":
            raise MissionStopped(mission["status"], mission.get("stopping_reason") or "not_admitted")
        self.store.add_event(mission_id, "Coordinator", "Mission admitted with finite call, time, and cost limits.", "state")
        project = mission.get("project_snapshot") or self.store.get_project(mission["project_id"])
        if mission["mode"] == "nvidia":
            self.run_nvidia_mission(mission, project)
            return

        coordinator_task = self.store.add_task(
            mission_id,
            "Coordinator",
            "Frame bounded research mission",
            "Mission launch",
        )
        self.store.complete_task(
            mission_id,
            coordinator_task,
            "Research scope bound to one intent, source provenance, and an adaptive follow-up if evidence warrants it.",
        )

        buyer_task = self.store.add_task(
            mission_id,
            "Buyer",
            "Collect answer observation",
            f"Intent: {mission['intent']}",
        )
        self.check_admission(
            mission,
            PROVIDER_REQUEST_RESERVATION_USD if mission["mode"] == "live" else 0.0,
        )
        answer = self.collect_answer(mission, project)
        self.ensure_not_cancelled(mission_id)
        answer_id = self.store.add_answer(mission_id, answer)
        if answer.get("estimated_usd"):
            self.store.add_estimated_cost(mission_id, float(answer["estimated_usd"]))
        self.store.complete_task(
            mission_id,
            buyer_task,
            f"Observed brand_present={answer['brand_present']} owned_citation={answer['owned_citation']}.",
        )

        source_task = self.store.add_task(
            mission_id,
            "Source",
            "Preserve consulted sources",
            "Answer citations",
        )
        stored_sources = self.preserve_sources(mission, project, answer)
        self.ensure_not_cancelled(mission_id)
        source_ids = [self.store.add_source(mission_id, source) for source in stored_sources]
        self.store.complete_task(mission_id, source_task, f"Preserved {len(source_ids)} sources with provenance labels.")

        followup_observation = None
        followup_task_id = None
        followup_source_found = False
        if mission["mode"] == "live":
            coordinator_result = self.run_live_coordinator(mission, project)
            if coordinator_result["action"] == "answer_followup":
                followup_task_id = self.store.add_task(
                    mission_id,
                    "Buyer",
                    "Coordinator answer follow-up",
                    coordinator_result["reason"],
                )
                followup_mission = dict(mission)
                followup_mission["intent"] = coordinator_result["question"]
                self.check_admission(followup_mission, PROVIDER_REQUEST_RESERVATION_USD)
                followup_answer = self.collect_answer(followup_mission, project)
                self.ensure_not_cancelled(mission_id)
                followup_answer_id = self.store.add_answer(mission_id, followup_answer)
                if followup_answer.get("estimated_usd"):
                    self.store.add_estimated_cost(mission_id, float(followup_answer["estimated_usd"]))
                followup_sources = self.preserve_sources(followup_mission, project, followup_answer)
                self.ensure_not_cancelled(mission_id)
                for source in followup_sources:
                    source_ids.append(self.store.add_source(mission_id, source))
                self.store.add_event(
                    mission_id,
                    "Coordinator",
                    f"Coordinator requested answer follow-up: {coordinator_result['reason']}",
                    "decision",
                )
                self.store.complete_task(
                    mission_id,
                    followup_task_id,
                    f"Collected follow-up answer {followup_answer_id} for coordinator question.",
                )
                followup_observation = (followup_mission, followup_answer_id, followup_answer, followup_sources)
            elif coordinator_result["action"] == "inspect_owned":
                followup_task_id = self.store.add_task(
                    mission_id,
                    "Source",
                    "Coordinator owned-source inspection",
                    coordinator_result["reason"],
                )
                self.check_admission(mission, PROVIDER_REQUEST_RESERVATION_USD if mission["mode"] == "live" else 0.0)
                followup = self.run_adaptive_followup(mission, project, answer, coordinator_result["reason"])
                self.ensure_not_cancelled(mission_id)
                if followup.get("source"):
                    source_ids.append(self.store.add_source(mission_id, followup["source"]))
                    followup_source_found = self.is_project_owned_source(project, followup["source"])
                if followup.get("event"):
                    self.store.add_event(mission_id, "Source", followup["event"], "observation")
                self.store.complete_task(mission_id, followup_task_id, followup["result"])
            else:
                self.store.add_event(
                    mission_id,
                    "Coordinator",
                    f"Coordinator stopped follow-up: {coordinator_result['reason']}",
                    "decision",
                )
        elif self.needs_adaptive_followup(answer):
            reason = self.adaptive_reason(answer)
            followup_task_id = self.store.add_task(
                mission_id,
                "Source",
                "Adaptive evidence follow-up",
                reason,
            )
            self.check_admission(
                mission,
                PROVIDER_REQUEST_RESERVATION_USD if mission["mode"] == "live" else 0.0,
            )
            followup = self.run_adaptive_followup(mission, project, answer, reason)
            self.ensure_not_cancelled(mission_id)
            if followup.get("source"):
                source_ids.append(self.store.add_source(mission_id, followup["source"]))
                followup_source_found = self.is_project_owned_source(project, followup["source"])
            if followup.get("event"):
                self.store.add_event(mission_id, "Source", followup["event"], "observation")
            self.store.complete_task(mission_id, followup_task_id, followup["result"])

        self.ensure_not_cancelled(mission_id)
        verifier_task = self.store.add_task(
            mission_id,
            "Verifier",
            "Classify evidence-backed findings",
            "Observed answers and preserved sources",
        )
        preserved_sources = self.store.get_mission(mission_id).get("sources", [])
        finding = self.build_finding(project, mission, answer_id, answer, preserved_sources, followup_source_found)
        self.store.add_finding(mission_id, finding)
        if followup_observation:
            followup_mission, followup_answer_id, followup_answer, followup_sources = followup_observation
            followup_finding = self.build_finding(project, followup_mission, followup_answer_id, followup_answer, followup_sources, False)
            followup_finding["answer_role"] = "followup"
            self.store.add_finding(mission_id, followup_finding)
        self.store.complete_task(mission_id, verifier_task, f"Finding classified as {finding['status']}.")
        self.store.add_event(mission_id, "Verifier", finding["summary"], "finding")
        final_status = "completed"
        self.store.finish_mission(mission_id, final_status, "completed", None)

    def run_nvidia_mission(self, mission: dict[str, Any], project: dict[str, Any]) -> None:
        from quality import build_issue_catalog, validate_followup, validate_proposals

        if not self.nvidia or not self.nvidia.configured():
            raise RuntimeError("NVIDIA API key is not configured")
        sources = mission.get("sources", [])
        if not sources:
            raise RuntimeError("NVIDIA mission requires frozen captured source evidence")
        allowed = {source["id"]: source for source in sources}
        catalog = build_issue_catalog(sources)
        accepted_ids: set[str] = set()
        report = {"version": 1, "catalog_count": len(catalog), "accepted_count": 0, "rejected_count": 0,
                  "duplicate_count": 0, "rejections": [], "rendering_status": "not_measured",
                  "scope": "Checks against captured raw HTML facts. Rendering, indexing and SEO/AEO effects remain unmeasured."}
        self.store.set_quality_report(mission["id"], report)
        self.store.add_event(mission["id"], "Source", f"Using {len(sources)} frozen captures from scan {mission.get('source_scan_id')}; affected pages and healthy controls are included. No web search is performed.", "observation")

        def analyze(question: str, label: str) -> dict[str, Any]:
            self.check_admission(mission, 0.0)
            task = self.store.add_task(mission["id"], "Content analyst", label, "Frozen public HTML evidence")
            result = self.nvidia.analyze_evidence(project, question, sources, timeout_seconds=self.store.remaining_seconds(mission["id"], 90.0))
            self.ensure_not_cancelled(mission["id"])
            citations = [{**item, "citation_basis": "provided-captured-evidence"} for item in result.get("citations") or []
                         if item.get("id") in allowed and item.get("url") == allowed[item["id"]]["url"]]
            proposals = (result.get("recommendations") or [])[:4]
            answer = {"id": new_id("ans"), "query": question, "text": result["text"], "citations": citations,
                      "model_proposals": proposals, "claims_status": "unchecked_model_draft",
                      "engine": "NVIDIA " + str(mission["budget"].get("provider_model", "")), "collection_mode": "captured-source-api",
                      "collected_at": iso_now(), "brand_present": project["brand"].lower() in result["text"].lower(),
                      "owned_citation": False, "estimated_usd": 0, "cost_status": "free-prototype-unreconciled", "usage": result.get("usage", {})}
            answer_id = self.store.add_answer(mission["id"], answer)
            checked = validate_proposals(proposals, sources)
            for item in checked["accepted"]:
                if item["issue_id"] in accepted_ids:
                    checked["rejected"].append({"proposal": {"title": item["title"]}, "reason": "duplicate_catalog_issue"})
                    continue
                accepted_ids.add(item["issue_id"])
                evidence = [{**ev, "answer_id": answer_id, "url": allowed[ev["source_id"]]["url"], "quote": ev["observed"]}
                            for ev in item["evidence"] if ev["source_id"] in allowed]
                self.store.add_finding(mission["id"], {**item, "id": new_id("find"), "type": "evidence-check", "severity": "medium", "evidence": evidence})
            for rejection in checked["rejected"]:
                reason = rejection["reason"]
                report["rejections"].append({"title": str(rejection["proposal"].get("title") or rejection["proposal"].get("issue_id") or "Model proposal")[:180], "reason": reason})
                report["duplicate_count"] += int(reason == "duplicate_catalog_issue")
            report["accepted_count"] = len(accepted_ids)
            report["rejected_count"] = len(report["rejections"])
            self.store.set_quality_report(mission["id"], report)
            self.store.complete_task(mission["id"], task, "Checked model selections against captured facts; unsupported advice was withheld and repeated issues were merged.")
            return answer

        analyze(mission["intent"], "Prioritize captured evidence checks with NVIDIA")
        self.ensure_not_cancelled(mission["id"])
        remaining = [item["issue_id"] for item in catalog if item["issue_id"] not in accepted_ids]
        stopping_reason = "evidence_checks_complete"
        if remaining:
            self.check_admission(mission, 0.0)
            task = self.store.add_task(mission["id"], "Coordinator", "Choose a remaining evidence check", "Uncovered catalog issues only")
            fresh = self.store.get_mission(mission["id"])
            fresh["remaining_issue_ids"] = remaining
            decision = self.nvidia.coordinate_next_action(fresh, project, fresh["answers"], sources, timeout_seconds=self.store.remaining_seconds(mission["id"], 60.0))
            self.ensure_not_cancelled(mission["id"])
            question = normalize_space(str(decision.get("question") or ""))[:500]
            check = validate_followup(question, mission["intent"], [answer["query"] for answer in fresh["answers"]])
            valid_issue = decision.get("issue_id") in remaining
            safe = not any(term in question.lower() for term in ("http:", "https:", "file:", "localhost", "127.0.0.1"))
            if decision.get("action") == "answer_followup" and check["allowed"] and valid_issue and safe:
                self.store.complete_task(mission["id"], task, "Inspecting one uncovered issue: " + decision["issue_id"])
                count_before = len(accepted_ids)
                self.store.add_event(mission["id"], "Coordinator", "Follow-up selected for an uncovered evidence check.", "decision")
                analyze(question, "Check the remaining captured issue with NVIDIA")
                stopping_reason = "bounded_followup_complete" if len(accepted_ids) > count_before else "no_new_supported_findings"
            else:
                reason = check["reason"] if not check["allowed"] and decision.get("action") == "answer_followup" else "no_supported_next_action"
                self.store.complete_task(mission["id"], task, "Stopped: " + reason)
                stopping_reason = reason
        self.store.add_event(mission["id"], "Coordinator", "Stopped: " + stopping_reason + "; no new calls admitted.", "decision")
        self.store.finish_mission(mission["id"], "completed", stopping_reason, None)

    def run_live_coordinator(self, mission: dict[str, Any], project: dict[str, Any]) -> dict[str, str]:
        mission_id = mission["id"]
        task_id = self.store.add_task(
            mission_id,
            "Coordinator",
            "Choose live adaptive next action",
            "Initial answer and preserved source evidence",
        )
        self.check_admission(mission, PROVIDER_REQUEST_RESERVATION_USD)
        fresh = self.store.get_mission(mission_id)
        raw_decision = self.openai.coordinate_next_action(
            fresh,
            project,
            fresh.get("answers", []),
            fresh.get("sources", []),
            timeout_seconds=self.store.remaining_seconds(mission_id, 30.0),
        )
        if not isinstance(raw_decision, dict):
            raw_decision = {"action": "stop", "question": "", "reason": "Coordinator returned an invalid response."}
        action = str(raw_decision.get("action") or "stop")
        question = normalize_space(str(raw_decision.get("question") or ""))[:500]
        reason = normalize_space(str(raw_decision.get("reason") or ""))[:500] or "Coordinator reviewed bounded evidence."
        if action not in {"answer_followup", "inspect_owned", "stop"}:
            action = "stop"
            question = ""
            reason = "Coordinator returned an unsupported action."
        if action != "answer_followup":
            question = ""
        elif not question:
            action = "stop"
            reason = "Coordinator chose answer_followup without a bounded question."
        else:
            from quality import BAD_HUMAN_CLARIFY
            prior = {normalize_space(str(item.get("query", ""))).lower() for item in fresh.get("answers", [])}
            terms = tokenize(mission["intent"]) - tokenize(project["brand"])
            repeated_terms = any(tokenize(question) == tokenize(item) for item in [mission["intent"], *prior])
            if repeated_terms or question.lower() in prior or question.lower() == normalize_space(mission["intent"]).lower():
                action, reason = "stop", "repeated_query"
            elif BAD_HUMAN_CLARIFY.search(question):
                action, reason = "stop", "human_clarification_request"
            elif len(terms & tokenize(question)) < 2 and not (
                project["brand"].lower() in question.lower()
                and bool(tokenize(question) & {"evidence", "citation", "citations", "supports", "compare", "contradiction"})
            ):
                action, reason = "stop", "not_tied_to_research_intent"
            if action == "stop":
                question = ""
        if raw_decision.get("estimated_usd"):
            try:
                self.store.add_estimated_cost(mission_id, float(raw_decision["estimated_usd"]))
            except (TypeError, ValueError):
                pass
        self.store.complete_task(mission_id, task_id, f"{action}: {reason}")
        return {"action": action, "question": question, "reason": reason}

    def collect_answer(self, mission: dict[str, Any], project: dict[str, Any]) -> dict[str, Any]:
        collected_at = iso_now()
        if mission["mode"] == "live":
            if not self.openai.configured():
                raise RuntimeError("live mode requested without a configured OpenAI API key")
            observed = self.openai.search_answer(
                project,
                mission["intent"],
                timeout_seconds=self.store.remaining_seconds(mission["id"], 45.0),
            )
            return {
                "id": new_id("ans"),
                "query": mission["intent"],
                "text": observed["text"],
                "citations": observed["citations"],
                "consulted_sources": observed.get("consulted_sources", []),
                "engine": "OpenAI Responses web_search",
                "collection_mode": "live-api",
                "collected_at": collected_at,
                "brand_present": observed["brand_present"],
                "owned_citation": observed["owned_citation"],
                "estimated_usd": observed.get("estimated_usd", 0.0),
            }
        observed = self.corpus.answer(project, mission["intent"])
        return {
            "id": new_id("ans"),
            "query": mission["intent"],
            "text": observed["text"],
            "citations": observed["citations"],
            "engine": "Orrery authored sandbox corpus",
            "collection_mode": "sandbox",
            "collected_at": collected_at,
            "brand_present": observed["brand_present"],
            "owned_citation": observed["owned_citation"],
            "_corpus_sources": observed["sources"],
        }

    def preserve_sources(
        self,
        mission: dict[str, Any],
        project: dict[str, Any],
        answer: dict[str, Any],
    ) -> list[dict[str, Any]]:
        collected_at = iso_now()
        if mission["mode"] == "sandbox":
            records = []
            for source in answer.get("_corpus_sources", []):
                records.append(source_record_from_corpus(source, new_id("src"), collected_at, project))
            return records

        records = []
        for citation in answer.get("citations", [])[:2]:
            self.check_admission(mission, PROVIDER_REQUEST_RESERVATION_USD)
            try:
                fetched = fetch_public_page(
                    citation["url"],
                    timeout_seconds=self.store.remaining_seconds(mission["id"], 6.0),
                )
                records.append(
                    {
                        "id": new_id("src"),
                        "requested_url": citation.get("url", ""),
                        "url": fetched["url"],
                        "title": fetched["title"],
                        "text": excerpt(fetched["text"], list(tokenize(project["brand"]))),
                        "kind": "owned" if url_matches_domain(fetched["url"], project["domain"]) else "third-party",
                        "is_synthetic": False,
                        "collected_at": collected_at,
                        "status": fetched["status"],
                    }
                )
            except Exception as exc:
                records.append(
                    {
                        "id": new_id("src"),
                        "requested_url": citation.get("url", ""),
                        "url": citation.get("url", ""),
                        "title": citation.get("title", citation.get("url", "")),
                        "text": "",
                        "kind": "third-party",
                        "is_synthetic": False,
                        "collected_at": collected_at,
                        "status": "fetch_failed",
                    }
                )
        return records

    def needs_adaptive_followup(self, answer: dict[str, Any]) -> bool:
        return not answer["brand_present"] or not answer["owned_citation"] or len(answer.get("citations", [])) < 2

    def adaptive_reason(self, answer: dict[str, Any]) -> str:
        if not answer["brand_present"] and not answer["owned_citation"]:
            return "Observed answer omitted the brand and did not cite owned evidence."
        if not answer["owned_citation"]:
            return "Observed answer mentioned the brand without an owned citation."
        if not answer["brand_present"]:
            return "Observed citations exist, but the answer did not surface the brand."
        return "Observed answer had sparse citation evidence."

    def run_adaptive_followup(
        self,
        mission: dict[str, Any],
        project: dict[str, Any],
        answer: dict[str, Any],
        reason: str,
    ) -> dict[str, Any]:
        if mission["mode"] == "sandbox":
            owned = [self.corpus.project_owned_source(project)]
            if owned:
                source = source_record_from_corpus(owned[0], new_id("src"), iso_now(), project)
                terms = tokenize(mission["intent"]) | tokenize(answer["text"])
                overlap = terms & tokenize(owned[0].text)
                if overlap:
                    return {
                        "source": source,
                        "event": f"Adaptive follow-up found owned evidence for {', '.join(sorted(list(overlap))[:4])}.",
                        "result": "Found owned source evidence that can support a repair proposal.",
                    }
                return {
                    "source": source,
                    "event": "Adaptive follow-up found an owned source, but it lacks terms from the observed answer.",
                    "result": "Owned source exists but evidence adequacy remains inconclusive.",
                }
            return {"event": reason, "result": "No owned source exists in the sandbox corpus for this scenario."}

        domain = project.get("domain", "").strip()
        if not domain:
            return {"event": reason, "result": "No project domain was available for live source follow-up."}
        url = domain if domain.startswith(("http://", "https://")) else f"https://{domain}"
        try:
            fetched = fetch_public_page(url, timeout_seconds=self.store.remaining_seconds(mission["id"], 6.0))
            source_kind = "owned" if url_matches_domain(fetched["url"], project["domain"]) else "third-party"
            source = {
                "id": new_id("src"),
                "requested_url": url,
                "url": fetched["url"],
                "title": fetched["title"],
                "text": excerpt(fetched["text"], list(tokenize(mission["intent"]))),
                "kind": source_kind,
                "is_synthetic": False,
                "collected_at": iso_now(),
                "status": fetched["status"],
            }
            return {
                "source": source,
                "event": (
                    "Adaptive follow-up fetched the owned project domain after answer evidence showed an owned-citation gap."
                    if source_kind == "owned"
                    else "Adaptive follow-up redirected outside the project domain; the preserved source does not establish owned evidence."
                ),
                "result": (
                    "Fetched owned source for follow-up comparison."
                    if source_kind == "owned"
                    else "Preserved third-party redirect evidence; owned-source support remains inconclusive."
                ),
            }
        except Exception as exc:
            return {
                "event": f"Adaptive follow-up could not fetch owned domain for {project['domain']}.",
                "result": "Owned source follow-up failed closed without substituting sandbox evidence.",
            }

    def build_finding(
        self,
        project: dict[str, Any],
        mission: dict[str, Any],
        answer_id: str,
        answer: dict[str, Any],
        sources: list[dict[str, Any]],
        followup_source_found: bool,
    ) -> dict[str, Any]:
        relevant_owned = [source for source in sources if self.is_project_owned_source(project, source)
                          and passage_support_status(project, mission["intent"], source.get("text", "")) == "supported"]
        finding = self._classify_finding(project, mission, answer_id, answer, sources, followup_source_found and bool(relevant_owned))
        finding.update({"question": mission["intent"], "answer_role": "primary", "observation_status": "observed",
                        "repair_status": "hypothesis" if relevant_owned else "unconfirmed",
                        "repair_hypothesis": "A relevant preserved passage may support a controlled content test; causal improvement is unmeasured." if relevant_owned else "No adequate owned passage has been established for this question."})
        cited_urls = {evidence_url_key(item.get("url", "")) for item in answer.get("citations", [])}
        targets = [source for source in relevant_owned if evidence_url_key(source.get("url", "")) in cited_urls] or relevant_owned
        if not targets:
            targets = [source for source in sources if self.is_project_owned_source(project, source)]
        if len(targets) == 1:
            finding["target_source_id"] = targets[0]["id"]
            finding["affected_urls"] = [targets[0]["url"]]
        return finding

    def _classify_finding(
        self,
        project: dict[str, Any],
        mission: dict[str, Any],
        answer_id: str,
        answer: dict[str, Any],
        sources: list[dict[str, Any]],
        followup_source_found: bool,
    ) -> dict[str, Any]:
        evidence = [{"answer_id": answer_id, "quote": excerpt(answer["text"], [project["brand"]])}]
        followup_source_found = followup_source_found and any(
            self.is_project_owned_source(project, source) for source in sources
        )
        included_source_ids: set[str] = set()
        sources_by_url: dict[str, dict[str, Any]] = {}
        for source in sources:
            for url in (source.get("url"), source.get("requested_url")):
                key = evidence_url_key(url or "")
                if key:
                    sources_by_url.setdefault(key, source)

        for citation in answer.get("citations", []):
            matched = sources_by_url.get(evidence_url_key(citation.get("url", "")))
            if not matched:
                continue
            source_id = matched.get("id")
            if not source_id:
                continue
            included_source_ids.add(source_id)
            evidence.append(
                {
                    "source_id": source_id,
                    "quote": citation.get("quote") or excerpt(matched.get("text", ""), [project["brand"]]),
                }
            )

        for source in sources:
            source_id = source.get("id")
            if not source_id or source_id in included_source_ids:
                continue
            if self.is_project_owned_source(project, source):
                included_source_ids.add(source_id)
                evidence.append(
                    {
                        "source_id": source_id,
                        "quote": excerpt(source.get("text", ""), tokenize(mission["intent"]) | tokenize(project["brand"])),
                    }
                )

        if answer["brand_present"] and answer["owned_citation"]:
            return {
                "id": new_id("find"),
                "type": "visibility",
                "title": "Brand mention and owned citation observed",
                "severity": "low",
                "status": "supported",
                "summary": f"The answer mentioned {project['brand']} and cited its domain; semantic endorsement is unclassified.",
                "evidence": evidence,
                "proposed_action": "Preserve the cited owned page and monitor whether third-party corroboration changes.",
                "verification_plan": "Rerun the same bounded mission and compare citation labels against this baseline.",
            }
        if answer["brand_present"] and not answer["owned_citation"]:
            return {
                "id": new_id("find"),
                "type": "citation-gap",
                "title": "Brand mention lacks owned citation",
                "severity": "medium",
                "status": "supported",
                "summary": f"{project['brand']} was mentioned, but the observed citations did not include the owned domain.",
                "evidence": evidence,
                "proposed_action": "Add a concise owned passage that directly answers the observed intent and references differentiators present in third-party evidence.",
                "verification_plan": "Run Forge against the fixed evidence set, then repeat a live mission only if live mode is configured.",
            }
        if followup_source_found:
            return {
                "id": new_id("find"),
                "type": "evidence-gap",
                "title": "Answer omitted brand; follow-up found possible owned evidence",
                "severity": "high",
                "status": "supported",
                "summary": f"The answer omitted {project['brand']}; adaptive follow-up found owned evidence to test under fixed conditions.",
                "evidence": evidence,
                "proposed_action": "Rewrite the owned passage around the exact missing intent and test it through controlled Forge.",
                "verification_plan": "Require a controlled improvement before treating this as a visibility repair.",
            }
        if not answer["brand_present"]:
            return {
                "id": new_id("find"),
                "type": "evidence-gap",
                "title": "Observed answer omitted brand",
                "severity": "high",
                "status": "inconclusive",
                "summary": f"The observed answer omitted {project['brand']}; an adequate owned repair passage remains unconfirmed.",
                "evidence": evidence,
                "proposed_action": "Collect or author a factual owned passage before testing a repair.",
                "verification_plan": "Run Forge only after a source-backed candidate exists.",
            }
        return {
            "id": new_id("find"),
            "type": "no-finding",
            "title": "Insufficient evidence for a supported finding",
            "severity": "low",
            "status": "inconclusive",
            "summary": "The collected answer and sources do not support a visibility claim.",
            "evidence": evidence,
            "proposed_action": "Collect more evidence under the same bounded budget before changing content.",
            "verification_plan": "Repeat with additional source coverage and compare answer inclusion.",
        }

    def is_project_owned_source(self, project: dict[str, Any], source: dict[str, Any]) -> bool:
        return bool(
            source.get("text")
            and source.get("kind") == "owned"
            and url_matches_domain(source.get("url", ""), project.get("domain", ""))
        )

    def run_forge(self, mission_id: str, finding_id: str, candidate: str | None, *, source_id: str = "") -> dict[str, Any]:
        mission = self.store.get_mission(mission_id)
        if mission["status"] not in {"completed", "partial"}:
            raise ValueError(f"Forge is not running for terminal or cancelled mission state: {mission['status']}")
        project = mission.get("project_snapshot") or self.store.get_project(mission["project_id"])
        finding = next((item for item in mission["findings"] if item["id"] == finding_id), None)
        if source_id:
            if finding_id or not candidate:
                raise ValueError("Select one captured page and supply candidate copy")
            # _forge_target validates ownership, captured text and source identity.
            finding = {"target_source_id": source_id}
        elif not finding:
            raise ValueError("finding_id was not found on this mission")
        if not mission["answers"] or not mission["sources"]:
            raise ValueError("Forge requires preserved mission answers and sources")
        baseline_docs = self._frozen_docs(mission)
        if not baseline_docs:
            raise ValueError("Forge requires non-empty source excerpts")
        candidate_text = candidate or (
            f"{project['brand']} has factual details that must be tested against the frozen evidence."
        )
        intervention_docs = self._intervention_docs(project, baseline_docs, candidate_text, finding)
        query = finding.get("question") or mission["intent"]
        conditions = self._forge_conditions(finding_id, query, baseline_docs, candidate_text, intervention_docs)
        target = self._forge_target(project, baseline_docs, finding)
        conditions.update({"target_source_id": target["id"], "target_url": target["url"]})
        conditions["falsification_checks"] = self._falsification_checks(project, query, candidate_text)
        call_count = 2 if mission["mode"] == "live" else 2
        reserve = 2 * PROVIDER_REQUEST_RESERVATION_USD if mission["mode"] == "live" else 0.0
        ok, reason = self.store.reserve_budget_if_available(mission_id, call_count, reserve, {"completed", "partial"})
        if not ok:
            raise ValueError(f"Forge refused by mission limits: {reason}")
        forge_id = new_id("forge")
        forge_task = self.store.add_task(
            mission_id,
            "Forge",
            "Compare fixed evidence baseline and candidate",
            finding_id,
        )
        self.store.set_forge(
            mission_id,
            {
                "id": forge_id,
                "status": "running",
                "candidate": candidate_text,
                "baseline_answer": "",
                "intervention_answer": "",
                "baseline_brand_present": False,
                "intervention_brand_present": False,
                "delta": 0,
                "mode": "nvidia-controlled" if mission["mode"] == "nvidia" else "api-controlled" if mission["mode"] == "live" else "rehearsal",
                "conditions": conditions,
            },
        )
        try:
            if mission["mode"] in {"live", "nvidia"}:
                provider = self.nvidia if mission["mode"] == "nvidia" else self.openai
                if not provider or not provider.configured():
                    raise RuntimeError("Forge requires the selected provider's configured API key")
                baseline_text = self._format_evidence(baseline_docs)
                intervention_text = self._format_evidence(intervention_docs)
                baseline_result = provider.answer_fixed_evidence(
                    query,
                    baseline_text,
                    timeout_seconds=self.store.remaining_seconds(mission_id, 35.0),
                )
                self.ensure_not_cancelled(mission_id)
                intervention_result = provider.answer_fixed_evidence(
                    query,
                    intervention_text,
                    timeout_seconds=self.store.remaining_seconds(mission_id, 35.0),
                )
                forge = self._forge_from_answers(
                    forge_id,
                    finding_id,
                    candidate_text,
                    baseline_result["text"],
                    intervention_result["text"],
                    project["brand"],
                    "nvidia-controlled" if mission["mode"] == "nvidia" else "api-controlled",
                    conditions,
                )
                self.store.add_estimated_cost(
                    mission_id,
                    float(baseline_result.get("estimated_usd", 0.0)) + float(intervention_result.get("estimated_usd", 0.0)),
                )
            else:
                forge = self._forge_locally(forge_id, finding_id, candidate_text, baseline_docs, project, query, intervention_docs, conditions)
            self.store.set_forge(mission_id, forge)
            self.store.complete_task(mission_id, forge_task, f"Forge completed with delta={forge['delta']}.")
        except Exception as exc:
            failed = self.store.get_mission(mission_id).get("forge") or {}
            failed.update({"status": "failed", "error": str(exc)})
            self.store.set_forge(mission_id, failed)
            self.store.fail_task(mission_id, forge_task, str(exc))
            raise
        finally:
            self.store.complete_active_segment(mission_id)
        return self.store.get_mission(mission_id)

    def _frozen_docs(self, mission: dict[str, Any]) -> list[dict[str, Any]]:
        docs = []
        for source in mission.get("sources", []):
            text = normalize_space(source.get("text", ""))
            if not text:
                continue
            docs.append(
                {
                    "id": source.get("id", new_id("src")),
                    "url": source.get("url", ""),
                    "title": source.get("title", source.get("url", "")),
                    "text": text,
                    "kind": source.get("kind", "third-party"),
                }
            )
        return docs

    def _intervention_docs(
        self,
        project: dict[str, Any],
        baseline_docs: list[dict[str, Any]],
        candidate: str,
        finding: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        target = self._forge_target(project, baseline_docs, finding)
        return [{**doc, "text": candidate} if doc is target else dict(doc) for doc in baseline_docs]

    def _forge_target(
        self,
        project: dict[str, Any],
        baseline_docs: list[dict[str, Any]],
        finding: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        finding = finding or {}
        targets = [doc for doc in baseline_docs if self.is_project_owned_source(project, doc)
                   and not str(doc.get("id", "")).endswith(":summary")]
        urls = {evidence_url_key(url) for url in finding.get("affected_urls", [])}
        if urls:
            targets = [doc for doc in targets if evidence_url_key(doc.get("url", "")) in urls]
            if len(urls) != 1:
                raise ValueError("Forge requires one unambiguous preserved owned target; select a single affected URL")
        target_id = finding.get("target_source_id")
        evidence_ids = {item.get("source_id") for item in finding.get("evidence", []) if item.get("source_id")}
        if target_id:
            targets = [doc for doc in targets if doc.get("id") == target_id]
        elif not urls and evidence_ids:
            targets = [doc for doc in targets if doc.get("id") in evidence_ids]
        if len(targets) != 1:
            raise ValueError("Forge requires one unambiguous preserved owned target for this finding")
        return targets[0]

    def _format_evidence(self, docs: list[dict[str, Any]]) -> str:
        return "\n\n".join(
            f"Source: {doc.get('title')} ({doc.get('url')})\nKind: {doc.get('kind')}\nExcerpt: {doc.get('text')}"
            for doc in docs
        )

    def _forge_conditions(
        self,
        finding_id: str,
        query: str,
        baseline_docs: list[dict[str, Any]],
        candidate: str,
        intervention_docs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        changed = [doc for doc, baseline in zip(intervention_docs or [], baseline_docs) if doc.get("text") != baseline.get("text")]
        return {
            "finding_id": finding_id,
            "evidence_lock": True,
            "query": query,
            "target_source_id": changed[0].get("id") if len(changed) == 1 else None,
            "target_url": changed[0].get("url") if len(changed) == 1 else None,
            "baseline_sources": [
                {"id": doc.get("id"), "url": doc.get("url"), "title": doc.get("title"), "text": doc.get("text")}
                for doc in baseline_docs
            ],
            "intervention_sources": [
                {"id": doc.get("id"), "url": doc.get("url"), "title": doc.get("title"), "text": doc.get("text")}
                for doc in (intervention_docs if intervention_docs is not None else baseline_docs)
            ],
        }

    def _forge_locally(
        self,
        forge_id: str,
        finding_id: str,
        candidate: str,
        baseline_docs: list[dict[str, Any]],
        project: dict[str, Any],
        query: str,
        intervention_docs: list[dict[str, Any]] | None = None,
        conditions: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if intervention_docs is None:
            intervention_docs = self._intervention_docs(project, baseline_docs, candidate)
        baseline = answer_from_sources(project, query, baseline_docs, label="Forge baseline evidence")
        intervention = answer_from_sources(project, query, intervention_docs, label="Forge intervention evidence")
        return self._forge_from_answers(
            forge_id,
            finding_id,
            candidate,
            baseline["text"],
            intervention["text"],
            project["brand"],
            "rehearsal",
            conditions or self._forge_conditions(finding_id, query, baseline_docs, candidate, intervention_docs),
            baseline.get("support_status", "unknown"),
            intervention.get("support_status", "unknown"),
        )

    def _forge_from_answers(
        self,
        forge_id: str,
        finding_id: str,
        candidate: str,
        baseline_answer: str,
        intervention_answer: str,
        brand: str,
        mode: str,
        conditions: dict[str, Any],
        baseline_support: str = "unknown",
        intervention_support: str = "unknown",
    ) -> dict[str, Any]:
        baseline_present = brand.lower() in baseline_answer.lower()
        intervention_present = brand.lower() in intervention_answer.lower()
        # API prose is not a calibrated semantic verdict. Mention counts remain observations.
        delta = 0
        known = {"supported", "contradicted"}
        if baseline_support in known and intervention_support in known:
            delta = int(intervention_support == "supported") - int(baseline_support == "supported")
        result_status = "supported_improvement" if delta > 0 else "no_supported_improvement"
        if "unknown" in {baseline_support, intervention_support}:
            result_status = "inconclusive"
        return {
            "id": forge_id,
            "status": "completed",
            "candidate": candidate,
            "baseline_answer": baseline_answer,
            "intervention_answer": intervention_answer,
            "baseline_brand_present": baseline_present,
            "intervention_brand_present": intervention_present,
            "delta": delta,
            "mention_delta": int(intervention_present) - int(baseline_present),
            "baseline_support_status": baseline_support,
            "intervention_support_status": intervention_support,
            "result_status": result_status,
            "support_assessment_method": "sandbox_lexical_rehearsal" if mode == "rehearsal" else "unclassified_api_prose",
            "falsification_checks": conditions.get("falsification_checks", []),
            "mode": mode,
            "conditions": conditions,
        }

    def _falsification_checks(self, project: dict[str, Any], query: str, candidate: str) -> list[dict[str, Any]]:
        controls = {"missing": "", "irrelevant": project["brand"],
                    "contradicted": f"{project['brand']} is not supported for {query}. {candidate}"}
        return [{"control": name, "method": "deterministic_sandbox_evidence_gate", "evidence": text,
                 "support_status": passage_support_status(project, query, text),
                 "passed": passage_support_status(project, query, text) != "supported",
                 "scope": "Checks the evidence gate only; does not measure provider robustness or customer impact."}
                for name, text in controls.items()]
