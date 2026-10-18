from __future__ import annotations

import datetime as dt
import hashlib
import ipaddress
import json
import re
import sqlite3
import urllib.error
import urllib.parse
import uuid
from contextlib import closing, nullcontext
from html.parser import HTMLParser
from typing import Any, Callable

from growth import MAX_DRAFT_CHARS, _unsupported_numeric_claims
from providers import fetch_public_document, strip_html


MAX_EVIDENCE_GAPS = 40
MAX_GAP_SOURCES = 10
MAX_GAP_REQUEST_RECEIPTS = 20
EVIDENCE_TYPES = {"case_study", "capability", "comparison", "award", "research"}
SOURCE_RELATIONSHIPS = {"owned", "controlled", "customer_partner", "sponsored", "independent_editorial", "unknown"}
SOURCE_STANCES = {"support", "contradict", "unknown"}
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


def _gap_text(value: Any, name: str, limit: int, *, required: bool = False) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"{name} must be text of at most {limit} characters")
    text = _clean(value, limit)
    if required and not text:
        raise ValueError(f"{name} is required")
    if SECRET_TEXT.search(text):
        raise ValueError(f"{name} appears to contain credential material")
    return text


def _gap_enum(value: Any, choices: set[str], name: str) -> str:
    if not isinstance(value, str) or value not in choices:
        raise ValueError(f"unsupported {name}")
    return value


def _evidence_url(value: Any, *, project: dict[str, Any] | None = None) -> str:
    text = _gap_text(value, "URL", 2048, required=True)
    url = _public_url(text, allow_path=project is not None, project=project)
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError("URL has an invalid port") from exc
    if host in PRIVATE_HOSTS or host.endswith((".localhost", ".local", ".internal")) or "." not in host and ":" not in host:
        raise ValueError("URL must have a public hostname or public IP literal")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*", host) or host.startswith("0x") or all(part.isdigit() for part in host.split(".")):
            raise ValueError("URL has an invalid public hostname")
    else:
        if not address.is_global:
            raise ValueError("URL must not use a private or reserved IP literal")
    for name, _ in urllib.parse.parse_qsl(parsed.query):
        if re.search(r"(?i)(token|credential|password|secret|api.?key|signature|authorization|access.?key)", name) or name.casefold() in {"key", "auth", "jwt", "sig"}:
            raise ValueError("URL must not contain credentials")
    if SECRET_TEXT.search(urllib.parse.unquote(url)):
        raise ValueError("URL appears to contain credential material")
    return url


