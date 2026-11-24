"""Protected SQLite snapshot, idempotent migration, and reconciliation CLI for Measurement Pod (#11).

Subcommands:
  snapshot  Create a transaction-consistent SQLite Online Backup (mode 0600) + manifest JSON.
  migrate   Read a completed snapshot ONLY in SQLite read-only/immutable mode, translate all
            Orrery measurement receipts & portfolio resources into the shared Measurement Pod,
            verify idempotent replay, and run full count/value/denominator/digest reconciliation.
  verify    Read-only reconciliation comparing a protected snapshot against the Measurement Pod
            without mutating either store.

Never modifies the live Orrery database or prints private row payloads/credentials.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import sys
import time
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from measurement import PRIORITY_DOMAINS, _observation, _previous, _weekly_search  # noqa: E402
from measurement_pod import (  # noqa: E402
    MeasurementPodClient,
    MeasurementPodConfig,
    ORRERY_METRIC_DEFINITIONS,
    PINNED_MEASUREMENT_API_VERSION,
)


def create_protected_snapshot(source_db: Path, dest_snapshot: Path, manifest_path: Path | None = None) -> dict[str, Any]:
    """Create a mode-0600 SQLite Online Backup from source_db (read-only) and verify integrity."""
    if not source_db.is_file():
        raise FileNotFoundError(f"Source database does not exist: {source_db}")
    dest_snapshot.parent.mkdir(parents=True, exist_ok=True)
    if dest_snapshot.exists():
        dest_snapshot.unlink()

    fd = os.open(str(dest_snapshot), os.O_CREAT | os.O_RDWR | os.O_TRUNC, 0o600)
    os.close(fd)

    with closing(sqlite3.connect(f"file:{source_db}?mode=ro", uri=True)) as src, \
         closing(sqlite3.connect(str(dest_snapshot))) as dst:
        src.backup(dst)
    os.chmod(dest_snapshot, 0o600)

    digest_hash = hashlib.sha256()
    with open(dest_snapshot, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest_hash.update(chunk)
    sha256_hex = digest_hash.hexdigest()
    byte_size = dest_snapshot.stat().st_size

    with closing(sqlite3.connect(f"file:{dest_snapshot}?mode=ro&immutable=1", uri=True)) as ro:
        quick_check = ro.execute("PRAGMA quick_check").fetchall()
        if quick_check != [("ok",)]:
            raise RuntimeError(f"Snapshot quick_check failed: {quick_check!r}")
        journal_mode = ro.execute("PRAGMA journal_mode").fetchone()[0]
        receipt_count = ro.execute("SELECT COUNT(*) FROM measurement_receipts").fetchone()[0]
        source_count = ro.execute("SELECT COUNT(*) FROM measurement_sources").fetchone()[0]
        portfolio_rows = ro.execute("SELECT COUNT(*) FROM measurement_portfolio").fetchone()[0]
        distinct_domains = ro.execute("SELECT COUNT(DISTINCT domain) FROM measurement_portfolio").fetchone()[0]

    manifest = {
        "source_locator": str(source_db),
        "snapshot_path": str(dest_snapshot),
        "checkpoint_time_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "byte_size": byte_size,
        "sha256": sha256_hex,
        "quick_check": "ok",
        "journal_mode": journal_mode,
        "receipt_count": receipt_count,
        "source_count": source_count,
        "portfolio_rows": portfolio_rows,
        "distinct_portfolio_domains": distinct_domains,
    }
    if manifest_path is not None:
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        mfd = os.open(str(manifest_path), os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(mfd, "w", encoding="utf-8") as mf:
            json.dump(manifest, mf, indent=2)
    return manifest


def _open_readonly_snapshot(snapshot_path: Path) -> sqlite3.Connection:
    if not snapshot_path.is_file():
        raise FileNotFoundError(f"Protected snapshot not found: {snapshot_path}")
    conn = sqlite3.connect(f"file:{snapshot_path}?mode=ro&immutable=1", uri=True)
    if [tuple(r) for r in conn.execute("PRAGMA quick_check").fetchall()] != [("ok",)]:
        conn.close()
        raise RuntimeError("Protected snapshot failed PRAGMA quick_check")
    conn.row_factory = sqlite3.Row
    return conn


def _snapshot_data(snapshot_path: Path) -> dict[str, Any]:
    with closing(_open_readonly_snapshot(snapshot_path)) as conn:
        receipts = [
            (
                row["domain"], row["metric"], row["scope"], row["method"],
                row["start_date"], row["end_date"], row["run_id"],
                row["numerator"], row["denominator"], row["evidence"],
            )
            for row in conn.execute(
                "SELECT domain, metric, scope, method, start_date, end_date, run_id, numerator, denominator, evidence "
                "FROM measurement_receipts ORDER BY end_date DESC, start_date DESC, rowid DESC"
            ).fetchall()
        ]
        sources = {
            row["digest"]: (len(row["content"]), row["extension"], hashlib.sha256(row["content"]).hexdigest())
            for row in conn.execute("SELECT digest, content, extension FROM measurement_sources").fetchall()
        }
        portfolio_domains = {
            row["domain"].lower()
            for row in conn.execute("SELECT DISTINCT domain FROM measurement_portfolio").fetchall()
            if row["domain"]
        }
        project_domains = {
            row["domain"].lower()
            for row in conn.execute("SELECT DISTINCT domain FROM projects WHERE domain <> ''").fetchall()
            if row["domain"] and not row["domain"].lower().endswith(".example")
        }
        membership = {
            row["domain"]: dict(row)
            for row in conn.execute("SELECT * FROM measurement_portfolio").fetchall()
        }
    declared = set(PRIORITY_DOMAINS) | portfolio_domains | project_domains
    return {
        "receipts": receipts,
        "sources": sources,
        "declared_domains": declared,
        "membership": membership,
    }


def _overview_from_rows(rows: list[dict[str, Any]], declared_domains: set[str], membership: dict[str, Any]) -> dict[str, Any]:
    by_domain: dict[str, dict[tuple[str, str, str], list[dict[str, Any]]]] = {d: {} for d in declared_domains}
    for obs in rows:
        by_series = by_domain.setdefault(obs["domain"], {})
        by_series.setdefault((obs["metric"], obs["scope"], obs["method"]), []).append(obs)
    properties = []
    for domain, series in sorted(by_domain.items()):
        summaries = []
        for _key, observations in sorted(series.items()):
            latest = observations[0]
            prior = _previous(latest, observations[1:])
            previous = prior["value"] if prior else None
            value = latest["value"]
            summaries.append({
                **latest,
                "previous": previous,
                "previous_window": prior["window"] if prior else None,
                "previous_denominator": prior["denominator"] if prior else None,
                "previous_evidence": prior["evidence"] if prior else None,
                "delta": value - previous if value is not None and previous is not None else None,
                "history": observations,
            })
        missing = sorted(set(ORRERY_METRIC_DEFINITIONS) - {k[0] for k in series})
        properties.append({
            "domain": domain,
            "inventory": membership.get(domain),
            "series": summaries,
            "missing_metrics": missing,
        })
    return {"properties": properties, "weekly_search": _weekly_search(properties)}


def reconcile_snapshot_with_pod(
    snapshot_path: Path,
    client: MeasurementPodClient,
) -> dict[str, Any]:
    """Read-only reconciliation comparing snapshot receipts, weekly search, and source digests against the pod."""
    snap = _snapshot_data(snapshot_path)
    receipts = snap["receipts"]
    sources = snap["sources"]
    declared = snap["declared_domains"]
    membership = snap["membership"]

    # Verify source blob integrity inside the snapshot itself
    corrupted_sources = [d for d, (_sz, _ext, actual_sha) in sources.items() if actual_sha != d]

    # Build expected map by exact 7-field identity
    expected_by_id: dict[tuple[Any, ...], tuple[Any, ...]] = {}
    for rec in receipts:
        expected_by_id[rec[:7]] = rec[7:]

    pod_rows, _cov, all_domains = client.read_observations(declared)
    actual_by_id: dict[tuple[Any, ...], tuple[Any, ...]] = {}
    duplicate_pod_identities = 0
    for row in pod_rows:
        ident = (
            row["domain"], row["metric"], row["scope"], row["method"],
            row["start_date"], row["end_date"], row["run_id"],
        )
        if ident in actual_by_id:
            duplicate_pod_identities += 1
        actual_by_id[ident] = (row["numerator"], row["denominator"], row["evidence"])

    missing_in_pod = len(set(expected_by_id) - set(actual_by_id))
    extra_in_pod = len(set(actual_by_id) - set(expected_by_id))
    value_mismatches = 0
    for ident, exp_tail in expected_by_id.items():
        act_tail = actual_by_id.get(ident)
        if act_tail is None:
            continue
        exp_num, exp_den, exp_ev = exp_tail
        act_num, act_den, act_ev = act_tail
        num_ok = (
            exp_num == act_num
            if isinstance(exp_num, int) and isinstance(act_num, int)
            else math.isclose(float(exp_num), float(act_num), rel_tol=1e-9, abs_tol=1e-9)
        )
        if not (num_ok and exp_den == act_den and exp_ev == act_ev):
            value_mismatches += 1

    # Compare weekly_search projections
    snap_obs_rows = [
        _observation({
            "domain": r[0], "metric": r[1], "scope": r[2], "method": r[3],
            "start_date": r[4], "end_date": r[5], "run_id": r[6],
            "numerator": r[7], "denominator": r[8], "evidence": r[9],
        })
        for r in receipts
    ]
    snap_overview = _overview_from_rows(snap_obs_rows, declared, membership)
    pod_overview = _overview_from_rows(pod_rows, all_domains, membership)
    weekly_match = snap_overview["weekly_search"] == pod_overview["weekly_search"]

    # Check immutable evidence handles for every receipt-referenced source blob
    referenced_digests = {
        rec[9].split("sha256:", 1)[1]
        for rec in receipts
        if isinstance(rec[9], str) and rec[9].startswith("sha256:") and rec[9].split("sha256:", 1)[1] in sources
    }
    unreferenced_sources = len(set(sources) - referenced_digests)
    verified_evidence_handles = 0
    missing_evidence_handles = 0
    for digest in sorted(referenced_digests):
        ev_meta = client.query_evidence_metadata(f"ev_{digest[:32]}")
        if ev_meta is not None and ev_meta.get("sha256") == digest:
            verified_evidence_handles += 1
        else:
            missing_evidence_handles += 1

    ok = (
        missing_in_pod == 0
        and extra_in_pod == 0
        and value_mismatches == 0
        and duplicate_pod_identities == 0
        and len(corrupted_sources) == 0
        and missing_evidence_handles == 0
        and weekly_match
    )
    return {
        "reconciled": ok,
        "api_version": client.api_version,
        "snapshot_receipts": len(expected_by_id),
        "pod_observations": len(actual_by_id),
        "missing_in_pod": missing_in_pod,
        "extra_in_pod": extra_in_pod,
        "value_mismatches": value_mismatches,
        "duplicate_pod_identities": duplicate_pod_identities,
        "weekly_search_match": weekly_match,
        "snapshot_sources": len(sources),
        "referenced_sources": len(referenced_digests),
        "unreferenced_sources": unreferenced_sources,
        "corrupted_sources": len(corrupted_sources),
        "verified_evidence_handles": verified_evidence_handles,
        "missing_evidence_handles": missing_evidence_handles,
        "declared_domains": len(declared),
    }


def migrate_snapshot_to_pod(
    snapshot_path: Path,
    client: MeasurementPodClient,
    *,
    verify_replay: bool = True,
) -> dict[str, Any]:
    """Migrate a read-only protected snapshot into the Measurement Pod and reconcile."""
    snap = _snapshot_data(snapshot_path)
    receipts = snap["receipts"]
    sources = snap["sources"]
    declared = snap["declared_domains"]

    client.verify_version()
    client.ensure_definitions(client.config.tenant_id)

    # Register all declared & measured site resources
    all_domains = declared | {r[0] for r in receipts}
    for domain in sorted(all_domains):
        client.ensure_resource(domain)

    source_meta = {d: (sz, ext) for d, (sz, ext, _sha) in sources.items()}
    first_pass = client.record_receipts(receipts, source_meta=source_meta, legacy_context="unknown") if receipts else {"inserted": 0, "duplicates": 0}

    replay_pass = None
    if verify_replay and receipts:
        # Prove idempotent replay on representative slice (first 25 receipts across runs)
        sample = receipts[:25]
        replay_pass = client.record_receipts(sample, source_meta=source_meta, legacy_context="unknown")
        if replay_pass["inserted"] != 0:
            raise RuntimeError(f"Idempotent replay inserted unexpected rows: {replay_pass}")

    reconciliation = reconcile_snapshot_with_pod(snapshot_path, client)
    return {
        "first_pass": first_pass,
        "replay_check": replay_pass,
        "reconciliation": reconciliation,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_snap = sub.add_parser("snapshot", help="Create mode-0600 Online Backup snapshot")
    p_snap.add_argument("--source", type=Path, required=True)
    p_snap.add_argument("--dest", type=Path, required=True)
    p_snap.add_argument("--manifest", type=Path)

    for name in ("migrate", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--snapshot", type=Path, required=True)
        p.add_argument("--pod-url", default=os.environ.get("ORRERY_MEASUREMENT_POD_URL", ""))
        p.add_argument("--tenant-id", default=os.environ.get("ORRERY_MEASUREMENT_TENANT_ID", "orrery"))
        p.add_argument("--expected-version", default=PINNED_MEASUREMENT_API_VERSION)
        p.add_argument("--batch-size", type=int, default=100)
        if name == "migrate":
            p.add_argument("--skip-replay-check", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "snapshot":
        result = create_protected_snapshot(args.source, args.dest, args.manifest)
        print(json.dumps(result, indent=2))
        return 0

    token = os.environ.get("ORRERY_MEASUREMENT_POD_TOKEN", "").strip()
    config = MeasurementPodConfig(
        base_url=args.pod_url,
        bearer_token=token,
        tenant_id=args.tenant_id,
        expected_api_version=args.expected_version,
        batch_size=args.batch_size,
    )
    client = MeasurementPodClient(config)
    if args.cmd == "migrate":
        result = migrate_snapshot_to_pod(args.snapshot, client, verify_replay=not args.skip_replay_check)
        print(json.dumps(result, indent=2))
        return 0 if result["reconciliation"]["reconciled"] else 1
    result = reconcile_snapshot_with_pod(args.snapshot, client)
    print(json.dumps(result, indent=2))
    return 0 if result["reconciled"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
