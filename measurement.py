"""Immutable, evidence-backed SEO, AEO and conversion observations."""
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import math
import os
import re
import threading
import uuid

from measurement_pod import (
    MeasurementPodAuthError,
    MeasurementPodClient,
    MeasurementPodConfig,
    MeasurementUnavailableError,
    MeasurementWritesFrozenError,
    PINNED_MEASUREMENT_API_VERSION,
    evidence_id_for_ref,
)
from accounts_pod import (
    AccountsPodAuthError,
    AccountsPodClient,
    AccountsPodConfig,
    AccountsPodError,
    AccountsPodUnavailableError,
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
    def __init__(self, store, *, authority="local", pod_client=None, accounts_client=None, freeze_writes=False):
        if authority not in ("local", "pod"):
            raise ValueError("authority must be 'local' or 'pod'")
        if authority == "pod" and pod_client is None:
            raise ValueError("pod authority requires a configured MeasurementPodClient")
        self.store = store
        self.authority = authority
        self.pod_client = pod_client
        self.accounts_client = accounts_client
        self.freeze_writes = bool(freeze_writes)
        self.max_db_bytes = None
        self._write_lock = threading.RLock()
        with closing(store._connect()) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS measurement_portfolio (inventory TEXT, domain TEXT, role TEXT, digest TEXT, PRIMARY KEY(inventory,domain))")
            conn.execute("CREATE TABLE IF NOT EXISTS measurement_sources (digest TEXT PRIMARY KEY, content BLOB NOT NULL, extension TEXT NOT NULL)")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS measurement_evidence_index (
                    digest TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    resource_id TEXT NOT NULL,
                    evidence_id TEXT NOT NULL,
                    committed INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(digest, tenant_id, resource_id)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS measurement_evidence_staging (
                    stage_token TEXT NOT NULL,
                    digest TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    resource_id TEXT NOT NULL,
                    evidence_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(stage_token, digest, tenant_id, resource_id)
                )
            """)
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
        accounts_cfg = AccountsPodConfig.from_env(source)
        accounts_client = AccountsPodClient(accounts_cfg) if accounts_cfg is not None else None
        if authority == "local":
            return cls(store, authority="local", accounts_client=accounts_client, freeze_writes=freeze)
        if authority == "pod":
            config = MeasurementPodConfig.from_env(source)
            return cls(
                store,
                authority="pod",
                pod_client=MeasurementPodClient(config),
                accounts_client=accounts_client,
                freeze_writes=freeze,
            )
        raise ValueError(f"Unsupported ORRERY_MEASUREMENT_AUTHORITY: {authority!r}")

    def accounts_matrix(self, *, asset_kind=None):
        if self.accounts_client is None:
            return {
                "authority": "unconfigured",
                "available": False,
                "reason": "Accounts Pod is not configured (set ORRERY_ACCOUNTS_POD_URL and ORRERY_ACCOUNTS_POD_TOKEN).",
                "tenant_id": None,
                "vault_backends": [],
                "accounts": [],
                "assets": [],
                "sites_by_domain": {},
                "overlaps": [],
                "gaps": [],
                "summary": {
                    "total_assets": 0,
                    "total_accounts": 0,
                    "total_bindings": 0,
                    "vault_backends_count": 0,
                    "active_vault_backends": 0,
                    "overlap_count": 0,
                    "gap_count": 0,
                    "unbound_assets": 0,
                },
            }
        return self.accounts_client.read_matrix(asset_kind=asset_kind)

    def status_summary(self):
        return {
            "authority": self.authority,
            "writes_frozen": self.freeze_writes,
            "api_version": self.pod_client.api_version if self.pod_client is not None else PINNED_MEASUREMENT_API_VERSION,
            "tenants": self.pod_client.config.all_tenants() if self.pod_client is not None else [],
        }

    def register_evidence_ownership(self, digest, *, tenant_id, resource_id, evidence_id, committed=True):
        """Record tenant/resource ownership for an existing local source blob (used during migration/cutover)."""
        with closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO measurement_evidence_index (digest, tenant_id, resource_id, evidence_id, committed) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(digest, tenant_id, resource_id) DO UPDATE SET "
                "evidence_id = excluded.evidence_id, committed = MAX(committed, excluded.committed)",
                (digest, tenant_id, resource_id, evidence_id, 1 if committed else 0),
            )

    def source(self, digest):
        if self.authority == "pod":
            with closing(self.store._connect()) as conn:
                # Include both committed=1 and pending committed=0 rows so ambiguous-publish
                # blobs can reconcile cleanly against the pod on read instead of disappearing.
                owners = [
                    dict(r) for r in conn.execute(
                        "SELECT tenant_id, resource_id, evidence_id, committed FROM measurement_evidence_index "
                        "WHERE digest = ? ORDER BY committed DESC",
                        (digest,),
                    ).fetchall()
                ]
                if not owners:
                    legacy_domains = [
                        r[0] for r in conn.execute(
                            "SELECT DISTINCT domain FROM measurement_receipts WHERE evidence = ?",
                            (f"sha256:{digest}",),
                        ).fetchall()
                    ]
                    for dom in legacy_domains:
                        try:
                            mapping = self.pod_client.config.resolve_resource(dom)
                        except ValueError:
                            continue
                        ev_id, _ = evidence_id_for_ref(
                            f"sha256:{digest}",
                            tenant_id=mapping.tenant_id,
                            resource_id=mapping.resource_id,
                        )
                        owners.append({
                            "tenant_id": mapping.tenant_id,
                            "resource_id": mapping.resource_id,
                            "evidence_id": ev_id,
                            "committed": 1,
                        })
                if not owners:
                    return None
                row = conn.execute(
                    "SELECT content, extension FROM measurement_sources WHERE digest=?",
                    (digest,),
                ).fetchone()
            if not row:
                return None

            # Enforce narrower raw-evidence download authorization (explicit rawEvidenceAllowed +
            # dedicated raw_evidence_token + pod ownership/digest verification).
            last_auth_err = None
            authorized_owner = None
            for owner in owners:
                try:
                    self.pod_client.authorize_evidence_download(
                        evidence_id=owner["evidence_id"],
                        tenant_id=owner["tenant_id"],
                        resource_id=owner["resource_id"],
                        expected_sha256=digest,
                    )
                    authorized_owner = owner
                    break
                except MeasurementPodAuthError as exc:
                    last_auth_err = exc
            if authorized_owner is None:
                raise (last_auth_err or MeasurementPodAuthError("Evidence download is not authorized"))

            # Read-repair: if this staged row was pending (committed=0) and pod verified it exists, promote it!
            if authorized_owner.get("committed") == 0:
                self.register_evidence_ownership(
                    digest,
                    tenant_id=authorized_owner["tenant_id"],
                    resource_id=authorized_owner["resource_id"],
                    evidence_id=authorized_owner["evidence_id"],
                    committed=True,
                )
            return tuple(row)

        with closing(self.store._connect()) as conn:
            row = conn.execute("SELECT content, extension FROM measurement_sources WHERE digest=?", (digest,)).fetchone()
        return tuple(row) if row else None

    def _stage_source(self, source, mappings, *, stage_token=None):
        """Durably stage raw immutable bytes BEFORE publishing observations to the pod.

        Uses a per-operation lease in `measurement_evidence_staging` under SQLite BEGIN IMMEDIATE
        so concurrent instances or processes sharing one database can never delete another active
        importer's pending ownership row or source blob during rollback (#11).
        """
        if source is None:
            return None
        digest, body, ext = source
        token = stage_token or f"stg_{uuid.uuid4().hex}"
        now_iso = datetime.now(timezone.utc).isoformat()
        keys = []
        with closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("INSERT OR IGNORE INTO measurement_sources VALUES (?, ?, ?)", (digest, body, ext))
            for m in mappings:
                ev_id, _ = evidence_id_for_ref(
                    f"sha256:{digest}",
                    tenant_id=m.tenant_id,
                    resource_id=m.resource_id,
                )
                conn.execute(
                    "INSERT OR IGNORE INTO measurement_evidence_index (digest, tenant_id, resource_id, evidence_id, committed) "
                    "VALUES (?, ?, ?, ?, 0)",
                    (digest, m.tenant_id, m.resource_id, ev_id),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO measurement_evidence_staging "
                    "(stage_token, digest, tenant_id, resource_id, evidence_id, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (token, digest, m.tenant_id, m.resource_id, ev_id, now_iso),
                )
                keys.append((digest, m.tenant_id, m.resource_id, ev_id))
            if self.max_db_bytes is not None:
                size = conn.execute("PRAGMA page_count").fetchone()[0] * conn.execute("PRAGMA page_size").fetchone()[0]
                if size >= self.max_db_bytes:
                    raise ValueError("Measurement import would exceed the hosted checkpoint capacity")
        return {
            "stage_token": token,
            "digest": digest,
            "keys": keys,
        }

    def _claim_pre_staged_source(self, source, mappings, stage_token):
        """Verify and claim an already-staged (and R2-checkpointed) source lease for phase-2 publish."""
        if source is None or not isinstance(stage_token, str) or not stage_token.strip():
            raise ValueError("invalid or missing pre-staged evidence token")
        token = stage_token.strip()
        digest, _body, _ext = source
        keys = []
        with closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            has_blob = conn.execute(
                "SELECT 1 FROM measurement_sources WHERE digest=?", (digest,)
            ).fetchone() is not None
            if not has_blob:
                raise ValueError("invalid or missing pre-staged evidence token")
            for m in mappings:
                ev_id, _ = evidence_id_for_ref(
                    f"sha256:{digest}",
                    tenant_id=m.tenant_id,
                    resource_id=m.resource_id,
                )
                lease = conn.execute(
                    "SELECT evidence_id FROM measurement_evidence_staging "
                    "WHERE stage_token=? AND digest=? AND tenant_id=? AND resource_id=?",
                    (token, digest, m.tenant_id, m.resource_id),
                ).fetchone()
                if lease is None or lease["evidence_id"] != ev_id:
                    raise ValueError("invalid or missing pre-staged evidence token")
                keys.append((digest, m.tenant_id, m.resource_id, ev_id))
        return {
            "stage_token": token,
            "digest": digest,
            "keys": keys,
        }

    def stage_import_source(self, payloads, *, max_rows=1000, source):
        """Phase-1 hosted import staging: validate & durably stage bytes in SQLite without publishing to pod."""
        if self.authority != "pod":
            raise ValueError("two-phase import staging requires pod authority")
        if self.freeze_writes:
            raise MeasurementWritesFrozenError("Measurement writes are frozen for cutover maintenance")
        if not isinstance(payloads, list) or not 1 <= len(payloads) <= max_rows:
            raise ValueError(f"a batch must contain 1 to {max_rows} receipts")
        if source is None:
            raise ValueError("source bytes are required for staged import")
        receipts = [_validate(payload) for payload in payloads]
        with self._write_lock:
            mappings = list({self.pod_client.config.resolve_resource(r[0]) for r in receipts})
            tenants = {m.tenant_id for m in mappings}
            if len(tenants) > 1:
                raise ValueError("pod authority requires a single tenant per atomic batch")
            staged = self._stage_source(source, mappings)
        return {
            "staged": True,
            "stage_token": staged["stage_token"],
            "digest": staged["digest"],
        }

    def _commit_staged_source(self, staged):
        if not staged:
            return
        with closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            for digest, tid, rid, ev_id in staged["keys"]:
                conn.execute(
                    "INSERT INTO measurement_evidence_index (digest, tenant_id, resource_id, evidence_id, committed) "
                    "VALUES (?, ?, ?, ?, 1) "
                    "ON CONFLICT(digest, tenant_id, resource_id) DO UPDATE SET "
                    "evidence_id = excluded.evidence_id, committed = 1",
                    (digest, tid, rid, ev_id),
                )
            conn.execute(
                "DELETE FROM measurement_evidence_staging WHERE stage_token = ?",
                (staged["stage_token"],),
            )

    def _rollback_staged_source(self, staged):
        """Release this operation's staging lease and prune unreferenced bytes ONLY when no other lease or owner exists."""
        if not staged:
            return
        with closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "DELETE FROM measurement_evidence_staging WHERE stage_token = ?",
                (staged["stage_token"],),
            )
            for digest, tid, rid, _ev_id in staged["keys"]:
                other_lease = conn.execute(
                    "SELECT 1 FROM measurement_evidence_staging "
                    "WHERE digest=? AND tenant_id=? AND resource_id=? LIMIT 1",
                    (digest, tid, rid),
                ).fetchone()
                if not other_lease:
                    conn.execute(
                        "DELETE FROM measurement_evidence_index "
                        "WHERE digest=? AND tenant_id=? AND resource_id=? AND committed=0",
                        (digest, tid, rid),
                    )
            still_staged = conn.execute(
                "SELECT 1 FROM measurement_evidence_staging WHERE digest=? LIMIT 1",
                (staged["digest"],),
            ).fetchone()
            still_ref = conn.execute(
                "SELECT 1 FROM measurement_evidence_index WHERE digest=? LIMIT 1",
                (staged["digest"],),
            ).fetchone()
            legacy_ref = conn.execute(
                "SELECT 1 FROM measurement_receipts WHERE evidence=? LIMIT 1",
                (f"sha256:{staged['digest']}",),
            ).fetchone()
            if not still_staged and not still_ref and not legacy_ref:
                conn.execute("DELETE FROM measurement_sources WHERE digest=?", (staged["digest"],))

    def record(self, payload):
        return self.record_many([payload])

    def record_many(self, payloads, *, max_rows=1000, source=None, pre_staged_token=None):
        if self.freeze_writes:
            raise MeasurementWritesFrozenError("Measurement writes are frozen for cutover maintenance")
        if not isinstance(payloads, list) or not 1 <= len(payloads) <= max_rows:
            raise ValueError(f"a batch must contain 1 to {max_rows} receipts")
        receipts = [_validate(payload) for payload in payloads]

        if self.authority == "pod":
            with self._write_lock:
                # Resolve all mappings fail-closed BEFORE staging or network calls
                mappings = list({self.pod_client.config.resolve_resource(r[0]) for r in receipts})
                source_meta: dict[str, tuple[int, str]] | None = None
                if source is not None:
                    digest, body, ext = source
                    source_meta = {digest: (len(body), ext)}
                else:
                    # Reference-only write (source=None):
                    # Fail closed if any referenced sha256 digest exists locally in an uncommitted/pending
                    # state so concurrent rollback of an in-flight import can NEVER delete evidence
                    # referenced by this publish, and preserve recorded (byteSize, extension) ONLY for
                    # committed local source blobs (#11).
                    ref_targets: dict[str, set[tuple[str, str, str]]] = {}
                    for r in receipts:
                        if isinstance(r[9], str) and r[9].startswith("sha256:") and len(r[9]) == 71:
                            dig = r[9].split("sha256:", 1)[1]
                            m = self.pod_client.config.resolve_resource(r[0])
                            ref_targets.setdefault(dig, set()).add((r[0], m.tenant_id, m.resource_id))
                    if ref_targets:
                        digests = sorted(ref_targets.keys())
                        placeholders = ",".join("?" for _ in digests)
                        with closing(self.store._connect()) as conn, conn:
                            conn.execute("BEGIN IMMEDIATE")
                            local_blobs = {
                                row[0]: (int(row[1]), str(row[2]))
                                for row in conn.execute(
                                    f"SELECT digest, length(content), extension FROM measurement_sources "
                                    f"WHERE digest IN ({placeholders})",
                                    digests,
                                ).fetchall()
                            }
                            staged_digests = {
                                row[0]
                                for row in conn.execute(
                                    f"SELECT DISTINCT digest FROM measurement_evidence_staging "
                                    f"WHERE digest IN ({placeholders})",
                                    digests,
                                ).fetchall()
                            }
                            indexed_rows = conn.execute(
                                f"SELECT digest, tenant_id, resource_id, committed FROM measurement_evidence_index "
                                f"WHERE digest IN ({placeholders})",
                                digests,
                            ).fetchall()
                            indexed_digests = {row[0] for row in indexed_rows}
                            committed_owners = {
                                (row[0], row[1], row[2])
                                for row in indexed_rows
                                if row[3] == 1
                            }
                            legacy_owners = {
                                (row[1].split("sha256:", 1)[1], row[0])
                                for row in conn.execute(
                                    f"SELECT DISTINCT domain, evidence FROM measurement_receipts "
                                    f"WHERE evidence IN ({placeholders})",
                                    [f"sha256:{d}" for d in digests],
                                ).fetchall()
                            }
                        for dig, targets in ref_targets.items():
                            is_local = dig in local_blobs or dig in staged_digests or dig in indexed_digests
                            if not is_local:
                                continue
                            for dom, tid, rid in targets:
                                if (dig, tid, rid) not in committed_owners and (dig, dom) not in legacy_owners:
                                    raise ValueError(
                                        "referenced local source evidence is not committed yet; "
                                        "wait for the source import to commit before referencing it"
                                    )
                        committed_meta = {
                            dig: local_blobs[dig]
                            for dig in digests
                            if dig in local_blobs
                        }
                        if committed_meta:
                            source_meta = committed_meta
                # Stage raw bytes durably BEFORE publishing observations to pod (or claim pre-staged hosted lease)
                if pre_staged_token is not None:
                    staged = self._claim_pre_staged_source(source, mappings, pre_staged_token)
                else:
                    staged = self._stage_source(source, mappings)
                try:
                    result = self.pod_client.record_receipts(
                        receipts,
                        source_meta=source_meta,
                        allow_multi_group=(source is not None),
                    )
                except Exception as exc:
                    # Only delete this operation's staging lease when publication definitively failed
                    # BEFORE any pod commit. Preserve staged bytes on ambiguous transport/timeout,
                    # malformed responses, or multi-chunk partial errors so committed pod observations
                    # NEVER lose their local evidence bytes!
                    ambiguous = bool(getattr(exc, "_orrery_ambiguous_publish", False))
                    partial = bool(getattr(exc, "_orrery_partial_publish", False))
                    if not ambiguous and not partial:
                        self._rollback_staged_source(staged)
                        if pre_staged_token is not None:
                            exc._orrery_state_dirty = True  # type: ignore[attr-defined]
                    elif staged is not None:
                        exc._orrery_state_dirty = True  # type: ignore[attr-defined]
                    raise
                self._commit_staged_source(staged)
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

        return build_overview_from_rows(
            rows,
            domains,
            membership,
            authority=self.authority,
            coverage_by_domain=coverage_by_domain,
            api_version=self.pod_client.api_version if self.pod_client is not None else None,
            tenants=self.pod_client.config.all_tenants() if self.pod_client is not None else None,
        )

    def _declared_domains(self):
        with closing(self.store._connect()) as conn:
            domains = PRIORITY_DOMAINS.union(row[0].lower() for row in conn.execute(
                "SELECT DISTINCT domain FROM projects WHERE domain <> ''")
                if not row[0].lower().endswith(".example"))
            membership = {row["domain"]: dict(row) for row in conn.execute("SELECT * FROM measurement_portfolio")}
            domains.update(membership)
        return domains

    def search_summary(self):
        if self.authority != "pod":
            return {"available": False, "reason": "Search performance needs the shared Measurement Pod.", "period": None, "sites": [], "unmapped": []}
        return self.pod_client.read_search_summary(self._declared_domains())

    def search_site(self, domain, by, end=None):
        if self.authority != "pod":
            return {"available": False, "reason": "Search performance needs the shared Measurement Pod."}
        return self.pod_client.read_search_site(domain, by, end)

    def collector_matrix(self):
        domains = self._declared_domains()
        if self.authority == "pod":
            result = self.pod_client.read_collector_matrix(domains)
        else:
            sorted_domains = sorted(domains)
            result = {
                "authority": self.authority,
                "available": False,
                "reason": "Scheduled GSC & Bing collectors require measurement-pod authority.",
                "api_version": None,
                "sites": [
                    {"domain": d, "resource_id": None, "tenant_id": None, "gsc": None, "bing": None}
                    for d in sorted_domains
                ],
                "accounts": [],
                "summary": {
                    "total_sites": len(sorted_domains),
                    "total_schedules": 0,
                    "gsc_schedules": 0,
                    "bing_schedules": 0,
                    "fresh": 0,
                    "stale": 0,
                    "failing": 0,
                    "blocked": 0,
                    "never_collected": 0,
                    "disabled": 0,
                    "unscheduled_sites": len(sorted_domains),
                },
            }

        if self.accounts_client is not None:
            try:
                acc = self.accounts_client.read_matrix(asset_kind="site")
                sites_by_domain = acc.get("sites_by_domain") or {}
                for row in result.get("sites") or []:
                    dom = (row.get("domain") or "").lower()
                    owned = sites_by_domain.get(dom)
                    if owned is not None:
                        provs = owned.get("providers") or {}
                        row["accounts_ownership"] = {
                            "asset_id": owned.get("asset_id"),
                            "brand_group": owned.get("brand_group"),
                            "gsc": provs.get("gsc"),
                            "bing": provs.get("bing_webmaster"),
                            "cloudflare": provs.get("cloudflare"),
                            "missing_providers": owned.get("missing_providers") or [],
                        }
                result["accounts_pod"] = {
                    "available": True,
                    "tenant_id": acc.get("tenant_id"),
                    "vault_backends": acc.get("vault_backends") or [],
                    "overlaps": acc.get("overlaps") or [],
                    "summary": acc.get("summary") or {},
                }
            except AccountsPodError:
                result["accounts_pod"] = {"available": False, "status": "unavailable"}

        return result


def build_overview_from_rows(
    rows,
    domains,
    membership,
    *,
    authority="local",
    coverage_by_domain=None,
    api_version=None,
    tenants=None,
):
    """Canonical runtime overview projection (shared by MeasurementService.overview and migration reconciliation)."""
    cov_map = coverage_by_domain or {}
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
        if authority == "pod":
            prop_entry["coverage"] = cov_map.get(domain, [])
        properties.append(prop_entry)

    result = {"properties": properties, "weekly_search": _weekly_search(properties)}
    if authority == "pod":
        result["authority"] = "pod"
        if api_version is not None:
            result["api_version"] = api_version
        if tenants is not None:
            result["tenants"] = tenants
    return result


def _weekly_search(properties):
    # Only unfiltered Web property totals qualify. Page/query totals use different aggregation.
    methods = re.compile(r"GSC Chart\.csv \| [^|]+ \| Search type=Web(?: \(text-based\))? \| Mon-Sun$")
    observed = {}
    incompatible_domains = {}
    windows = set()
    for prop in properties:
        data = observed[prop["domain"]] = {}
        for series in prop["series"]:
            if series["metric"] not in ("gsc_clicks", "gsc_impressions") or series["scope"] != "Property":
                continue
            if not methods.fullmatch(series["method"]):
                continue
            if series.get("comparable") is False:
                incompatible_domains[prop["domain"]] = series.get("incompatibility_reason") or "Incompatible metric series"
                continue
            for item in series["history"]:
                end = date.fromisoformat(item["end_date"])
                start = date.fromisoformat(item["start_date"])
                if start.weekday() != 0 or end - start != timedelta(days=6):
                    continue
                windows.add(end)
                by_method = data.setdefault(end, {}).setdefault(series["method"], {})
                by_method.setdefault(series["metric"], set()).add(item["value"])
    if not windows and not incompatible_domains:
        return None
    end = max(windows) if windows else None
    output = []
    for domain, data in observed.items():
        if domain in incompatible_domains:
            output.append(dict(
                domain=domain, clicks=None, impressions=None,
                previous_clicks=None, previous_impressions=None,
                method=None, status="incompatible",
                incompatibility_reason=incompatible_domains[domain],
            ))
            continue
        row = dict(domain=domain, clicks=None, impressions=None, previous_clicks=None,
                   previous_impressions=None, method=None, status="stale" if data else "missing")
        current = data.get(end, {}) if end is not None else {}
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
    return {
        "start_date": str(end - timedelta(days=6)) if end is not None else None,
        "end_date": str(end) if end is not None else None,
        "properties": output,
    }