def _gap_source(value: Any) -> dict[str, Any]:
    allowed = {"source_url", "supporting_quote", "relationship", "stance", "publisher_group", "origin_group", "date"}
    if not isinstance(value, dict) or set(value) - allowed:
        raise ValueError("sources must contain objects with supported fields")
    source = {"source_url": _evidence_url(value.get("source_url")),
              "supporting_quote": _gap_text(value.get("supporting_quote"), "supporting_quote", 2000, required=True),
              "relationship": _gap_enum(value.get("relationship", "unknown"), SOURCE_RELATIONSHIPS, "relationship"),
              "stance": _gap_enum(value.get("stance", "unknown"), SOURCE_STANCES, "stance")}
    for key in ("publisher_group", "origin_group"):
        source[key] = _gap_text(value.get(key), key, 200)
    date = value.get("date")
    if date not in (None, ""):
        if not isinstance(date, str) or len(date) > 80 or not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)?)?", date):
            raise ValueError("source date must be an ISO date or datetime")
        try:
            dt.datetime.fromisoformat(date.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("source date must be a valid ISO date or datetime") from exc
        source["date"] = date
    else:
        source["date"] = None
    return source


def _gap_assessment(sources: list[dict[str, Any]], *, project_domain: str) -> dict[str, Any]:
    # Connected components prevent quote -> owner -> origin syndication chains
    # from being presented as multiple independent confirmations.
    parents = list(range(len(sources)))

    def root(index: int) -> int:
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    seen: dict[tuple[str, str], int] = {}
    for index, source in enumerate(sources):
        keys = [("host", _domain(source["source_url"])), ("quote", re.sub(r"[\W_]+", " ", source["supporting_quote"].casefold()).strip())]
        keys.extend(("group", _clean(source.get(key), 200).casefold()) for key in ("publisher_group", "origin_group"))
        for kind, value in keys:
            if not value:
                continue
            if (kind, value) in seen:
                parents[root(index)] = root(seen[(kind, value)])
            else:
                seen[(kind, value)] = index
    groups: dict[int, list[int]] = {}
    for index in range(len(sources)):
        groups.setdefault(root(index), []).append(index)
    independent_groups = sum(any(sources[index]["relationship"] == "independent_editorial" and sources[index]["stance"] == "support" for index in indexes)
                             and not any(sources[index]["relationship"] in {"owned", "controlled", "customer_partner", "sponsored"}
                                         or _domain(sources[index]["source_url"]) == project_domain
                                         or _domain(sources[index]["source_url"]).endswith("." + project_domain)
                                         for index in indexes)
                             for indexes in groups.values())
    status = "no_sources" if not sources else "contradicted" if any(item["stance"] == "contradict" for item in sources) else "evidence_recorded" if independent_groups else "needs_independent_evidence"
    return {"status": status, "metrics": {"source_count": len(sources), "distinct_declared_groups": len(groups), "independent_editorial_groups": independent_groups,
            "basis": "distinct declared groups; ownership, independence, stance and semantic truth unverified",
            "groups": [{"source_indexes": indexes} for indexes in groups.values()]}}


def _publisher_recommendation(evidence_type: str) -> dict[str, Any]:
    choices = {
        "case_study": ("Customer or partner with direct experience", "Attributed customer case study", "A scoped outcome needs a named participant and context.", "Customer permission, baseline, timeframe and attributable outcome"),
        "capability": ("Relevant specialist or trade publication", "Documented capability demonstration", "Capability claims benefit from observable behavior and clear limitations.", "Reproducible demonstration, supported scope and limitations"),
        "comparison": ("Editorial publication with a relevant comparison methodology", "Criteria-led comparison", "A buyer comparison needs consistent criteria and disclosed relationships.", "Comparable alternatives, consistent criteria, dates and relationship disclosures"),
        "award": ("Award organizer or relevant trade publication", "Award record with methodology", "An award claim needs a traceable awarding body and exact scope.", "Award title, awarding body, year, eligibility and selection criteria"),
        "research": ("Research institution or specialist journal", "Methods-led research report", "Research claims need inspectable methods and bounded conclusions.", "Methods, sample, dates, data provenance and limitations"),
    }
    publisher, format_name, why, needed = choices[evidence_type]
    return {"publisher_type": publisher, "format": format_name, "why": why, "evidence_needed": needed,
            "acceptance_criteria": ["Source directly addresses the criterion and qualified claim.", "Quote and attribution are traceable; date and relationships are disclosed.", "Operator reviews semantic adequacy before approving any draft fact."],
            "basis": "publisher-fit heuristic; no publisher, placement or engine citation established"}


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
            conn.execute("""CREATE TABLE IF NOT EXISTS worker_evidence_gaps (
                id TEXT PRIMARY KEY, project_id TEXT NOT NULL, data_json TEXT NOT NULL
            )""")

    def evidence_gap_overview(self, project_id: str) -> dict[str, Any]:
        self.store.get_project(project_id)
        with closing(self.store._connect()) as conn:
            rows = conn.execute("SELECT data_json FROM worker_evidence_gaps WHERE project_id = ? ORDER BY id", (project_id,)).fetchall()
        return {"project_id": project_id, "gaps": [self._gap_view(_json_loads(row["data_json"], {})) for row in rows],
                "limits": {"max_gaps": MAX_EVIDENCE_GAPS, "max_sources": MAX_GAP_SOURCES, "request_receipt_retention": MAX_GAP_REQUEST_RECEIPTS, "basis": "operator-reported; no fetching or engine citation observation"}}

    def _gap_view(self, record: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in record.items() if key != "request_receipts"}

    def _gap_from_row(self, conn: Any, project_id: str, gap_id: str) -> dict[str, Any]:
        row = conn.execute("SELECT project_id, data_json FROM worker_evidence_gaps WHERE id = ?", (gap_id,)).fetchone()
        if not row or row["project_id"] != project_id:
            raise ValueError("evidence gap not found in selected project")
        return _json_loads(row["data_json"], {})

    def save_evidence_gap(self, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("evidence gap payload must be a JSON object")
        allowed = {"id", "project_id", "request_id", "expected_version", "target_url", "buyer_intent", "criterion", "claim", "qualification", "evidence_type", "sources"}
        if set(payload) - allowed:
            raise ValueError("unsupported evidence gap fields: " + ", ".join(sorted(set(payload) - allowed)))
        if "project_id" in payload and payload["project_id"] != project_id:
            raise ValueError("project_id must match selected project")
        project = self.store.get_project(project_id)
        content = {key: _gap_text(payload.get(key), key, limit, required=key != "qualification") for key, limit in (("buyer_intent", 1000), ("criterion", 1000), ("claim", 1000), ("qualification", 2000))}
        content["target_url"] = _evidence_url(payload.get("target_url"), project=project)
        if not _same_project(project, content["target_url"]):
            raise ValueError("target_url must match the selected project domain")
        content["evidence_type"] = _gap_enum(payload.get("evidence_type", "capability"), EVIDENCE_TYPES, "evidence_type")
        sources = payload.get("sources", [])
        if not isinstance(sources, list) or len(sources) > MAX_GAP_SOURCES:
            raise ValueError("sources must be a list of at most 10 objects")
        content["sources"] = [_gap_source(item) for item in sources]
        content_hash = _hash_json(content)
        request_id = _gap_text(payload.get("request_id"), "request_id", 180)
        gap_id = _gap_text(payload.get("id"), "id", 100) or _stable_id("wgap", project_id, request_id or content_hash)
        now = _now()
        with self.store._lock, closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT project_id, data_json FROM worker_evidence_gaps WHERE id = ?", (gap_id,)).fetchone()
            if row and row["project_id"] != project_id:
                raise ValueError("evidence gap id already belongs to another project")
            before = _json_loads(row["data_json"], {}) if row else {}
            # A request token is scoped to the project, including explicitly supplied gap IDs.
            if request_id:
                for candidate in conn.execute("SELECT data_json FROM worker_evidence_gaps WHERE project_id = ?", (project_id,)):
                    previous = _json_loads(candidate["data_json"], {})
                    receipt = previous.get("request_receipts", {}).get(request_id)
                    if receipt:
                        if (payload.get("id") and previous["id"] != gap_id) or receipt["source_hash"] != content_hash:
                            raise ValueError("request_id already used for different evidence gap content")
                        return receipt["record"]
            expected = payload.get("expected_version")
            if expected is not None and (type(expected) is not int or expected < 1):
                raise ValueError("expected_version must be a positive integer")
            if before and before.get("source_hash") == content_hash:
                if request_id:
                    before.setdefault("request_receipts", {})[request_id] = {"source_hash": content_hash, "record": self._gap_view(before)}
                    before["request_receipts"] = dict(list(before["request_receipts"].items())[-MAX_GAP_REQUEST_RECEIPTS:])
                    conn.execute("UPDATE worker_evidence_gaps SET data_json = ? WHERE id = ?", (json.dumps(before, allow_nan=False), gap_id))
                return self._gap_view(before)
            if before and expected != before["version"]:
                raise ValueError("expected_version does not match current evidence gap")
            if not before and expected is not None:
                raise ValueError("expected_version requires an existing evidence gap")
            if not before and conn.execute("SELECT COUNT(*) FROM worker_evidence_gaps WHERE project_id = ?", (project_id,)).fetchone()[0] >= MAX_EVIDENCE_GAPS:
                raise ValueError("evidence gap limit reached")
            record = {**content, "id": gap_id, "project_id": project_id, "version": before.get("version", 0) + 1,
                      "source_hash": content_hash, "created_at": before.get("created_at", now), "updated_at": now,
                      "basis": "operator-reported", "semantic_adequacy": "unverified",
                      "history": (before.get("history", []) + [self._gap_view(before)])[-10:] if before else []}
            # History is a bounded frozen snapshot, not a recursively nested ledger.
            for snapshot in record["history"]:
                snapshot.pop("history", None)
            record.update(_gap_assessment(content["sources"], project_domain=_domain(project["domain"])))
            record["recommendation"] = _publisher_recommendation(content["evidence_type"])
            record["request_receipts"] = dict(before.get("request_receipts", {}))
            if request_id:
                record["request_receipts"][request_id] = {"source_hash": content_hash, "record": self._gap_view(record)}
            record["request_receipts"] = dict(list(record["request_receipts"].items())[-MAX_GAP_REQUEST_RECEIPTS:])
            conn.execute("INSERT OR REPLACE INTO worker_evidence_gaps VALUES (?, ?, ?)", (gap_id, project_id, json.dumps(record, allow_nan=False)))
        return self._gap_view(record)

    def prepare_evidence_brief(self, project_id: str, gap_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("brief payload must be a JSON object")
        self.store.get_project(project_id)
        # Freeze the gap and insert its brief under one SQLite write transaction.
        # Other service instances cannot change the version between these operations.
        with self.store._lock, closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            gap = self._gap_view(self._gap_from_row(conn, project_id, gap_id))
            if type(payload.get("expected_version")) is not int or payload["expected_version"] != gap["version"]:
                raise ValueError("expected_version does not match current evidence gap")
            return self.create_brief(project_id, {"client_request_id": f"evidence-gap:{gap_id}:v{gap['version']}", "target_url": gap["target_url"], "buyer_intent": gap["buyer_intent"]}, _gap=gap, _conn=conn)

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

    def create_brief(self, project_id: str, payload: dict[str, Any], *, _gap: dict[str, Any] | None = None, _conn: Any = None) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("brief payload must be a JSON object")
        project = self.store.get_project(project_id)
        request_id = _clean(payload.get("client_request_id"), 180)
        if not request_id:
            raise ValueError("client_request_id is required")
        if _gap is None and request_id.startswith("evidence-gap:"):
            raise ValueError("client_request_id uses the reserved evidence-gap namespace")
        target_url = _public_url(payload.get("target_url") or payload.get("url"), allow_path=True, project=project)
        if not _same_project(project, target_url):
            raise ValueError("target_url must match the selected project domain")
        with (closing(self.store._connect()) if _conn is None else nullcontext(_conn)) as conn:
            existing = conn.execute("SELECT data_json FROM worker_briefs WHERE project_id = ? AND client_request_id = ?", (project_id, request_id)).fetchone()
            if existing:
                frozen = _json_loads(existing["data_json"], {})
                if _gap is not None:
                    expected_gap = {key: _gap[key] for key in ("id", "version", "source_hash")}
                    binding = (frozen.get("source_binding") or {}).get("evidence_gap")
                    request = frozen.get("evidence_request") or {}
                    if binding != expected_gap or any(request.get(key) != _gap[key] for key in ("id", "version", "source_hash", "target_url")) or frozen.get("target_url") != _gap["target_url"]:
                        raise ValueError("reserved evidence brief request id conflicts with the frozen evidence gap")
                return self._with_applicability(frozen)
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
        if _gap is not None:
            source_payload.update({"evidence_request": _gap, "external_evidence": _gap["sources"]})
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
            "source_binding": self._source_binding(project, target_url, facts, payload),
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
        if _gap is not None:
            brief["evidence_request"] = _gap
            brief["external_evidence"] = [{**item, "id": f"gap-source-{index + 1}", "basis": "operator-reported draft reference; semantic adequacy unverified"} for index, item in enumerate(_gap["sources"])]
            brief["source_binding"]["evidence_gap"] = {"id": _gap["id"], "version": _gap["version"], "source_hash": _gap["source_hash"]}
        with self.store._lock, (closing(self.store._connect()) if _conn is None else nullcontext(_conn)) as conn, (conn if _conn is None else nullcontext()):
            if _conn is None:
                conn.execute("BEGIN IMMEDIATE")
            count = conn.execute("SELECT COUNT(*) FROM worker_briefs WHERE project_id = ?", (project_id,)).fetchone()[0]
            if count >= MAX_BRIEFS:
                raise ValueError("worker brief limit reached")
            row = conn.execute("SELECT data_json FROM worker_briefs WHERE project_id = ? AND client_request_id = ?", (project_id, request_id)).fetchone()
            if row:
                return self._with_applicability(_json_loads(row["data_json"], {}))
            conn.execute(
                "INSERT INTO worker_briefs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (brief["id"], project_id, request_id, target_url, brief["status"], now, now, brief["source_hash"], json.dumps({key: value for key, value in brief.items() if key != "applicability"}, allow_nan=False)),
            )
        return self._with_applicability(brief)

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
            self._assert_applicable(brief)
            expected_source = _clean(payload.get("expected_source_hash"), 80)
            if expected_source and expected_source != brief.get("source_hash"):
                raise ValueError("expected_source_hash does not match current brief")
            cited = self._cited_quotes(brief, payload)
            refs = self._normalize_refs(payload.get("evidence_refs") or [])
            source = _clean(payload.get("source") or "worker", 40)
            previous = brief.get("draft") or {}
            if previous and previous.get("text") == draft_text and previous.get("source") == source and self._normalize_refs(previous.get("evidence_refs") or []) == refs:
                return self._with_applicability(brief)
            checks = self._draft_checks(brief, draft_text, cited)
            draft = {
                "version": int((brief.get("draft") or {}).get("version") or 0) + 1,
                "created_at": _now(),
                "source": source,
                "text": draft_text,
                "hash": _hash_text(draft_text),
                "checks": checks,
                "status": "held" if any(check["status"] == "fail" for check in checks) else "needs_render_review",
                "evidence_refs": refs,
            }
            previous = brief.get("draft")
            if previous:
                brief["draft_history"] = (brief.get("draft_history") or [])[-9:] + [{
                    "version": previous.get("version"),
                    "hash": previous.get("hash"),
                    "status": previous.get("status"),
                    "replaced_at": _now(),
                }]
            candidate = {**brief, "draft": draft}
            self._assert_applicable(candidate)
            brief["draft"] = draft
            brief["render_checks"] = []
            brief["live_render_checks"] = []
            brief["approval"] = None
            brief["publication"] = None
            brief["status"] = draft["status"]
            brief["updated_at"] = _now()
            self._journal(brief, "draft_reviewed", {"status": draft["status"], "hash": draft["hash"]})
            self._write_brief(conn, brief)
        return self._with_applicability(brief)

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
            record = {"recorded_at": _now(), "completeness_status": "pass" if all(check["status"] == "pass" for check in checks if check["id"].startswith("component_")) else "partial", "functionality_status": "worker_reported" if self._interactions_passed(packet["viewports"]) else "unknown", "adequacy_status": "unreviewed", "source": "worker-reported rendered DOM packet", "packet": packet, "checks": checks, "status": "pass" if all(check["status"] == "pass" for check in checks) else "partial"}
            brief["render_checks"] = (brief.get("render_checks") or [])[-4:] + [record]
            if draft and draft.get("status") != "held":
                brief["status"] = "render_checked" if record["status"] == "pass" else "render_partial"
            brief["updated_at"] = _now()
            self._journal(brief, "render_recorded", {"status": record["status"]})
            self._write_brief(conn, brief)
        return self._with_applicability(brief)

    def record_live_render(self, project_id: str, brief_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("live render payload must be a JSON object")
        if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > MAX_RENDER_PACKET_BYTES:
            raise ValueError("render packet exceeds 64KB")
        with self.store._lock, closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            brief = self._brief_from_row(conn, project_id, brief_id)
            draft = brief.get("draft") or {}
            self._assert_expected(payload, brief, draft, allow_delivery=True)
            if not brief.get("approval"):
                raise ValueError("live render requires an approved brief")
            url = _public_url(payload.get("url") or brief["target_url"])
            if url != brief["target_url"]:
                raise ValueError("live render URL must match the exact approved target")
            packet = self._normalize_render_packet(payload)
            dimensions = {item["name"]: (item["width"], item["height"]) for item in packet["viewports"]}
            if len(dimensions) != len(packet["viewports"]) or any(width <= 0 or height <= 0 for width, height in dimensions.values()) or dimensions["desktop"][0] == dimensions["mobile"][0]:
                raise ValueError("live render requires distinct desktop/mobile viewport dimensions")
            if any(not item.get("final_url") or _public_url(item["final_url"]) != url for item in packet["viewports"]):
                raise ValueError("every live viewport final URL must match the exact approved target")
            checks = self._render_checks(brief, draft, packet)
            # Captured interactions prove only what the reporting worker asserts.
            interactions_present = self._interactions_passed(packet["viewports"])
            checks.append({"id": "live_interactions", "status": "pass" if interactions_present else "warn", "message": "Worker reports successful live interactions in every viewport." if interactions_present else "Live interaction evidence is missing or failed in a viewport."})
            target_fingerprint = self._page_binding(project_id, brief["target_url"])["fingerprint"]
            record = {"target_fingerprint": target_fingerprint, "recorded_at": _now(), "source": "worker-reported live rendered DOM packet", "independently_fetched": False, "url": url, "expected_hash": draft["hash"], "expected_version": draft["version"], "source_hash": brief["source_hash"], "packet": packet, "checks": checks, "status": "pass" if all(check["status"] == "pass" for check in checks) else "partial"}
            brief["live_render_checks"] = (brief.get("live_render_checks") or [])[-4:] + [record]
            if brief.get("publication"):
                brief["publication_history"] = (brief.get("publication_history") or [])[-9:] + [dict(brief["publication"])]
                brief["publication"]["functionality_basis"] = "worker-reported live interaction packet; not an independent browser observation"
                brief["publication"]["functionality_status"] = self._functionality_status(brief, draft, url)
                brief["publication"]["status"] = "verified" if self._publication_complete(brief, brief["publication"]) else "partial"
                brief["status"] = "publication_verified" if brief["publication"]["status"] == "verified" else "publication_partial"
            brief["updated_at"] = _now()
            self._journal(brief, "live_render_recorded", {"status": record["status"], "url": url})
            self._write_brief(conn, brief)
        return self._with_applicability(brief)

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
            reviewer = _clean(payload.get("reviewer"), 80)
            adequacy = payload.get("adequacy_review")
            if not reviewer or not isinstance(adequacy, dict) or not all(adequacy.get(key) is True for key in ("buyer_task_satisfied", "evidence_matches_claims", "cta_matches_goal")):
                raise ValueError("approval requires reviewer and explicit adequacy_review for buyer_task_satisfied, evidence_matches_claims, and cta_matches_goal")
            previous = brief.get("approval") or {}
            if previous.get("reviewer") == reviewer and previous.get("draft_hash") == draft.get("hash") and previous.get("draft_version") == draft.get("version") and previous.get("source_hash") == brief.get("source_hash") and all((previous.get("adequacy_review") or {}).get(key) is True for key in ("buyer_task_satisfied", "evidence_matches_claims", "cta_matches_goal")):
                return self._with_applicability(brief)
            attestation = {key: True for key in ("buyer_task_satisfied", "evidence_matches_claims", "cta_matches_goal")}
            attestation.update({"reviewer": reviewer, "reviewed_at": _now(), "basis": "operator attestation; not machine-verified semantic adequacy"})
            approval = {"adequacy_review": attestation, "reviewer": reviewer, "approved_at": _now(), "draft_hash": draft.get("hash"), "draft_version": draft.get("version"), "source_hash": brief.get("source_hash"), "basis": "operator approval after draft and rendered packet checks; CMS publication not performed by Orrery"}
            brief["approval"] = approval
            brief["status"] = "approved_for_site_worker"
            brief["updated_at"] = _now()
            self._journal(brief, "approved", {"reviewer": reviewer, "hash": draft.get("hash")})
            self._write_brief(conn, brief)
        return self._with_applicability(brief)

    def verify_publication(self, project_id: str, brief_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("publication payload must be a JSON object")
        project = self.store.get_project(project_id)
        with closing(self.store._connect()) as conn:
            brief = self._brief_from_row(conn, project_id, brief_id)
            draft = brief.get("draft") or {}
            self._assert_expected(payload, brief, draft, allow_delivery=True)
            if not brief.get("approval"):
                raise ValueError("publication verification requires an approved brief")
            checked_target_fingerprint = self._page_binding(project_id, brief["target_url"])["fingerprint"]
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
        component_hits = self._component_hits(brief.get("component_plan") or [], visible, viewports=publication_viewports, brief=brief)
        final_matches = final_url == url and _same_project(project, final_url)
        http_ok = 200 <= http_status <= 299
        content_status = "verified" if exact and final_matches and http_ok else "partial"
        structure_status = ("verified" if all(hit["status"] == "pass" for hit in component_hits) else "partial") if html else "unknown"
        functionality_status = self._functionality_status(brief, draft, url)
        adequacy_status = "attested" if (brief.get("approval") or {}).get("adequacy_review") else "unreviewed"
        publication = {
            "checked_at": _now(),
            "target_fingerprint": checked_target_fingerprint,
            "url": url,
            "final_url": final_url,
            "status": "partial",
            "content_status": content_status,
            "structure_status": structure_status,
            "functionality_status": functionality_status,
            "functionality_basis": "worker-reported live interaction packet; not an independent browser observation" if functionality_status != "unknown" else "No bound live interaction packet.",
            "adequacy_status": adequacy_status,
            "http_status": http_status,
            "content_hash": _hash_text(visible),
            "readback_mode": "raw_html_structure" if html else "text_snapshot",
            "expected_hash": draft.get("hash"),
            "expected_version": draft.get("version"),
            "source_hash": brief.get("source_hash"),
            "exact_draft_present": exact,
            "final_url_matches": final_matches,
            "component_checks": component_hits,
            "basis": "safe public fetch readback; search ranking and conversion impact not claimed",
        }
        reported_date = _clean(payload.get("reported_published_date") or payload.get("published_date"), 20)
        if reported_date:
            try:
                reported_date = dt.date.fromisoformat(reported_date).isoformat()
            except ValueError as exc:
                raise ValueError("reported_published_date must be an ISO date") from exc
        with self.store._lock, closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            brief = self._brief_from_row(conn, project_id, brief_id)
            draft = brief.get("draft") or {}
            self._assert_expected(payload, brief, draft, allow_delivery=True)
            if not brief.get("approval"):
                raise ValueError("publication verification requires an approved brief")
            current_target_fingerprint = self._page_binding(project_id, brief["target_url"])["fingerprint"]
            if current_target_fingerprint != checked_target_fingerprint:
                raise ValueError("target page evidence changed during delivery verification; retry with the current evidence")
            if brief["applicability"].get("delivery_check_available") and publication["content_status"] == "verified" and publication["structure_status"] == "verified":
                publication["deployment_change_review"] = {"reviewer": _clean(payload.get("reviewer"), 80), "target_fingerprint": current_target_fingerprint, "source_hash": brief["source_hash"], "draft_hash": draft["hash"], "version": draft["version"], "basis": "operator attestation"}
            publication["functionality_status"] = self._functionality_status(brief, draft, url)
            publication["adequacy_status"] = "attested" if (brief.get("approval") or {}).get("adequacy_review") else "unreviewed"
            if reported_date:
                publication["reported_published_date"] = reported_date
            elif (brief.get("publication") or {}).get("reported_published_date"):
                publication["reported_published_date"] = brief["publication"]["reported_published_date"]
            status = "verified" if self._publication_complete(brief, publication) else "partial"
            publication["status"] = status
            if brief.get("publication"):
                brief["publication_history"] = (brief.get("publication_history") or [])[-9:] + [brief["publication"]]
            brief["publication"] = publication
            brief["status"] = "publication_verified" if status == "verified" else "publication_partial"
            brief["updated_at"] = _now()
            self._journal(brief, "publication_checked", {"status": status, "url": url})
            self._write_brief(conn, brief)
        return self._with_applicability(brief)

    def _facts(self, project_id: str) -> list[dict[str, Any]]:
        with closing(self.store._connect()) as conn:
            rows = conn.execute("SELECT data_json FROM worker_facts WHERE project_id = ? ORDER BY updated_at DESC, rowid DESC LIMIT ?", (project_id, MAX_FACTS)).fetchall()
        return [_json_loads(row["data_json"], {}) for row in rows]

    def _briefs(self, project_id: str) -> list[dict[str, Any]]:
        with closing(self.store._connect()) as conn:
            rows = conn.execute("SELECT data_json FROM worker_briefs WHERE project_id = ? ORDER BY updated_at DESC, rowid DESC LIMIT ?", (project_id, MAX_BRIEFS)).fetchall()
        return [self._with_applicability(_json_loads(row["data_json"], {})) for row in rows]

    def _brief(self, project_id: str, brief_id: str) -> dict[str, Any]:
        with closing(self.store._connect()) as conn:
            return self._brief_from_row(conn, project_id, brief_id)

    def _brief_from_row(self, conn: Any, project_id: str, brief_id: str) -> dict[str, Any]:
        row = conn.execute("SELECT data_json FROM worker_briefs WHERE id = ? AND project_id = ?", (brief_id, project_id)).fetchone()
        if not row:
            raise KeyError("worker brief not found")
        return self._with_applicability(_json_loads(row["data_json"], {}))

    def _write_brief(self, conn: Any, brief: dict[str, Any]) -> None:
        conn.execute(
            "UPDATE worker_briefs SET status = ?, target_url = ?, updated_at = ?, source_hash = ?, data_json = ? WHERE id = ? AND project_id = ?",
            (brief["status"], brief["target_url"], brief["updated_at"], brief["source_hash"], json.dumps({key: value for key, value in brief.items() if key != "applicability"}, allow_nan=False), brief["id"], brief["project_id"]),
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
            source_urls = item.get("source_urls") or []
            if not isinstance(source_urls, list):
                raise ValueError("component source_urls must be a list")
            normalized.append({"id": _clean(item.get("id"), 80) or f"c{idx}", "type": ctype, "title": title, "purpose": purpose, "acceptance_criteria": [_clean(value, 300) for value in criteria[:5] if _clean(value, 300)], "source_urls": [_public_url(url) for url in source_urls[:MAX_EVIDENCE]], "destination_url": _clean(item.get("destination_url"), 2048), "action_text": _clean(item.get("action_text"), 120)})
        return normalized

    def _cited_quotes(self, brief: dict[str, Any], payload: dict[str, Any]) -> list[str]:
        supplied = {item.get("id"): item.get("quote", "") for item in brief.get("evidence") or [] if isinstance(item, dict)}
        supplied.update({item["id"]: item.get("supporting_quote", "") for item in brief.get("facts") or [] if isinstance(item, dict)})
        supplied.update({item["id"]: item.get("supporting_quote", "") for item in brief.get("external_evidence") or [] if isinstance(item, dict)})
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
            {"id": "evidence_refs", "status": "pass" if cited_quotes else ("fail" if brief.get("evidence") else "warn"), "message": ("Evidence quotes were matched to frozen draft references; semantic adequacy remains unverified." if brief.get("external_evidence") else "Evidence quotes were matched to frozen page evidence.") if cited_quotes else "No draft evidence references were supplied; claims need human review."},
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
        for hit in self._component_hits(brief.get("component_plan") or [], "\n".join(item.get("visible_text", "") for item in viewports), viewports=viewports, brief=brief):
            checks.append({"id": f"component_{hit['component_id']}", "status": hit["status"], "message": hit["message"]})
        overflow = [item for item in packet["viewports"] if item.get("horizontal_overflow_px")]
        errors = [err for item in packet["viewports"] for err in item.get("console_errors") or []]
        failed_interactions = [interaction for item in packet["viewports"] for interaction in item.get("interactions") or [] if isinstance(interaction, dict) and interaction.get("status") == "failed"]
        checks.append({"id": "layout_overflow", "status": "fail" if overflow else "pass", "message": "Rendered packet reports horizontal overflow." if overflow else "No horizontal overflow reported."})
        checks.append({"id": "console_errors", "status": "fail" if errors else "pass", "message": "Rendered packet reports console errors." if errors else "No console errors reported."})
        checks.append({"id": "interactions", "status": "fail" if failed_interactions else "pass", "message": "Rendered packet reports failed interactions." if failed_interactions else "No supplied interaction checks failed; omitted interactions remain unknown."})
        if any(component.get("type") == "calculator" for component in brief.get("component_plan") or []):
            functional = self._interactions_passed(viewports)
            checks.append({"id": "calculator_functionality", "status": "pass" if functional else "warn", "message": "Worker reports calculator interactions in every viewport." if functional else "Calculator functionality remains unknown without passing interactions in every viewport."})
        return checks

    def _interactions_passed(self, viewports: list[dict[str, Any]]) -> bool:
        return bool(viewports) and all(
            item.get("interactions") and all(
                isinstance(task, dict) and task.get("status") == "passed"
                and isinstance(task.get("assertion_count"), int) and not isinstance(task.get("assertion_count"), bool)
                and task["assertion_count"] >= 1 and task.get("result_observed") is True
                for task in item["interactions"]
            ) for item in viewports
        )

    def _association_url(self, value: Any, target: str) -> str:
        text = _clean(value, 2048)
        if not text or text == "#" or text.lower().startswith(("javascript:", "mailto:", "tel:")):
            return ""
        try:
            return _public_url(urllib.parse.urljoin(target, text))
        except ValueError:
            return ""

    def _cta_associated(self, component: dict[str, Any], viewport: dict[str, Any], brief: dict[str, Any]) -> bool:
        target = brief.get("target_url", "")
        destination = self._association_url(component.get("destination_url"), target)
        action = _reader_norm(component.get("action_text"))
        intent = brief.get("buyer_intent", "")
        goal_pattern = r"quote|estimate|calculate" if re.search(r"quote|cost|price|rate|estimate|calculator", intent, re.I) else r"compare|contact|start|request|apply|book|buy|subscribe"
        for link in (viewport.get("links") or []) + (viewport.get("forms") or []):
            if not isinstance(link, dict):
                continue
            url = self._association_url(link.get("url") or link.get("href") or link.get("action"), target)
            label = _reader_norm(link.get("text") or link.get("label"))
            goal_destination = bool(url and re.search(goal_pattern, urllib.parse.urlparse(url).path, re.I))
            goal_label = bool((action and action in label) or (not action and re.search(goal_pattern, label, re.I)))
            if url and ((destination and url == destination) or (not destination and goal_destination and (goal_label or bool(link.get("action"))))):
                return True
        return False

    def _functionality_status(self, brief: dict[str, Any], draft: dict[str, Any], url: str) -> str:
        live = (brief.get("live_render_checks") or [])[-1] if brief.get("live_render_checks") else {}
        if live.get("expected_hash") == draft.get("hash") and live.get("expected_version") == draft.get("version") and live.get("source_hash") == brief.get("source_hash") and live.get("url") == url and live.get("target_fingerprint") == self._page_binding(brief["project_id"], brief["target_url"])["fingerprint"]:
            viewports = (live.get("packet") or {}).get("viewports") or []
            if self._interactions_passed(viewports):
                return "verified" if live.get("status") == "pass" else "partial"
            failed = any(isinstance(task, dict) and (task.get("status") == "failed" or task.get("result_observed") is False) for item in viewports for task in item.get("interactions") or [])
            return "partial" if failed else "unknown"
        return "unknown"

    def _publication_complete(self, brief: dict[str, Any], publication: dict[str, Any]) -> bool:
        calculator = any(component.get("type") == "calculator" for component in brief.get("component_plan") or [])
        current_fingerprint = self._page_binding(brief["project_id"], brief["target_url"])["fingerprint"]
        return publication.get("target_fingerprint") == current_fingerprint and publication.get("content_status") == "verified" and publication.get("structure_status") == "verified" and publication.get("adequacy_status") == "attested" and (not calculator or publication.get("functionality_status") == "verified")

    def _component_hits(self, component_plan: list[dict[str, Any]], text: str, *, viewports: list[dict[str, Any]] | None = None, brief: dict[str, Any] | None = None) -> list[dict[str, str]]:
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
                    missing_text = [name for name in viewport_names if not ((title and title in visible_by_viewport[name]) or "answer" in visible_by_viewport[name])]
                    passed = not missing_text
                elif component_type in {"table", "comparison"}:
                    missing_structure = [item.get("name", "viewport") for item in viewports if not item.get("tables")]
                    passed = not missing_structure
                elif component_type == "evidence":
                    source_urls = component.get("source_urls") or [item.get("url") or item.get("source_url") for item in ((brief or {}).get("evidence") or []) + ((brief or {}).get("facts") or [])]
                    expected_urls = {self._association_url(url, (brief or {}).get("target_url", "")) for url in source_urls if url}
                    passed = bool(expected_urls) and all(any(self._association_url(link.get("url") or link.get("href"), (brief or {}).get("target_url", "")) in expected_urls for link in item.get("links") or [] if isinstance(link, dict)) for item in viewports)
                elif component_type == "cta":
                    passed = all(self._cta_associated(component, item, brief or {}) for item in viewports)
                elif component_type == "calculator":
                    missing_structure = [item.get("name", "viewport") for item in viewports if not item.get("forms")]
                    passed = not missing_structure
                else:
                    missing_text = [name for name in viewport_names if not ((title and title in visible_by_viewport[name]) or (ctype and ctype in visible_by_viewport[name]))]
                    passed = passed and not missing_text
                message = f"{component.get('title') or component.get('type')} {'has required structure in every viewport' if passed else 'is missing required structure in at least one viewport'}."
            else:
                message = f"{component.get('title') or component.get('type')} was {'text-matched only; structure unknown' if passed else 'not clearly found in text'}."
            hits.append({"component_id": component.get("id", ""), "status": "pass" if passed else "warn", "completeness_status": "pass" if passed else "warn", "adequacy_status": "unreviewed", "message": message + " Semantic adequacy requires explicit operator review."})
        return hits

    def _assert_expected(self, payload: dict[str, Any], brief: dict[str, Any], draft: dict[str, Any], *, allow_delivery: bool = False) -> None:
        source_hash = _clean(payload.get("expected_source_hash"), 80)
        if source_hash and source_hash != brief.get("source_hash"):
            raise ValueError("expected_source_hash does not match current brief")
        if not source_hash:
            raise ValueError("expected_source_hash is required")
        applicability = self._with_applicability(brief)["applicability"]
        deployment_acknowledged = allow_delivery and applicability.get("delivery_check_available") and payload.get("accept_deployment_change") is True and bool(_clean(payload.get("reviewer"), 80))
        if not deployment_acknowledged:
            self._assert_applicable(brief)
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

    def _normalize_refs(self, refs: Any) -> list[dict[str, str]]:
        if not isinstance(refs, list):
            raise ValueError("evidence_refs must be a list")
        normalized = {}
        for ref in refs:
            if not isinstance(ref, dict):
                raise ValueError("evidence_refs must contain objects")
            item = {"id": _clean(ref.get("id"), 80), "supporting_quote": _clean(ref.get("supporting_quote") or ref.get("quote"), 500)}
            normalized[(item["id"], item["supporting_quote"])] = item
        return [normalized[key] for key in sorted(normalized)]

    def _page_binding(self, project_id: str, target_url: str) -> dict[str, Any]:
        scan = self.store.latest_project_scan(project_id, require_pages=True)
        page = next((item for item in (scan or {}).get("pages") or [] if isinstance(item, dict) and str(item.get("url") or "").rstrip("/") == target_url.rstrip("/")), None)
        keys = ("url", "title", "meta_description", "canonical", "text_excerpt", "content_hash", "h1", "h2", "content_evidence", "schema_types", "jsonld_errors", "internal_links", "internal_links_truncated", "status_code", "meta_robots")
        return {"scan_id": (scan or {}).get("id"), "captured_at": (scan or {}).get("completed_at") or (scan or {}).get("created_at"), "fingerprint": _hash_json({key: page.get(key) for key in keys}) if page else None}

    def _project_fingerprint(self, project: dict[str, Any]) -> str:
        return _hash_json({key: project.get(key) for key in ("id", "name", "brand", "domain", "scenario")})

    def _source_binding(self, project: dict[str, Any], target_url: str, facts: list[dict[str, Any]], payload: dict[str, Any]) -> dict[str, Any]:
        selected = payload.get("fact_ids") if isinstance(payload.get("fact_ids"), list) else []
        return {"version": 1, "project_fingerprint": self._project_fingerprint(project), "page": self._page_binding(project["id"], target_url), "fact_versions": {fact["id"]: {"version": fact.get("version"), "source_hash": fact.get("source_hash")} for fact in facts}, "required_fact_ids": [fact["id"] for fact in facts if fact["id"] in selected]}

    def _with_applicability(self, brief: dict[str, Any]) -> dict[str, Any]:
        binding = brief.get("source_binding")
        reasons = []
        change_types = []
        age = None
        if not isinstance(binding, dict) or binding.get("version") != 1:
            brief["applicability"] = {"status": "legacy", "change_types": ["legacy"], "reasons": ["Legacy brief has no source binding; explicitly recapture into a new brief."], "evidence_age_seconds": None, "delivery_check_available": False, "deployment_review_required": False, "delivery_verified": False}
            return brief
        captured_at = (binding.get("page") or {}).get("captured_at")
        if captured_at:
            try:
                age = max(0, int((dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(captured_at.replace("Z", "+00:00"))).total_seconds()))
            except (ValueError, TypeError):
                pass
        project = self.store.get_project(brief["project_id"])
        if binding.get("project_fingerprint") != self._project_fingerprint(project):
            reasons.append("Project identity changed since the brief was captured.")
            change_types.append("project")
        page = self._page_binding(brief["project_id"], brief["target_url"])
        if (binding.get("page") or {}).get("fingerprint") != page.get("fingerprint"):
            reasons.append("Target page evidence changed or is no longer available in the latest captured scan.")
            change_types.append("target_page")
        draft = brief.get("draft") or {}
        referenced = set(binding.get("required_fact_ids") or [])
        referenced.update(ref.get("id") for ref in draft.get("evidence_refs") or [] if isinstance(ref, dict))
        draft_norm = _reader_norm(draft.get("text"))
        referenced.update(fact["id"] for fact in brief.get("facts") or [] if draft_norm and _reader_norm(fact.get("claim")) in draft_norm)
        current_facts = {fact["id"]: fact for fact in self._facts(brief["project_id"])}
        for fact_id in sorted(referenced):
            frozen = (binding.get("fact_versions") or {}).get(fact_id)
            if not frozen:
                continue
            current = current_facts.get(fact_id) or {}
            if current.get("status") != "approved" or frozen.get("version") != current.get("version") or frozen.get("source_hash") != current.get("source_hash"):
                reasons.append(f"Cited fact {fact_id} changed or is no longer approved.")
                if "fact" not in change_types:
                    change_types.append("fact")
        gap_binding = binding.get("evidence_gap")
        if gap_binding:
            with closing(self.store._connect()) as conn:
                try:
                    current_gap = self._gap_from_row(conn, brief["project_id"], gap_binding["id"])
                except ValueError:
                    current_gap = {}
            if any(current_gap.get(key) != gap_binding.get(key) for key in ("version", "source_hash")):
                reasons.append("Requested evidence gap changed since the brief was captured.")
                change_types.append("evidence_gap")
        approval = brief.get("approval") or {}
        approval_current = bool(draft) and draft.get("status") != "held" and approval.get("source_hash") == brief.get("source_hash") and approval.get("draft_hash") == draft.get("hash") and approval.get("draft_version") == draft.get("version") and all((approval.get("adequacy_review") or {}).get(key) is True for key in ("buyer_task_satisfied", "evidence_matches_claims", "cta_matches_goal"))
        delivery_available = change_types == ["target_page"] and bool(page.get("fingerprint")) and approval_current
        publication = brief.get("publication") or {}
        review = publication.get("deployment_change_review") or {}
        delivery_verified = bool(delivery_available and publication.get("status") == "verified" and publication.get("content_status") == "verified" and publication.get("structure_status") == "verified" and publication.get("target_fingerprint") == page.get("fingerprint") and review.get("target_fingerprint") == page.get("fingerprint") and review.get("source_hash") == brief.get("source_hash") and review.get("draft_hash") == draft.get("hash") and review.get("version") == draft.get("version") and review.get("reviewer"))
        brief["applicability"] = {"status": "stale" if reasons else "current", "change_types": change_types, "reasons": reasons, "evidence_age_seconds": age, "latest_scan_id": page.get("scan_id"), "delivery_check_available": bool(delivery_available), "deployment_review_required": bool(delivery_available and not delivery_verified), "delivery_verified": delivery_verified}
        return brief

    def _assert_applicable(self, brief: dict[str, Any]) -> None:
        state = self._with_applicability(brief)["applicability"]
        if state["status"] != "current":
            raise ValueError("brief source hash is " + state["status"] + "; explicitly recapture a new brief before continuing: " + "; ".join(state["reasons"]))

    def _current_source_hash(self, brief: dict[str, Any]) -> str:
        state = self._with_applicability(brief)["applicability"]
        return brief.get("source_hash", "") if state["status"] == "current" else _hash_json(state["reasons"])

    def _fetch_public_page(self, url: str) -> dict[str, Any]:
        return fetch_public_document(url, timeout_seconds=10, max_redirects=3, max_bytes=MAX_PUBLICATION_BYTES)

    def _publication_viewport(self, html: str, visible: str) -> dict[str, Any]:
        class StructureParser(HTMLParser):
            def __init__(self) -> None:
                super().__init__()
                self.links: list[dict[str, str]] = []
                self.forms: list[dict[str, str]] = []
                self.tables: list[dict[str, str]] = []
                self.active_link: dict[str, str] | None = None

            def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
                values = dict(attrs)
                if tag == "a":
                    self.active_link = {"url": values.get("href") or "", "text": ""}
                    self.links.append(self.active_link)
                elif tag == "form":
                    self.forms.append({"action": values.get("action") or ""})
                elif tag == "table":
                    self.tables.append({})

            def handle_endtag(self, tag: str) -> None:
                if tag == "a":
                    self.active_link = None

            def handle_data(self, data: str) -> None:
                if self.active_link is not None:
                    self.active_link["text"] += data

        parser = StructureParser()
        parser.feed(html)
        return {"name": "raw_html", "visible_text": visible, "tables": parser.tables, "forms": parser.forms, "links": parser.links, "buttons": []}
