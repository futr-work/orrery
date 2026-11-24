"""Immutable, evidence-backed SEO, AEO and conversion observations."""
from contextlib import closing
from datetime import date, timedelta
import math
import os
import re

from measurement_pod import (
    MeasurementPodClient,
    MeasurementPodConfig,
    MeasurementUnavailableError,
    MeasurementWritesFrozenError,
    PINNED_MEASUREMENT_API_VERSION,
)

METRIC_UNITS = {
    "gsc_clicks": "count", "gsc_impressions": "count", "gsc_ctr": "fraction",
    "gsc_position": "position", "gsc_indexed": "fraction",
    "aeo_retrieval": "fraction", "aeo_mention": "fraction", "aeo_citation": "fraction",
    "signup_click_rate": "fraction",
}
PRIORITY_DOMAINS = {"mediwells.com", "quoteotter.com", "callfinix.com"}
FIELDS = ("domain", "metric", "scope", "method", "start_date", "end_date", "run_id",
          "numerator", "denominator", "evidence")
IDENTITY = FIELDS[:7]
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _text(payload, field, limit):
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{field} must be nonempty text of at most {limit} characters")
    return value.strip()


def _number(value, field, *, integral=True):
    # Keep counts exactly representable through the JSON/JavaScript read path.
    if type(value) not in (int, float) or not 0 <= value <= 2**53 - 1 or not math.isfinite(value):
        raise ValueError(f"{field} must be a finite nonnegative number")
    if integral and int(value) != value:
        raise ValueError(f"{field} must be an integer")
    return int(value) if integral else value


def _validate(payload):
    if not isinstance(payload, dict):
        raise ValueError("each receipt must be an object")
    domain = _text(payload, "domain", 253).lower().rstrip(".")
    labels = domain.split(".")
    if len(labels) < 2 or not all(_LABEL.fullmatch(label) for label in labels):
        raise ValueError("domain must be a hostname")
    metric = _text(payload, "metric", 80)
    unit = METRIC_UNITS.get(metric)
    if not unit:
        raise ValueError("unsupported measurement metric")
    dates = []
    for field in ("start_date", "end_date"):
        value = _text(payload, field, 10)
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError(f"{field} must use YYYY-MM-DD")
        dates.append(date.fromisoformat(value))
    if dates[0] > dates[1]:
        raise ValueError("end_date precedes start_date")
    numerator = _number(payload.get("numerator"), "numerator", integral=unit != "position")
    denominator = payload.get("denominator")
    if unit == "count":
        if denominator is not None:
            raise ValueError("counts must omit denominator")
    else:
        denominator = _number(denominator, "denominator")
        if denominator == 0 and numerator != 0:
            raise ValueError("zero denominator requires a zero numerator")
        if unit == "fraction" and numerator > denominator:
            raise ValueError("numerator exceeds denominator")
        if unit == "position" and numerator < denominator:
            raise ValueError("weighted position is below one")
        if metric == "gsc_indexed" and denominator != 1:
            raise ValueError("URL indexing observations require denominator 1")
    return (domain, metric, _text(payload, "scope", 2000), _text(payload, "method", 2000),
            dates[0].isoformat(), dates[1].isoformat(), _text(payload, "run_id", 240),
            numerator, denominator, _text(payload, "evidence", 4096))


def _observation(row):
    metric = row["metric"]
    denominator = row["denominator"]
    value = row["numerator"]
    if denominator is not None:
        value = value / denominator if denominator else None
    return {**dict(row), "value": value, "unit": METRIC_UNITS[metric],
            "window": {"start_date": row["start_date"], "end_date": row["end_date"]}}


def _previous(latest, observations):
    start = date.fromisoformat(latest["start_date"])
    duration = date.fromisoformat(latest["end_date"]) - start
    snapshot = latest["metric"].startswith("aeo_") or latest["metric"] == "gsc_indexed"
    for observation in observations:
        if (latest.get("definition_version") and observation.get("definition_version")
                and latest["definition_version"] != observation["definition_version"]):
            continue
        if (latest.get("source") and observation.get("source")
                and latest["source"] != observation["source"]):
            continue
        end = date.fromisoformat(observation["end_date"])
        gap = (start - end).days
        if gap < 1 or (not snapshot and gap != 1):
            continue
        if end - date.fromisoformat(observation["start_date"]) == duration:
            return observation
    return None


