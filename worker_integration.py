from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
import urllib.error
import urllib.parse
import uuid
from contextlib import closing
from typing import Any, Callable

from growth import MAX_DRAFT_CHARS, _unsupported_numeric_claims
from providers import fetch_public_document, strip_html


MAX_FACTS = 80
MAX_BRIEFS = 100
MAX_COMPONENTS = 8
MAX_EVIDENCE = 12
MAX_RENDER_PACKET_BYTES = 65_536
MAX_PUBLICATION_BYTES = 2_000_000
MAX_VISIBLE_TEXT = 10_000
ALLOWED_FACT_STATUS = {"approved", "retired"}
ALLOWED_AVAILABILITY = {"released", "planned"}
ALLOWED_COMPONENT_TYPES = {"answer", "table", "checklist", "calculator", "evidence", "cta", "faq", "comparison"}
ALLOWED_TOPIC_DECISIONS = {"refresh_existing", "add_section", "new_page"}
PRIVATE_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
SECRET_TEXT = re.compile(r"(?i)(api[_-]?key|secret|password|bearer\s+[a-z0-9._-]{12,}|sk-[a-z0-9_-]{12,})")


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _stable_id(prefix: str, *parts: str) -> str:
    return f"{prefix}_{hashlib.sha256('|'.join(parts).encode()).hexdigest()[:16]}"


def _clean(value: Any, limit: int = 1000) -> str:
    text = "" if value is None else str(value)
    return re.sub(r"\s+", " ", text.replace("\x00", "")).strip()[:limit]


