"""Deterministic cross-property synthesis from saved Orrery evidence."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


IMPACT = {"critical": 4, "high": 4, "medium": 3, "warning": 3, "low": 2, "info": 1}
CONFIDENCE = {"high": 3, "medium": 2, "low": 1}
EFFORT = {"low": 3, "medium": 2, "high": 1}


def _host(value: str) -> str:
    parsed = urlparse(value if "://" in value else "https://" + value)
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or host in {"localhost", "127.0.0.1"}:
        raise ValueError("each property requires a public canonical_domain")
    return host.removeprefix("www.")


def _evidence_id(scan: dict[str, Any]) -> str:
    if str(scan.get("id") or "").strip():
        return str(scan["id"]).strip()
    digest = hashlib.sha256(json.dumps(scan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]
    return "scan_" + digest


def _workstream(finding: dict[str, Any]) -> str:
    category = str(finding.get("category") or "").lower()
    title = str(finding.get("title") or "").lower()
    if category in {"schema", "technical"}:
        return "technical_seo"
    if any(term in title for term in ("author", "trust", "entity", "citation")):
        return "entity_authority"
    if any(term in title for term in ("link", "navigation", "orphan")):
        return "internal_linking"
    return "on_page_content"


def _priority(action: dict[str, Any]) -> int:
    dependency_penalty = 1 if action.get("dependencies") else 0
    return IMPACT[action["impact"]] * CONFIDENCE[action["confidence"]] + EFFORT[action["effort"]] - dependency_penalty


def build_portfolio_audit(payload: dict[str, Any]) -> dict[str, Any]:
    """Build an evidence-only packet for authority/SEO pod and operator review."""
    properties = payload.get("properties")
    if not isinstance(properties, list) or not properties:
        raise ValueError("properties must be a non-empty list")
    normalized: list[dict[str, Any]] = []
    actions: list[dict[str, Any]] = []
    evidence_ids: list[str] = []
    seen_domains: set[str] = set()
    for item in properties:
        if not isinstance(item, dict):
            raise ValueError("each property must be an object")
        name = str(item.get("name") or "").strip()
        domain = _host(str(item.get("canonical_domain") or ""))
        if not name or domain in seen_domains:
            raise ValueError("properties require a name and unique canonical_domain")
        seen_domains.add(domain)
        repository = str(item.get("owning_repository") or "").strip() or None
        owner_status = "resolved" if repository else str(item.get("owner_status") or "").strip()
        if owner_status not in {"resolved", "unresolved"} or (owner_status == "resolved" and not repository):
            raise ValueError(f"{domain} requires owning_repository or owner_status=unresolved")
        scan = item.get("scan")
        if not isinstance(scan, dict) or not scan.get("created_at"):
            raise ValueError(f"{domain} requires a saved scan with created_at")
        scan_host = _host(str(scan.get("url") or ""))
        if scan_host != domain:
            raise ValueError(f"scan domain {scan_host} does not match {domain}")
        eid = _evidence_id(scan)
        evidence_ids.append(eid)
        queries = [str(q).strip() for q in item.get("priority_queries", []) if str(q).strip()]
        competitors = [str(c).strip() for c in item.get("competitors", []) if str(c).strip()]
        ai_observations = item.get("ai_observations") or []
        if not isinstance(ai_observations, list):
            raise ValueError("ai_observations must be a list")
        observed_queries = set()
        for observation in ai_observations:
            required = ("query", "surface", "observed_at", "evidence_urls")
            if not isinstance(observation, dict) or any(not observation.get(key) for key in required):
                raise ValueError("AI observations require query, surface, observed_at, and evidence_urls")
            observed_queries.add(str(observation["query"]).strip())
        supplemental = item.get("observations") or []
        if not isinstance(supplemental, list):
            raise ValueError("observations must be a list")
        for observation in supplemental:
            if not isinstance(observation, dict) or not observation.get("observed_at") or not observation.get("evidence"):
                raise ValueError("observations require observed_at and evidence")
        for finding in list(scan.get("findings") or []) + supplemental:
            evidence = finding.get("evidence") or []
            if not evidence:
                continue
            impact = str(finding.get("severity") or "low").lower()
            impact = impact if impact in IMPACT else "low"
            effort = str(finding.get("effort") or "medium").lower()
            effort = effort if effort in EFFORT else "medium"
            confidence = "high" if finding.get("status") in {"verified_observation", "supported_observation"} else "low"
            action = {
                "property": name, "canonical_domain": domain, "owning_repository": repository,
                "owner_status": owner_status, "evidence_id": eid, "workstream": _workstream(finding),
                "title": str(finding.get("title") or "Observed site issue"), "severity": impact,
                "impact": impact, "confidence": confidence, "effort": effort,
                "dependencies": list(finding.get("dependencies") or []), "evidence": evidence,
                "recommendation": str(finding.get("proposed_action") or "Review the captured observation."),
                "verification": str(finding.get("verification_plan") or "Re-run the saved-site audit."),
                "impact_status": str(finding.get("impact_status") or "unmeasured"),
                "observation_timestamp": finding.get("observed_at") or scan["created_at"],
                "evidence_kind": finding.get("evidence_kind") or "orrery_public_html_scan",
            }
            action["priority_score"] = _priority(action)
            actions.append(action)
        normalized.append({
            "name": name, "canonical_domain": domain, "owning_repository": repository,
            "owner_status": owner_status, "observation_timestamp": scan["created_at"],
            "evidence_id": eid, "collection_mode": scan.get("collection_mode", "public-html"),
            "priority_queries": queries, "competitors": competitors,
            "ai_query_coverage": {"bounded_queries": queries, "observed": sorted(observed_queries),
                                  "unobserved": [q for q in queries if q not in observed_queries]},
            "assessment_gaps": {
                "crawl_and_canonicals": "see_saved_scan_findings_and_coverage",
                "robots_and_sitemaps": "see_saved_scan_resources_and_coverage",
                "indexation": "unknown_without_search_console_or_live_index_check",
                "mobile_performance": "unknown_without_field_or_lighthouse_evidence",
                "metadata_headings_content": "see_saved_scan_pages_and_findings",
                "internal_linking": "see_saved_scan_pages_and_findings",
                "entity_and_e_e_a_t": "requires_manual_and_independent_source_review",
                "topical_gaps": "requires_bounded_query_and_competitor_evidence",
                "rendered_structured_data": "unknown_without_browser_or_rich_results_evidence",
                "ai_bot_access": "unknown_without_explicit_user_agent_fetch_evidence",
                "answer_extractability": "requires_captured_passage_review",
                "backlinks": "unknown_without_supplied_backlink_evidence",
                "off_site_citation_opportunities": "requires_independent_source_evidence",
                "customer_outcomes": "unknown_without_supplied_analytics",
                "ai_citations": "observed_bounded_set" if ai_observations else "not_measured",
            },
            "scan_scope": {"status": scan.get("status"), "coverage": scan.get("coverage"),
                           "warnings": scan.get("warnings") or []}, "ai_observations": ai_observations,
        })
    actions.sort(key=lambda action: (-action["priority_score"], action["canonical_domain"], action["title"]))
    for index, action in enumerate(actions, 1):
        action["rank"] = index
        action["priority_class"] = ("blocking_defect" if action["severity"] in {"critical", "high"}
                                    else "quick_win" if action["effort"] == "low"
                                    else "authority_investment" if action["workstream"] == "entity_authority"
                                    else "long_term_content_opportunity")
        action["issue_draft_status"] = "ready_for_operator_review" if action["owning_repository"] else "blocked_unresolved_repository"
    issue_drafts = []
    for prop in normalized:
        property_actions = [action for action in actions if action["canonical_domain"] == prop["canonical_domain"]]
        if not prop["owning_repository"] or not property_actions:
            continue
        issue_drafts.append({
            "repository": prop["owning_repository"],
            "property": prop["name"],
            "status": "draft_for_operator_review",
            "title": f"SEO: implement prioritized fixes for {prop['name']}",
            "body": {
                "evidence_id": prop["evidence_id"],
                "canonical_domain": prop["canonical_domain"],
                "actions": [{key: action[key] for key in ("rank", "title", "recommendation", "verification", "evidence")}
                            for action in property_actions],
                "guardrail": "Do not publish or deploy until the operator approves this draft.",
            },
        })
    return {
        "schema_version": 1, "target_pod": "authority-seo-pod",
        "synthesis_status": "awaiting_pod_and_operator_review",
        "domain_list": [item["canonical_domain"] for item in normalized], "evidence_ids": evidence_ids,
        "properties": normalized, "priority_matrix": actions,
        "issue_drafts": issue_drafts,
        "issue_creation": "not_performed; drafts require operator review",
        "evidence_boundaries": [
            "Public raw-HTML scans do not prove indexing, rendered schema, performance, or AI citations.",
            "No Search Console, analytics, backlink, paid-tool, or customer-outcome data was inferred.",
            "Recommendations and expected impact are proposals; observed impact remains unmeasured.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a bounded Orrery portfolio audit packet.")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    rendered = json.dumps(build_portfolio_audit(json.loads(args.manifest.read_text(encoding="utf-8"))), indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