class MeasurementService:
    def __init__(self, store, *, authority="local", pod_client=None, freeze_writes=False):
        if authority not in ("local", "pod"):
            raise ValueError("authority must be 'local' or 'pod'")
        if authority == "pod" and pod_client is None:
            raise ValueError("pod authority requires a configured MeasurementPodClient")
        self.store = store
        self.authority = authority
        self.pod_client = pod_client
        self.freeze_writes = bool(freeze_writes)
        self.max_db_bytes = None
        with closing(store._connect()) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS measurement_portfolio (inventory TEXT, domain TEXT, role TEXT, digest TEXT, PRIMARY KEY(inventory,domain))")
            conn.execute("CREATE TABLE IF NOT EXISTS measurement_sources (digest TEXT PRIMARY KEY, content BLOB NOT NULL, extension TEXT NOT NULL)")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS measurement_receipts (
                    domain TEXT NOT NULL, metric TEXT NOT NULL, scope TEXT NOT NULL,
                    method TEXT NOT NULL, start_date TEXT NOT NULL, end_date TEXT NOT NULL,
                    run_id TEXT NOT NULL, numerator NUMERIC NOT NULL, denominator INTEGER,
                    evidence TEXT NOT NULL,
                    UNIQUE(domain, metric, scope, method, start_date, end_date, run_id)
                )
            """)

    @classmethod
    def from_env(cls, store, env=None):
        source = os.environ if env is None else env
        authority = source.get("ORRERY_MEASUREMENT_AUTHORITY", "local").strip().lower() or "local"
        freeze = source.get("ORRERY_MEASUREMENT_FREEZE_WRITES", "").strip().lower() in {"1", "true", "yes"}
        if authority == "local":
            return cls(store, authority="local", freeze_writes=freeze)
        if authority == "pod":
            config = MeasurementPodConfig.from_env(source)
            return cls(store, authority="pod", pod_client=MeasurementPodClient(config), freeze_writes=freeze)
        raise ValueError(f"Unsupported ORRERY_MEASUREMENT_AUTHORITY: {authority!r}")

    def status_summary(self):
        return {
            "authority": self.authority,
            "writes_frozen": self.freeze_writes,
            "api_version": self.pod_client.api_version if self.pod_client is not None else PINNED_MEASUREMENT_API_VERSION,
            "tenant_id": self.pod_client.config.tenant_id if self.pod_client is not None else None,
        }

    def source(self, digest):
        with closing(self.store._connect()) as conn:
            row = conn.execute("SELECT content, extension FROM measurement_sources WHERE digest=?", (digest,)).fetchone()
        return tuple(row) if row else None

    def _check_source_capacity(self, source):
        if self.max_db_bytes is None or source is None:
            return
        digest, body, _ext = source
        with closing(self.store._connect()) as conn:
            existing = conn.execute("SELECT 1 FROM measurement_sources WHERE digest=?", (digest,)).fetchone()
            if existing:
                return
            size = conn.execute("PRAGMA page_count").fetchone()[0] * conn.execute("PRAGMA page_size").fetchone()[0]
            if size + len(body) >= self.max_db_bytes:
                raise ValueError("Measurement import would exceed the hosted checkpoint capacity")

    def _store_source(self, source):
        if source is None:
            return
        with closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("INSERT OR IGNORE INTO measurement_sources VALUES (?, ?, ?)", source)
            if self.max_db_bytes is not None:
                size = conn.execute("PRAGMA page_count").fetchone()[0] * conn.execute("PRAGMA page_size").fetchone()[0]
                if size >= self.max_db_bytes:
                    raise ValueError("Measurement import would exceed the hosted checkpoint capacity")

    def record(self, payload):
        return self.record_many([payload])

    def record_many(self, payloads, *, max_rows=1000, source=None):
        if self.freeze_writes:
            raise MeasurementWritesFrozenError("Measurement writes are frozen for cutover maintenance")
        if not isinstance(payloads, list) or not 1 <= len(payloads) <= max_rows:
            raise ValueError(f"a batch must contain 1 to {max_rows} receipts")
        receipts = [_validate(payload) for payload in payloads]

        if self.authority == "pod":
            self._check_source_capacity(source)
            source_meta = None
            if source is not None:
                digest, body, ext = source
                source_meta = {digest: (len(body), ext)}
            result = self.pod_client.record_receipts(receipts, source_meta=source_meta)
            # Raw bytes remain in Orrery's protected store (one raw blob authority);
            # observations are never dual-written to local measurement_receipts.
            self._store_source(source)
            return result

        inserted = 0
        with closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if source is not None:
                conn.execute("INSERT OR IGNORE INTO measurement_sources VALUES (?, ?, ?)", source)
            for receipt in receipts:
                existing = conn.execute(
                    "SELECT numerator, denominator, evidence FROM measurement_receipts WHERE "
                    + " AND ".join(field + " = ?" for field in IDENTITY), receipt[:7]
                ).fetchone()
                if existing:
                    if tuple(existing) != receipt[7:]:
                        raise ValueError("conflicting replay: the run already recorded different evidence or values")
                    continue
                conn.execute("INSERT INTO measurement_receipts (" + ",".join(FIELDS) +
                             ") VALUES (?,?,?,?,?,?,?,?,?,?)", receipt)
                inserted += 1
            if self.max_db_bytes is not None:
                size = conn.execute("PRAGMA page_count").fetchone()[0] * conn.execute("PRAGMA page_size").fetchone()[0]
                if size >= self.max_db_bytes:
                    raise ValueError("Measurement import would exceed the hosted checkpoint capacity")
        return {"inserted": inserted, "duplicates": len(receipts) - inserted}

    def overview(self):
        with closing(self.store._connect()) as conn:
            domains = PRIORITY_DOMAINS.union(row[0].lower() for row in conn.execute(
                "SELECT DISTINCT domain FROM projects WHERE domain <> ''")
                if not row[0].lower().endswith(".example"))
            membership = {row["domain"]: dict(row) for row in conn.execute("SELECT * FROM measurement_portfolio")}
            domains.update(membership)
            if self.authority == "local":
                local_rows = conn.execute("SELECT * FROM measurement_receipts "
                                          "ORDER BY end_date DESC, start_date DESC, rowid DESC").fetchall()
            else:
                local_rows = None

        coverage_by_domain = {}
        if self.authority == "pod":
            rows, coverage_by_domain, domains = self.pod_client.read_observations(domains)
        else:
            rows = [_observation(row) for row in local_rows]

        by_domain = {domain: {} for domain in domains}
        for obs in rows:
            by_series = by_domain.setdefault(obs["domain"], {})
            key = (obs["metric"], obs["scope"], obs["method"])
            by_series.setdefault(key, []).append(obs)

        properties = []
        for domain, series in sorted(by_domain.items()):
            summaries = []
            for key, observations in sorted(series.items()):
                latest = observations[0]
                prior = _previous(latest, observations[1:])
                previous = prior["value"] if prior else None
                value = latest["value"]
                compatible = bool(latest.get("comparable", True))
                incompat_reason = latest.get("incompatibility_reason")
                if not compatible:
                    previous = None
                    prior = None
                    delta = None
                else:
                    delta = value - previous if value is not None and previous is not None else None
                summaries.append({**latest, "previous": previous,
                                  "previous_window": prior["window"] if prior else None,
                                  "previous_denominator": prior["denominator"] if prior else None,
                                  "previous_evidence": prior["evidence"] if prior else None,
                                  "delta": delta,
                                  "comparable": compatible,
                                  "incompatibility_reason": incompat_reason,
                                  "history": observations})
            missing = sorted(set(METRIC_UNITS) - {key[0] for key in series})
            prop_entry = {
                "domain": domain,
                "inventory": membership.get(domain),
                "series": summaries,
                "missing_metrics": missing,
            }
            if self.authority == "pod":
                rid = self.pod_client.config.resolve_resource(domain).resource_id
                prop_entry["coverage"] = coverage_by_domain.get(rid, [])
            properties.append(prop_entry)

        result = {"properties": properties, "weekly_search": _weekly_search(properties)}
        if self.authority == "pod":
            result["authority"] = "pod"
            result["api_version"] = self.pod_client.api_version
            result["tenant_id"] = self.pod_client.config.tenant_id
        return result


def _weekly_search(properties):
    # Only unfiltered Web property totals qualify. Page/query totals use different aggregation.
    methods = re.compile(r"GSC Chart\.csv \| [^|]+ \| Search type=Web(?: \(text-based\))? \| Mon-Sun$")
    observed = {}
    windows = set()
    for prop in properties:
        data = observed[prop["domain"]] = {}
        for series in prop["series"]:
            if series["metric"] not in ("gsc_clicks", "gsc_impressions") or series["scope"] != "Property":
                continue
            if not methods.fullmatch(series["method"]):
                continue
            for item in series["history"]:
                end = date.fromisoformat(item["end_date"])
                start = date.fromisoformat(item["start_date"])
                if start.weekday() != 0 or end - start != timedelta(days=6):
                    continue
                windows.add(end)
                by_method = data.setdefault(end, {}).setdefault(series["method"], {})
                by_method.setdefault(series["metric"], set()).add(item["value"])
    if not windows:
        return None
    end = max(windows)
    output = []
    for domain, data in observed.items():
        row = dict(domain=domain, clicks=None, impressions=None, previous_clicks=None,
                   previous_impressions=None, method=None, status="stale" if data else "missing")
        current = data.get(end, {})
        if len(current) == 1:
            method, counts = next(iter(current.items()))
            row["method"] = method
            previous = data.get(end - timedelta(days=7), {}).get(method, {})
            for key in ("clicks", "impressions"):
                for source, prefix in ((counts, ""), (previous, "previous_")):
                    values = source.get("gsc_" + key, set())
                    if len(values) == 1:
                        row[prefix + key] = next(iter(values))
            row["status"] = "current" if row["clicks"] is not None and row["impressions"] is not None else "ambiguous"
        elif current:
            row["status"] = "multiple property scopes"
        output.append(row)
    return {"start_date": str(end - timedelta(days=6)), "end_date": str(end), "properties": output}