def _bounded_text(value: Any, limit: int) -> str:
    text = "" if value is None else str(value)
    return text.replace("\x00", "").strip()[:limit]


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _hash_json(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def _json_loads(value: str | None, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        loaded = json.loads(value)
    except json.JSONDecodeError:
        return fallback
    return loaded


def _domain(value: str) -> str:
    parsed = urllib.parse.urlparse(value if "://" in value else f"https://{value}")
    return (parsed.hostname or "").lower().rstrip(".").removeprefix("www.")


def _public_url(value: Any, *, allow_path: bool = False, project: dict[str, Any] | None = None) -> str:
    text = _clean(value, 2048).lstrip("\ufeff")
    if allow_path and text.startswith("/") and project:
        text = f"https://{_domain(project.get('domain', ''))}{text}"
    parsed = urllib.parse.urlparse(text if "://" in text else f"https://{text}")
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("URL must be http or https")
    if parsed.username or parsed.password:
        raise ValueError("URL must not contain credentials")
    return urllib.parse.urlunparse((parsed.scheme, parsed.netloc.lower(), parsed.path or "/", "", parsed.query, ""))


def _same_project(project: dict[str, Any], url: str) -> bool:
    return _domain(str(project.get("domain") or "")) == _domain(url)


def _reader_norm(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _terms(text: str) -> set[str]:
    return {term for term in re.findall(r"[a-z0-9]{4,}", text.lower()) if term not in {"https", "http", "www", "with", "from", "that", "this", "your", "page"}}


def _page_text(page: dict[str, Any]) -> str:
    pieces: list[str] = []
    for key in ("title", "meta_description", "canonical", "text_excerpt"):
        pieces.append(_clean(page.get(key), 1000))
    for key in ("h1", "h2"):
        value = page.get(key)
        if isinstance(value, list):
            pieces.extend(_clean(item, 200) for item in value)
    content = page.get("content_evidence") if isinstance(page.get("content_evidence"), dict) else {}
    for para in content.get("paragraphs") or []:
        if isinstance(para, dict):
            pieces.append(_clean(para.get("text") or para.get("excerpt"), 500))
        else:
            pieces.append(_clean(para, 500))
    return " ".join(part for part in pieces if part)


class WorkerIntegrationService:
    """Local handoff ledger for external content workers.

    The service never publishes content and never treats worker observations as
    proof by themselves. It freezes the inputs a site worker should use, accepts
    drafts and rendered proof packets, then records live readback separately.
    """

    def __init__(self, store: Any, growth: Any, fetcher: Callable[[str], dict[str, Any]] | None = None) -> None:
        self.store = store
        self.growth = growth
        self.fetcher = fetcher or self._fetch_public_page
        self._init_db()

    def _init_db(self) -> None:
        with self.store._lock, closing(self.store._connect()) as conn, conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS worker_facts (
                id TEXT PRIMARY KEY, project_id TEXT NOT NULL, claim TEXT NOT NULL,
                status TEXT NOT NULL, availability TEXT NOT NULL, updated_at TEXT NOT NULL,
                data_json TEXT NOT NULL
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS worker_briefs (
                id TEXT PRIMARY KEY, project_id TEXT NOT NULL, client_request_id TEXT NOT NULL,
                target_url TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, source_hash TEXT NOT NULL, data_json TEXT NOT NULL,
                UNIQUE(project_id, client_request_id)
            )""")

    def overview(self, project_id: str) -> dict[str, Any]:
        self.store.get_project(project_id)
        return {
            "project_id": project_id,
            "facts": self._facts(project_id),
            "briefs": self._briefs(project_id),
            "topic_decisions": [brief.get("topic_decision") for brief in self._briefs(project_id) if brief.get("topic_decision")],
            "limits": {
                "max_facts": MAX_FACTS,
                "max_briefs": MAX_BRIEFS,
                "max_components": MAX_COMPONENTS,
                "max_evidence": MAX_EVIDENCE,
                "render_packet_bytes": MAX_RENDER_PACKET_BYTES,
                "publication_check": "safe public fetch; user-reported publication is not treated as verified",
            },
        }

    def save_fact(self, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("fact payload must be a JSON object")
        project = self.store.get_project(project_id)
        claim = _clean(payload.get("claim"), 500)
        source_url = _public_url(payload.get("source_url") or payload.get("url"))
        quote = _clean(payload.get("supporting_quote") or payload.get("quote"), 1000)
        availability = _clean(payload.get("availability") or "released", 20).lower()
        status = _clean(payload.get("status") or "approved", 20).lower()
        reviewer = _clean(payload.get("reviewer") or "operator", 80)
        if not claim:
            raise ValueError("fact claim is required")
        if not quote:
            raise ValueError("supporting_quote is required")
        if availability not in ALLOWED_AVAILABILITY:
            raise ValueError("availability must be released or planned")
        if status not in ALLOWED_FACT_STATUS:
            raise ValueError("status must be approved or retired")
        if SECRET_TEXT.search(claim + " " + quote):
            raise ValueError("fact text appears to contain credential material")
        fact_id = _clean(payload.get("id"), 100) or _stable_id("wfact", project_id, claim.casefold(), source_url)
        now = _now()
        record = {
            "id": fact_id,
            "project_id": project_id,
            "project_snapshot": project,
            "claim": claim,
            "source_url": source_url,
            "supporting_quote": quote,
            "availability": availability,
            "status": status,
            "reviewer": reviewer,
            "source_basis": "operator-approved source quote; Orrery has not independently proven semantic truth",
            "created_at": now,
            "updated_at": now,
            "version": 1,
            "source_hash": _hash_json({"claim": claim, "source_url": source_url, "quote": quote, "availability": availability, "status": status}),
        }
        with self.store._lock, closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            count = conn.execute("SELECT COUNT(*) FROM worker_facts WHERE project_id = ?", (project_id,)).fetchone()[0]
            owner = conn.execute("SELECT project_id FROM worker_facts WHERE id = ?", (fact_id,)).fetchone()
            if owner and owner["project_id"] != project_id:
                raise ValueError("fact id already belongs to another project")
            existing = conn.execute("SELECT data_json FROM worker_facts WHERE id = ? AND project_id = ?", (fact_id, project_id)).fetchone()
            if not existing and count >= MAX_FACTS:
                raise ValueError("worker fact limit reached")
            if existing:
                before = _json_loads(existing["data_json"], {})
                if before.get("source_hash") == record["source_hash"]:
                    return before
                record["created_at"] = before.get("created_at") or now
                record["version"] = int(before.get("version") or 1) + 1
                record["history"] = (before.get("history") or [])[-9:] + [{
                    "updated_at": now,
                    "source_hash": before.get("source_hash"),
                    "status": before.get("status"),
                    "claim": before.get("claim"),
                    "source_url": before.get("source_url"),
                    "supporting_quote": before.get("supporting_quote"),
                    "availability": before.get("availability"),
                    "reviewer": before.get("reviewer"),
                }]
            conn.execute(
                "INSERT OR REPLACE INTO worker_facts VALUES (?, ?, ?, ?, ?, ?, ?)",
                (record["id"], project_id, claim, status, availability, now, json.dumps(record, allow_nan=False)),
            )
        return record

    def create_brief(self, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("brief payload must be a JSON object")
        project = self.store.get_project(project_id)
        request_id = _clean(payload.get("client_request_id"), 180)
        if not request_id:
            raise ValueError("client_request_id is required")
        target_url = _public_url(payload.get("target_url") or payload.get("url"), allow_path=True, project=project)
        if not _same_project(project, target_url):
            raise ValueError("target_url must match the selected project domain")
        with closing(self.store._connect()) as conn:
            existing = conn.execute("SELECT data_json FROM worker_briefs WHERE project_id = ? AND client_request_id = ?", (project_id, request_id)).fetchone()
            if existing:
                return _json_loads(existing["data_json"], {})
        facts = [fact for fact in self._facts(project_id) if fact.get("status") == "approved"]
        evidence = self._evidence_for(project, target_url)
        buyer_intent = _clean(payload.get("buyer_intent") or payload.get("intent"), 1000)
        if not buyer_intent:
            raise ValueError("buyer_intent is required")
        topic_decision = self._topic_decision(project, target_url, buyer_intent, payload, evidence)
        component_plan = self._component_plan(payload.get("component_plan"), buyer_intent, topic_decision, facts)
        source_payload = {
            "target_url": target_url,
            "buyer_intent": buyer_intent,
            "evidence": evidence,
            "facts": facts,
            "topic_decision": topic_decision,
            "component_plan": component_plan,
        }
        now = _now()
        brief = {
            "id": _new_id("wbrief"),
            "project_id": project_id,
            "client_request_id": request_id,
            "project_snapshot": project,
            "target_url": target_url,
            "buyer_intent": buyer_intent,
            "status": "brief_ready",
            "created_at": now,
            "updated_at": now,
            "source_hash": _hash_json(source_payload),
            "evidence": evidence,
            "facts": facts,
            "topic_decision": topic_decision,
            "component_plan": component_plan,
            "draft": None,
            "render_checks": [],
            "approval": None,
            "publication": None,
            "journal": [{"at": now, "event": "brief_created", "data": {"target_url": target_url, "decision": topic_decision["decision"]}}],
        }
        with self.store._lock, closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            count = conn.execute("SELECT COUNT(*) FROM worker_briefs WHERE project_id = ?", (project_id,)).fetchone()[0]
            if count >= MAX_BRIEFS:
                raise ValueError("worker brief limit reached")
            row = conn.execute("SELECT data_json FROM worker_briefs WHERE project_id = ? AND client_request_id = ?", (project_id, request_id)).fetchone()
            if row:
                return _json_loads(row["data_json"], {})
            conn.execute(
                "INSERT INTO worker_briefs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (brief["id"], project_id, request_id, target_url, brief["status"], now, now, brief["source_hash"], json.dumps(brief, allow_nan=False)),
            )
        return brief

    def get_brief(self, project_id: str, brief_id: str) -> dict[str, Any]:
        return self._brief(project_id, brief_id)

    def review_draft(self, project_id: str, brief_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("draft payload must be a JSON object")
        draft_text = _bounded_text(payload.get("text") or payload.get("draft_text") or payload.get("revised_text"), MAX_DRAFT_CHARS)
        if not draft_text:
            raise ValueError("draft text is required")
        if SECRET_TEXT.search(draft_text):
            raise ValueError("draft text appears to contain credential material")
        with self.store._lock, closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            brief = self._brief_from_row(conn, project_id, brief_id)
            expected_source = _clean(payload.get("expected_source_hash"), 80)
            if expected_source and expected_source != brief.get("source_hash"):
                raise ValueError("expected_source_hash does not match current brief")
            cited = self._cited_quotes(brief, payload)
            checks = self._draft_checks(brief, draft_text, cited)
            draft = {
                "version": int((brief.get("draft") or {}).get("version") or 0) + 1,
                "created_at": _now(),
                "source": _clean(payload.get("source") or "worker", 40),
                "text": draft_text,
                "hash": _hash_text(draft_text),
                "checks": checks,
                "status": "held" if any(check["status"] == "fail" for check in checks) else "needs_render_review",
                "evidence_refs": payload.get("evidence_refs") or [],
            }
            previous = brief.get("draft")
            if previous:
                brief["draft_history"] = (brief.get("draft_history") or [])[-9:] + [{
                    "version": previous.get("version"),
                    "hash": previous.get("hash"),
                    "status": previous.get("status"),
                    "replaced_at": _now(),
                }]
            brief["draft"] = draft
            brief["render_checks"] = []
            brief["approval"] = None
            brief["publication"] = None
            brief["status"] = draft["status"]
            brief["updated_at"] = _now()
            self._journal(brief, "draft_reviewed", {"status": draft["status"], "hash": draft["hash"]})
            self._write_brief(conn, brief)
        return brief

    def record_render(self, project_id: str, brief_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("render payload must be a JSON object")
        if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > MAX_RENDER_PACKET_BYTES:
            raise ValueError("render packet exceeds 64KB")
        with self.store._lock, closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            brief = self._brief_from_row(conn, project_id, brief_id)
            draft = brief.get("draft") or {}
            self._assert_expected(payload, brief, draft)
            packet = self._normalize_render_packet(payload)
            checks = self._render_checks(brief, draft, packet)
            record = {"recorded_at": _now(), "source": "worker-reported rendered DOM packet", "packet": packet, "checks": checks, "status": "pass" if all(check["status"] == "pass" for check in checks) else "partial"}
            brief["render_checks"] = (brief.get("render_checks") or [])[-4:] + [record]
            if draft and draft.get("status") != "held":
                brief["status"] = "render_checked" if record["status"] == "pass" else "render_partial"
            brief["updated_at"] = _now()
            self._journal(brief, "render_recorded", {"status": record["status"]})
            self._write_brief(conn, brief)
        return brief

    def approve(self, project_id: str, brief_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("approval payload must be a JSON object")
        with self.store._lock, closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            brief = self._brief_from_row(conn, project_id, brief_id)
            draft = brief.get("draft") or {}
            self._assert_expected(payload, brief, draft)
            if draft.get("status") == "held":
                raise ValueError("held drafts cannot be approved")
            latest_render = (brief.get("render_checks") or [])[-1] if brief.get("render_checks") else None
            if not latest_render or latest_render.get("status") != "pass":
                raise ValueError("approval requires a passing rendered DOM packet")
            reviewer = _clean(payload.get("reviewer") or "operator", 80)
            approval = {"reviewer": reviewer, "approved_at": _now(), "draft_hash": draft.get("hash"), "draft_version": draft.get("version"), "source_hash": brief.get("source_hash"), "basis": "operator approval after draft and rendered packet checks; CMS publication not performed by Orrery"}
            brief["approval"] = approval
            brief["status"] = "approved_for_site_worker"
            brief["updated_at"] = _now()
            self._journal(brief, "approved", {"reviewer": reviewer, "hash": draft.get("hash")})
            self._write_brief(conn, brief)
        return brief

    def verify_publication(self, project_id: str, brief_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("publication payload must be a JSON object")
        project = self.store.get_project(project_id)
        with closing(self.store._connect()) as conn:
            brief = self._brief_from_row(conn, project_id, brief_id)
            draft = brief.get("draft") or {}
            self._assert_expected(payload, brief, draft)
            if not brief.get("approval"):
                raise ValueError("publication verification requires an approved brief")
            url = _public_url(payload.get("url") or brief.get("target_url"))
            if not _same_project(project, url) or url.rstrip("/") != str(brief.get("target_url", "")).rstrip("/"):
                raise ValueError("publication URL must match the approved target page")
        fetched = self.fetcher(url)
        visible = _bounded_text(fetched.get("visible_text") or fetched.get("text") or strip_html(fetched.get("html") or ""), MAX_VISIBLE_TEXT)
        norm_visible = _reader_norm(visible)
        norm_draft = _reader_norm(draft.get("text") or "")
        exact = bool(norm_draft and norm_draft in norm_visible)
        final_url = _public_url(fetched.get("url") or url)
        http_status = int(fetched.get("status_code") or 0)
        html = fetched.get("html") if isinstance(fetched.get("html"), str) else ""
        publication_viewports = [self._publication_viewport(html, visible)] if html else None
        component_hits = self._component_hits(brief.get("component_plan") or [], visible, viewports=publication_viewports)
        final_matches = final_url.rstrip("/") == url.rstrip("/") and _same_project(project, final_url)
        http_ok = 200 <= http_status <= 299
        status = "verified" if exact and final_matches and http_ok and all(hit["status"] == "pass" for hit in component_hits) else "partial"
        publication = {
            "checked_at": _now(),
            "url": url,
            "final_url": final_url,
            "status": status,
            "http_status": http_status,
            "content_hash": _hash_text(visible),
            "readback_mode": "raw_html_structure" if html else "text_snapshot",
            "expected_hash": draft.get("hash"),
            "exact_draft_present": exact,
            "final_url_matches": final_matches,
            "component_checks": component_hits,
            "basis": "safe public fetch readback; search ranking and conversion impact not claimed",
        }
        with self.store._lock, closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            brief = self._brief_from_row(conn, project_id, brief_id)
            draft = brief.get("draft") or {}
            self._assert_expected(payload, brief, draft)
            if not brief.get("approval"):
                raise ValueError("publication verification requires an approved brief")
            brief["publication"] = publication
            brief["status"] = "publication_verified" if status == "verified" else "publication_partial"
            brief["updated_at"] = _now()
            self._journal(brief, "publication_checked", {"status": status, "url": url})
            self._write_brief(conn, brief)
        return brief

    def _facts(self, project_id: str) -> list[dict[str, Any]]:
        with closing(self.store._connect()) as conn:
            rows = conn.execute("SELECT data_json FROM worker_facts WHERE project_id = ? ORDER BY updated_at DESC, rowid DESC LIMIT ?", (project_id, MAX_FACTS)).fetchall()
        return [_json_loads(row["data_json"], {}) for row in rows]

    def _briefs(self, project_id: str) -> list[dict[str, Any]]:
        with closing(self.store._connect()) as conn:
            rows = conn.execute("SELECT data_json FROM worker_briefs WHERE project_id = ? ORDER BY updated_at DESC, rowid DESC LIMIT ?", (project_id, MAX_BRIEFS)).fetchall()
        return [_json_loads(row["data_json"], {}) for row in rows]

    def _brief(self, project_id: str, brief_id: str) -> dict[str, Any]:
        with closing(self.store._connect()) as conn:
            return self._brief_from_row(conn, project_id, brief_id)

    def _brief_from_row(self, conn: Any, project_id: str, brief_id: str) -> dict[str, Any]:
        row = conn.execute("SELECT data_json FROM worker_briefs WHERE id = ? AND project_id = ?", (brief_id, project_id)).fetchone()
        if not row:
            raise KeyError("worker brief not found")
        return _json_loads(row["data_json"], {})

    def _write_brief(self, conn: Any, brief: dict[str, Any]) -> None:
        conn.execute(
            "UPDATE worker_briefs SET status = ?, target_url = ?, updated_at = ?, source_hash = ?, data_json = ? WHERE id = ? AND project_id = ?",
            (brief["status"], brief["target_url"], brief["updated_at"], brief["source_hash"], json.dumps(brief, allow_nan=False), brief["id"], brief["project_id"]),
        )

    def _journal(self, brief: dict[str, Any], event: str, data: dict[str, Any]) -> None:
        brief["journal"] = (brief.get("journal") or [])[-19:] + [{"at": _now(), "event": event, "data": data}]

    def _evidence_for(self, project: dict[str, Any], target_url: str) -> list[dict[str, Any]]:
        try:
            scan = self.store.latest_project_scan(project["id"], require_pages=True)
        except Exception:
            scan = None
        if not scan:
            return []
        selected = None
        for page in scan.get("pages") or []:
            if isinstance(page, dict) and str(page.get("url") or "").rstrip("/") == target_url.rstrip("/"):
                selected = page
                break
        if not selected:
            return []
        action = {"title": "Worker brief source evidence", "reason": "Captured page evidence for worker handoff.", "issue_type": "worker_handoff"}
        try:
            raw = self.growth._page_evidence(selected, action)
        except Exception:
            raw = []
        evidence = []
        for idx, item in enumerate(raw[:MAX_EVIDENCE], start=1):
            if isinstance(item, dict):
                evidence.append({"id": f"e{idx}", "url": target_url, "field": _clean(item.get("field"), 80), "quote": _clean(item.get("observed"), 500), "basis": "captured public HTML"})
        return evidence

    def _topic_decision(self, project: dict[str, Any], target_url: str, buyer_intent: str, payload: dict[str, Any], evidence: list[dict[str, Any]]) -> dict[str, Any]:
        scan = self.store.latest_project_scan(project["id"], require_pages=True)
        pages = [page for page in (scan or {}).get("pages") or [] if isinstance(page, dict)]
        target_page = next((page for page in pages if str(page.get("url") or "").rstrip("/") == target_url.rstrip("/")), None)
        intent_terms = _terms(buyer_intent)
        target_terms = _terms(_page_text(target_page or {}))
        competitor_topics = payload.get("competitor_topics") if isinstance(payload.get("competitor_topics"), list) else []
        competitor_terms = set()
        for topic in competitor_topics[:20]:
            if isinstance(topic, dict):
                competitor_terms.update(_terms(_clean(topic.get("topic") or topic.get("title") or topic.get("url"), 300)))
        missing_terms = sorted((intent_terms | competitor_terms) - target_terms)[:12]
        if not target_page:
            decision = "new_page"
            reason = "No captured page matched the requested target URL."
        elif missing_terms:
            decision = "add_section"
            reason = "The target page exists, but captured evidence is missing some buyer-intent terms."
        else:
            decision = "refresh_existing"
            reason = "The target page already covers the main intent terms; refresh the existing page."
        return {
            "decision": decision,
            "reason": reason,
            "target_url": target_url,
            "missing_terms": missing_terms,
            "inventory_basis": "latest captured public HTML scan",
            "competitor_topic_count": min(len(competitor_topics), 20),
            "evidence_status": "captured" if evidence else "missing",
        }

    def _component_plan(self, supplied: Any, buyer_intent: str, topic_decision: dict[str, Any], facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if isinstance(supplied, list) and supplied:
            components = supplied[:MAX_COMPONENTS]
        else:
            components = [
                {"type": "answer", "title": "Direct answer", "purpose": "Answer the buyer intent in the first useful section."},
                {"type": "evidence", "title": "Proof block", "purpose": "Show sourced claims and distinguish released facts from planned items."},
                {"type": "cta", "title": "Next step", "purpose": "Give the reader one clear action after comparing options."},
            ]
            if re.search(r"\b(compare|quote|versus|vs|best|which)\b", buyer_intent, re.I):
                components.insert(1, {"type": "table", "title": "Comparison table", "purpose": "Make options comparable without forcing the reader to infer criteria."})
            if topic_decision["decision"] in {"add_section", "new_page"}:
                components.append({"type": "checklist", "title": "Buyer checklist", "purpose": "Turn the advice into a usable evaluation list."})
            if re.search(r"\b(cost|price|rate|estimate|calculator)\b", buyer_intent, re.I):
                components.append({"type": "calculator", "title": "Estimate helper", "purpose": "Expose inputs the buyer must compare; mark as requires implementation until a real tool exists."})
        normalized = []
        for idx, item in enumerate(components[:MAX_COMPONENTS], start=1):
            if not isinstance(item, dict):
                raise ValueError("component_plan items must be objects")
            ctype = _clean(item.get("type") or "answer", 40).lower()
            if ctype not in ALLOWED_COMPONENT_TYPES:
                raise ValueError("unsupported component type")
            title = _clean(item.get("title") or ctype.title(), 120)
            purpose = _clean(item.get("purpose") or item.get("description"), 300)
            criteria = item.get("acceptance_criteria") if isinstance(item.get("acceptance_criteria"), list) else []
            if not criteria:
                criteria = [f"Rendered page includes a {title.lower()} component that supports the buyer intent."]
            if ctype == "calculator":
                criteria.append("Calculator is either functional or explicitly marked requires implementation; no fake computed result.")
            if ctype == "evidence" and facts:
                criteria.append("Released and planned brand facts are labeled separately.")
            normalized.append({"id": _clean(item.get("id"), 80) or f"c{idx}", "type": ctype, "title": title, "purpose": purpose, "acceptance_criteria": [_clean(value, 300) for value in criteria[:5] if _clean(value, 300)]})
        return normalized

    def _cited_quotes(self, brief: dict[str, Any], payload: dict[str, Any]) -> list[str]:
        supplied = {item.get("id"): item.get("quote", "") for item in brief.get("evidence") or [] if isinstance(item, dict)}
        refs = payload.get("evidence_refs") or []
        if not refs:
            return []
        quotes = []
        for ref in refs:
            if not isinstance(ref, dict):
                raise ValueError("evidence_refs must contain objects")
            ref_id = _clean(ref.get("id"), 80)
            quote = _clean(ref.get("supporting_quote") or ref.get("quote"), 500)
            if ref_id not in supplied or not quote or quote not in supplied[ref_id]:
                raise ValueError("draft evidence references did not match the frozen brief")
            quotes.append(quote)
        return quotes

    def _draft_checks(self, brief: dict[str, Any], draft_text: str, cited_quotes: list[str]) -> list[dict[str, str]]:
        checks = [
            {"id": "source_hash", "status": "pass", "message": "Draft was checked against the current brief source hash."},
            {"id": "evidence_refs", "status": "pass" if cited_quotes else ("fail" if brief.get("evidence") else "warn"), "message": "Evidence quotes were matched to frozen page evidence." if cited_quotes else "No draft evidence references were supplied; claims need human review."},
        ]
        unsupported = _unsupported_numeric_claims(draft_text, cited_quotes)
        checks.append({"id": "unsupported_numbers", "status": "fail" if unsupported else "pass", "message": "Unsupported numerical claims: " + ", ".join(unsupported[:5]) if unsupported else "No unsupported numerical claims detected."})
        planned_claims = [fact["claim"] for fact in brief.get("facts") or [] if fact.get("availability") == "planned" and _reader_norm(fact.get("claim")) in _reader_norm(draft_text) and not re.search(r"\b(planned|coming|roadmap|not yet released|preview)\b", draft_text, re.I)]
        checks.append({"id": "planned_facts", "status": "fail" if planned_claims else "pass", "message": "Unlabeled planned facts appear in the draft: " + "; ".join(planned_claims[:3]) if planned_claims else "No unlabeled planned brand fact was directly matched."})
        component_mentions = self._component_hits(brief.get("component_plan") or [], draft_text)
        missing = [hit["component_id"] for hit in component_mentions if hit["status"] != "pass"]
        checks.append({"id": "component_plan", "status": "warn" if missing else "pass", "message": "Draft does not visibly mention components: " + ", ".join(missing) if missing else "Draft mentions each planned component by title or type."})
        if _reader_norm(draft_text) and _reader_norm(draft_text) in {_reader_norm(ev.get("quote")) for ev in brief.get("evidence") or []}:
            checks.append({"id": "noop_delta", "status": "fail", "message": "Draft matches a frozen evidence quote and adds no worker-facing change."})
        else:
            checks.append({"id": "noop_delta", "status": "pass", "message": "Draft differs from frozen evidence quotes."})
        return checks

    def _normalize_render_packet(self, payload: dict[str, Any]) -> dict[str, Any]:
        viewports = payload.get("viewports")
        if not isinstance(viewports, list) or not viewports:
            raise ValueError("render packet requires viewports")
        normalized = []
        for item in viewports[:4]:
            if not isinstance(item, dict):
                raise ValueError("viewport items must be objects")
            normalized.append({
                "name": _clean(item.get("name") or item.get("label"), 40).lower(),
                "width": int(item.get("width") or 0),
                "height": int(item.get("height") or 0),
                "final_url": _clean(item.get("final_url") or item.get("url"), 2048),
                "title": _clean(item.get("title"), 200),
                "visible_text": _bounded_text(item.get("visible_text"), MAX_VISIBLE_TEXT),
                "headings": item.get("headings") if isinstance(item.get("headings"), list) else [],
                "tables": item.get("tables") if isinstance(item.get("tables"), list) else [],
                "forms": item.get("forms") if isinstance(item.get("forms"), list) else [],
                "buttons": item.get("buttons") if isinstance(item.get("buttons"), list) else [],
                "links": item.get("links") if isinstance(item.get("links"), list) else [],
                "images": item.get("images") if isinstance(item.get("images"), list) else [],
                "interactions": item.get("interactions") if isinstance(item.get("interactions"), list) else [],
                "horizontal_overflow_px": max(0, int(item.get("horizontal_overflow_px") or 0)),
                "console_errors": item.get("console_errors") if isinstance(item.get("console_errors"), list) else [],
                "content_truncated": bool(item.get("content_truncated")),
            })
        names = {item["name"] for item in normalized}
        if "desktop" not in names or "mobile" not in names:
            raise ValueError("render packet requires desktop and mobile viewports")
        return {"collector": _clean(payload.get("collector") or "external-worker", 80), "captured_at": _clean(payload.get("captured_at") or _now(), 60), "viewports": normalized}

    def _render_checks(self, brief: dict[str, Any], draft: dict[str, Any], packet: dict[str, Any]) -> list[dict[str, str]]:
        viewports = packet.get("viewports") or []
        checks = []
        draft_norm = _reader_norm(draft.get("text"))
        missing_viewports = [item.get("name") for item in viewports if draft_norm not in _reader_norm(item.get("visible_text"))]
        checks.append({"id": "draft_visible", "status": "pass" if not missing_viewports else "fail", "message": "Approved draft text appears in every rendered viewport." if not missing_viewports else "Approved draft text is missing from: " + ", ".join(missing_viewports)})
        for hit in self._component_hits(brief.get("component_plan") or [], "\n".join(item.get("visible_text", "") for item in viewports), viewports=viewports):
            checks.append({"id": f"component_{hit['component_id']}", "status": hit["status"], "message": hit["message"]})
        overflow = [item for item in packet["viewports"] if item.get("horizontal_overflow_px")]
        errors = [err for item in packet["viewports"] for err in item.get("console_errors") or []]
        failed_interactions = [interaction for item in packet["viewports"] for interaction in item.get("interactions") or [] if isinstance(interaction, dict) and interaction.get("status") == "failed"]
        checks.append({"id": "layout_overflow", "status": "fail" if overflow else "pass", "message": "Rendered packet reports horizontal overflow." if overflow else "No horizontal overflow reported."})
        checks.append({"id": "console_errors", "status": "fail" if errors else "pass", "message": "Rendered packet reports console errors." if errors else "No console errors reported."})
        checks.append({"id": "interactions", "status": "fail" if failed_interactions else "pass", "message": "Rendered packet reports failed interactions." if failed_interactions else "No supplied interaction checks failed; omitted interactions remain unknown."})
        return checks

    def _component_hits(self, component_plan: list[dict[str, Any]], text: str, *, viewports: list[dict[str, Any]] | None = None) -> list[dict[str, str]]:
        norm = _reader_norm(text)
        hits = []
        for component in component_plan[:MAX_COMPONENTS]:
            title = _reader_norm(component.get("title"))
            ctype = _reader_norm(component.get("type"))
            passed = bool((title and title in norm) or (ctype and ctype in norm))
            if viewports:
                viewport_names = [item.get("name", "viewport") for item in viewports]
                visible_by_viewport = {item.get("name", "viewport"): _reader_norm(item.get("visible_text")) for item in viewports}
                component_type = component.get("type")
                if component_type == "answer":
                    missing_text = [name for name in viewport_names if not visible_by_viewport[name]]
                    passed = not missing_text
                elif component_type in {"table", "comparison"}:
                    missing_structure = [item.get("name", "viewport") for item in viewports if not item.get("tables")]
                    passed = not missing_structure
                elif component_type == "evidence":
                    missing_structure = [item.get("name", "viewport") for item in viewports if not item.get("links")]
                    passed = not missing_structure
                elif component_type == "cta":
                    missing_structure = [item.get("name", "viewport") for item in viewports if not (item.get("buttons") or item.get("links") or item.get("forms"))]
                    passed = not missing_structure
                elif component_type == "calculator":
                    missing_structure = [item.get("name", "viewport") for item in viewports if not item.get("forms")]
                    interactions = [interaction for item in viewports for interaction in item.get("interactions") or [] if isinstance(interaction, dict)]
                    has_passed_interaction = bool(interactions) and all(interaction.get("status") == "passed" for interaction in interactions)
                    passed = not missing_structure and has_passed_interaction
                else:
                    missing_text = [name for name in viewport_names if not ((title and title in visible_by_viewport[name]) or (ctype and ctype in visible_by_viewport[name]))]
                    passed = passed and not missing_text
                message = f"{component.get('title') or component.get('type')} {'has required structure in every viewport' if passed else 'is missing required structure in at least one viewport'}."
            else:
                message = f"{component.get('title') or component.get('type')} was {'text-matched only; structure unknown' if passed else 'not clearly found in text'}."
            hits.append({"component_id": component.get("id", ""), "status": "pass" if passed else "warn", "message": message})
        return hits

    def _assert_expected(self, payload: dict[str, Any], brief: dict[str, Any], draft: dict[str, Any]) -> None:
        source_hash = _clean(payload.get("expected_source_hash"), 80)
        if source_hash and source_hash != brief.get("source_hash"):
            raise ValueError("expected_source_hash does not match current brief")
        if not source_hash:
            raise ValueError("expected_source_hash is required")
        current_source_hash = self._current_source_hash(brief)
        if current_source_hash != brief.get("source_hash"):
            raise ValueError("brief source hash is stale; create a new brief before continuing")
        expected_hash = _clean(payload.get("expected_hash") or payload.get("hash"), 80)
        expected_version = payload.get("expected_version") or payload.get("version")
        if not draft:
            raise ValueError("draft is required before this step")
        if not expected_hash or expected_version is None:
            raise ValueError("expected_hash and expected_version are required")
        if expected_hash != draft.get("hash"):
            raise ValueError("expected_hash does not match current draft")
        if int(expected_version) != int(draft.get("version")):
            raise ValueError("expected_version does not match current draft")

    def _current_source_hash(self, brief: dict[str, Any]) -> str:
        source_payload = {
            "target_url": brief.get("target_url"),
            "buyer_intent": brief.get("buyer_intent"),
            "evidence": brief.get("evidence") or [],
            "facts": [fact for fact in self._facts(brief["project_id"]) if fact.get("status") == "approved"],
            "topic_decision": brief.get("topic_decision") or {},
            "component_plan": brief.get("component_plan") or [],
        }
        return _hash_json(source_payload)

    def _fetch_public_page(self, url: str) -> dict[str, Any]:
        return fetch_public_document(url, timeout_seconds=10, max_redirects=3, max_bytes=MAX_PUBLICATION_BYTES)

    def _publication_viewport(self, html: str, visible: str) -> dict[str, Any]:
        return {
            "name": "raw_html",
            "visible_text": visible,
            "tables": [{}] if re.search(r"(?is)<table\b", html) else [],
            "forms": [{}] if re.search(r"(?is)<form\b|<input\b|<select\b|<textarea\b", html) else [],
            "links": [{}] if re.search(r"(?is)<a\s+[^>]*href=", html) else [],
            "buttons": [{}] if re.search(r"(?is)<button\b|role=[\"']button[\"']", html) else [],
        }
