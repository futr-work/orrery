"""Protected SQLite snapshot, digest-bound idempotent migration, and full reconciliation CLI (#11).

Subcommands:
  snapshot  Create a fresh mode-0600 SQLite Online Backup + manifest JSON (never overwrites
            existing files or aliases the live source DB).
  migrate   Verify manifest digest & size before opening the snapshot strictly in SQLite
            read-only/immutable mode, translate all receipts & portfolio resources via the
            REQUIRED explicit resource map, verify idempotent replay, and run full reconciliation.
  verify    Read-only reconciliation comparing a manifest-bound snapshot against the pod
            (verifying authoritative stored valueNum/valueText, observation->evidence linkage,
            resource ownership on evidence handles, weekly_search parity, and source bytes/SHA-256).

Never modifies the live Orrery database, invents tenant mappings, or prints private data/credentials.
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
from measurement import PRIORITY_DOMAINS, _observation, build_overview_from_rows  # noqa: E402
from measurement_pod import (  # noqa: E402
    MeasurementPodClient,
    MeasurementPodConfig,
    ORRERY_METRIC_DEFINITIONS,
    PINNED_MEASUREMENT_API_VERSION,
    evidence_id_for_ref,
    format_decimal_ratio,
    infer_source_name,
    parse_resource_map,
    sanitize_evidence_ref,
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _paths_alias(a: Path, b: Path) -> bool:
    if os.path.realpath(str(a)) == os.path.realpath(str(b)):
        return True
    if a.exists() and b.exists():
        try:
            return os.path.samefile(a, b)
        except OSError:
            return False
    return False


def create_protected_snapshot(source_db: Path, dest_snapshot: Path, manifest_path: Path) -> dict[str, Any]:
    """Create a fresh mode-0600 SQLite Online Backup from source_db (read-only) and manifest JSON."""
    if not source_db.is_file():
        raise FileNotFoundError(f"Source database does not exist: {source_db}")
    if _paths_alias(source_db, dest_snapshot):
        raise ValueError("Refusing snapshot: destination aliases the live source database")
    if _paths_alias(source_db, manifest_path) or _paths_alias(dest_snapshot, manifest_path):
        raise ValueError("Refusing snapshot: manifest path aliases source or destination database")
    if dest_snapshot.exists():
        raise FileExistsError(f"Refusing to overwrite existing snapshot: {dest_snapshot}")
    if manifest_path.exists():
        raise FileExistsError(f"Refusing to overwrite existing manifest: {manifest_path}")

    dest_snapshot.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)

    fd = os.open(str(dest_snapshot), os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
    os.close(fd)
    try:
        with closing(sqlite3.connect(f"file:{source_db}?mode=ro", uri=True)) as src, \
             closing(sqlite3.connect(str(dest_snapshot))) as dst:
            src.backup(dst)
        os.chmod(dest_snapshot, 0o600)

        sha256_hex = _sha256_file(dest_snapshot)
        byte_size = dest_snapshot.stat().st_size

        with closing(sqlite3.connect(f"file:{dest_snapshot}?mode=ro&immutable=1", uri=True)) as ro:
            quick_check = [tuple(r) for r in ro.execute("PRAGMA quick_check").fetchall()]
            if quick_check != [("ok",)]:
                raise RuntimeError(f"Snapshot quick_check failed: {quick_check!r}")
            journal_mode = ro.execute("PRAGMA journal_mode").fetchone()[0]
            receipt_count = ro.execute("SELECT COUNT(*) FROM measurement_receipts").fetchone()[0]
            source_count = ro.execute("SELECT COUNT(*) FROM measurement_sources").fetchone()[0]
            portfolio_rows = ro.execute("SELECT COUNT(*) FROM measurement_portfolio").fetchone()[0]
            distinct_domains = ro.execute("SELECT COUNT(DISTINCT domain) FROM measurement_portfolio").fetchone()[0]

        manifest = {
            "source_locator": os.path.realpath(str(source_db)),
            "snapshot_path": os.path.realpath(str(dest_snapshot)),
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
        mfd = os.open(str(manifest_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(mfd, "w", encoding="utf-8") as mf:
            json.dump(manifest, mf, indent=2)
        return manifest
    except Exception:
        if dest_snapshot.exists():
            try:
                dest_snapshot.unlink()
            except OSError:
                pass
        raise


def admit_protected_snapshot(snapshot_path: Path, manifest_path: Path) -> dict[str, Any]:
    """Enforce digest-bound admission: verify manifest, non-live path, byte_size, and SHA-256."""
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Snapshot manifest is required for admission: {manifest_path}")
    if not snapshot_path.is_file():
        raise FileNotFoundError(f"Protected snapshot not found: {snapshot_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("quick_check") != "ok":
        raise ValueError("Invalid or incomplete snapshot manifest")
    source_locator = manifest.get("source_locator")
    if isinstance(source_locator, str) and source_locator and _paths_alias(snapshot_path, Path(source_locator)):
        raise ValueError("Refusing admission: snapshot path aliases the live source database")
    actual_size = snapshot_path.stat().st_size
    if actual_size != manifest.get("byte_size"):
        raise ValueError(f"Snapshot byte_size mismatch: expected {manifest.get('byte_size')}, got {actual_size}")
    actual_sha = _sha256_file(snapshot_path)
    if actual_sha != manifest.get("sha256"):
        raise ValueError("Snapshot SHA-256 digest mismatch against manifest")
    return manifest


def _open_readonly_snapshot(snapshot_path: Path, manifest_path: Path) -> sqlite3.Connection:
    admit_protected_snapshot(snapshot_path, manifest_path)
    conn = sqlite3.connect(f"file:{snapshot_path}?mode=ro&immutable=1", uri=True)
    if [tuple(r) for r in conn.execute("PRAGMA quick_check").fetchall()] != [("ok",)]:
        conn.close()
        raise RuntimeError("Protected snapshot failed PRAGMA quick_check")
    conn.row_factory = sqlite3.Row
    return conn


def _snapshot_data(snapshot_path: Path, manifest_path: Path) -> dict[str, Any]:
    with closing(_open_readonly_snapshot(snapshot_path, manifest_path)) as conn:
        receipts_asc = [
            (
                row["domain"], row["metric"], row["scope"], row["method"],
                row["start_date"], row["end_date"], row["run_id"],
                row["numerator"], row["denominator"], row["evidence"],
            )
            for row in conn.execute(
                "SELECT domain, metric, scope, method, start_date, end_date, run_id, numerator, denominator, evidence "
                "FROM measurement_receipts ORDER BY rowid ASC"
            ).fetchall()
        ]
        receipts_desc = [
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
            row["digest"]: (bytes(row["content"]), row["extension"], hashlib.sha256(row["content"]).hexdigest())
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
        "receipts": receipts_asc,
        "receipts_desc": receipts_desc,
        "sources": sources,
        "declared_domains": declared,
        "membership": membership,
    }


def reconcile_snapshot_with_pod(
    snapshot_path: Path,
    manifest_path: Path,
    client: MeasurementPodClient,
) -> dict[str, Any]:
    """Read-only reconciliation verifying stored values, evidence linkage, provenance, comparability, and runtime projection parity."""
    snap = _snapshot_data(snapshot_path, manifest_path)
    receipts = snap["receipts"]
    sources = snap["sources"]
    declared = snap["declared_domains"]
    membership = snap["membership"]

    corrupted_sources = [d for d, (_blob, _ext, actual_sha) in sources.items() if actual_sha != d]

    expected_by_id: dict[tuple[Any, ...], tuple[Any, ...]] = {}
    for rec in receipts:
        expected_by_id[rec[:7]] = rec[7:]

    pod_rows, pod_cov, all_domains = client.read_observations(declared)
    actual_by_id: dict[tuple[Any, ...], dict[str, Any]] = {}
    duplicate_pod_identities = 0
    for row in pod_rows:
        ident = (
            row["domain"], row["metric"], row["scope"], row["method"],
            row["start_date"], row["end_date"], row["run_id"],
        )
        if ident in actual_by_id:
            duplicate_pod_identities += 1
        actual_by_id[ident] = row

    missing_in_pod = len(set(expected_by_id) - set(actual_by_id))
    extra_in_pod = len(set(actual_by_id) - set(expected_by_id))
    value_mismatches = 0
    evidence_link_mismatches = 0
    provenance_mismatches = 0

    for ident, exp_tail in expected_by_id.items():
        act_row = actual_by_id.get(ident)
        if act_row is None:
            continue
        domain, metric = ident[0], ident[1]
        mapping = client.config.resolve_resource(domain)
        exp_num, exp_den, exp_ev = exp_tail
        act_num, act_den, act_ev = act_row["numerator"], act_row["denominator"], act_row["evidence"]
        num_ok = (
            not isinstance(exp_num, bool)
            and not isinstance(act_num, bool)
            and exp_num == act_num
        )
        den_ok = (
            not isinstance(exp_den, bool)
            and not isinstance(act_den, bool)
            and exp_den == act_den
        )
        defn = ORRERY_METRIC_DEFINITIONS[metric]
        if defn["valueType"] == "integer":
            stored_ok = act_row.get("stored_value_num") == int(exp_num)
        else:
            expected_text = format_decimal_ratio(exp_num, int(exp_den))
            stored_ok = act_row.get("stored_value_text") == expected_text
            if int(exp_den) == 0:
                stored_ok = stored_ok and act_row.get("value") is None and act_row.get("value_status") == "unknown"

        expected_sanitized_ev = sanitize_evidence_ref(exp_ev)
        if not (num_ok and den_ok and expected_sanitized_ev == act_ev and stored_ok):
            value_mismatches += 1

        expected_ev_id, _ = evidence_id_for_ref(
            exp_ev,
            tenant_id=mapping.tenant_id,
            resource_id=mapping.resource_id,
        )
        if act_row.get("evidence_id") != expected_ev_id:
            evidence_link_mismatches += 1

        expected_source = infer_source_name(metric)
        expected_def_version = defn["version"]
        if (
            act_row.get("source") != expected_source
            or act_row.get("definition_version") != expected_def_version
            or act_row.get("comparable") is not True
        ):
            provenance_mismatches += 1

    # Reuse the EXACT canonical runtime projection (including comparability suppression & weekly_search)
    snap_obs_rows = [
        {
            **_observation({
                "domain": r[0], "metric": r[1], "scope": r[2], "method": r[3],
                "start_date": r[4], "end_date": r[5], "run_id": r[6],
                "numerator": r[7], "denominator": r[8], "evidence": sanitize_evidence_ref(r[9]),
            }),
            "source": infer_source_name(r[1]),
            "definition_version": ORRERY_METRIC_DEFINITIONS[r[1]]["version"],
            "comparable": True,
            "incompatibility_reason": None,
        }
        for r in snap["receipts_desc"]
    ]
    snap_overview = build_overview_from_rows(snap_obs_rows, declared, membership, authority="local")
    pod_overview = build_overview_from_rows(
        pod_rows,
        all_domains,
        membership,
        authority="pod",
        coverage_by_domain=pod_cov,
        api_version=client.api_version,
        tenants=client.config.all_tenants(),
    )
    weekly_match = snap_overview["weekly_search"] == pod_overview["weekly_search"]

    incompatible_series = sum(
        1
        for prop in pod_overview["properties"]
        for s in prop["series"]
        if s.get("comparable") is not True
    )

    def _series_fingerprint(overview: dict[str, Any]) -> dict[str, list[tuple[Any, ...]]]:
        fp: dict[str, list[tuple[Any, ...]]] = {}
        for prop in overview["properties"]:
            rows_fp = [
                (
                    s["metric"], s["scope"], s["method"],
                    s["start_date"], s["end_date"], s["run_id"],
                    s["numerator"], s["denominator"], s["value"], s["evidence"],
                    s["previous"], s["previous_window"], s["previous_denominator"], s["previous_evidence"],
                    s["delta"],
                    s.get("source"), s.get("definition_version"),
                    s.get("comparable"), s.get("incompatibility_reason"),
                )
                for s in prop["series"]
            ]
            if rows_fp:
                fp[prop["domain"]] = rows_fp
        return fp

    series_projection_match = _series_fingerprint(snap_overview) == _series_fingerprint(pod_overview)

    # Verify every receipt-referenced source blob: pod metadata, tenantId, resourceId ownership, byteSize & SHA-256
    referenced_by_domain: dict[str, set[str]] = {}
    for rec in receipts:
        if isinstance(rec[9], str) and rec[9].startswith("sha256:"):
            dig = rec[9].split("sha256:", 1)[1]
            if dig in sources:
                referenced_by_domain.setdefault(dig, set()).add(rec[0])

    unreferenced_sources = len(set(sources) - set(referenced_by_domain))
    verified_evidence_handles = 0
    missing_evidence_handles = 0
    for digest, ref_domains in sorted(referenced_by_domain.items()):
        blob, _ext, actual_sha = sources[digest]
        if actual_sha != digest:
            missing_evidence_handles += 1
            continue
        all_doms_ok = True
        for dom in sorted(ref_domains):
            mapping = client.config.resolve_resource(dom)
            ev_id, _ = evidence_id_for_ref(
                f"sha256:{digest}",
                tenant_id=mapping.tenant_id,
                resource_id=mapping.resource_id,
            )
            ev_meta = client.query_evidence_metadata(ev_id, mapping.tenant_id, _verify=False)
            if (
                ev_meta is None
                or ev_meta.get("sha256") != digest
                or ev_meta.get("byteSize") != len(blob)
                or ev_meta.get("tenantId") != mapping.tenant_id
                or ev_meta.get("resourceId") != mapping.resource_id
            ):
                all_doms_ok = False
                break
        if all_doms_ok:
            verified_evidence_handles += 1
        else:
            missing_evidence_handles += 1

    ok = (
        missing_in_pod == 0
        and extra_in_pod == 0
        and value_mismatches == 0
        and evidence_link_mismatches == 0
        and provenance_mismatches == 0
        and incompatible_series == 0
        and duplicate_pod_identities == 0
        and len(corrupted_sources) == 0
        and missing_evidence_handles == 0
        and weekly_match
        and series_projection_match
    )
    return {
        "reconciled": ok,
        "api_version": client.api_version,
        "snapshot_receipts": len(expected_by_id),
        "pod_observations": len(actual_by_id),
        "missing_in_pod": missing_in_pod,
        "extra_in_pod": extra_in_pod,
        "value_mismatches": value_mismatches,
        "evidence_link_mismatches": evidence_link_mismatches,
        "provenance_mismatches": provenance_mismatches,
        "incompatible_series": incompatible_series,
        "duplicate_pod_identities": duplicate_pod_identities,
        "weekly_search_match": weekly_match,
        "series_projection_match": series_projection_match,
        "snapshot_sources": len(sources),
        "referenced_sources": len(referenced_by_domain),
        "unreferenced_sources": unreferenced_sources,
        "corrupted_sources": len(corrupted_sources),
        "verified_evidence_handles": verified_evidence_handles,
        "missing_evidence_handles": missing_evidence_handles,
        "declared_domains": len(declared),
    }


def migrate_snapshot_to_pod(
    snapshot_path: Path,
    manifest_path: Path,
    client: MeasurementPodClient,
    *,
    verify_replay: bool = True,
) -> dict[str, Any]:
    """Migrate a digest-bound read-only protected snapshot into the Measurement Pod and reconcile."""
    snap = _snapshot_data(snapshot_path, manifest_path)
    receipts = snap["receipts"]
    sources = snap["sources"]
    declared = snap["declared_domains"]

    # Fail closed BEFORE ANY network call if any snapshot domain lacks an explicit resource_map
    # entry, spans multiple tenants, or exceeds the atomic staged observation ceiling (#11).
    all_domains = declared | {r[0] for r in receipts}
    snapshot_tenants: set[str] = set()
    for domain in sorted(all_domains):
        snapshot_tenants.add(client.config.resolve_resource(domain).tenant_id)
    if len(snapshot_tenants) > 1:
        raise ValueError(
            "pod authority requires a single tenant per atomic migration; "
            "partition multi-tenant snapshots by tenant before migrating"
        )
    if receipts:
        client.validate_receipts_admission(receipts, allow_multi_group=True)

    client.verify_version()
    for tid in sorted(snapshot_tenants) if snapshot_tenants else client.config.all_tenants():
        client.ensure_definitions(tid)
    for domain in sorted(all_domains):
        client.ensure_resource(domain)

    source_meta = {d: (len(blob), ext) for d, (blob, ext, _sha) in sources.items()}
    first_pass = (
        client.record_receipts(receipts, source_meta=source_meta, legacy_context="unknown", allow_multi_group=True)
        if receipts else {"inserted": 0, "duplicates": 0}
    )

    replay_pass = None
    if verify_replay and receipts:
        sample = receipts[:25]
        replay_pass = client.record_receipts(
            sample, source_meta=source_meta, legacy_context="unknown", allow_multi_group=True
        )
        if replay_pass["inserted"] != 0:
            raise RuntimeError(f"Idempotent replay inserted unexpected rows: {replay_pass}")

    reconciliation = reconcile_snapshot_with_pod(snapshot_path, manifest_path, client)
    return {
        "first_pass": first_pass,
        "replay_check": replay_pass,
        "reconciliation": reconciliation,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_snap = sub.add_parser("snapshot", help="Create fresh mode-0600 Online Backup snapshot + manifest")
    p_snap.add_argument("--source", type=Path, required=True)
    p_snap.add_argument("--dest", type=Path, required=True)
    p_snap.add_argument("--manifest", type=Path, required=True)

    for name in ("migrate", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--snapshot", type=Path, required=True)
        p.add_argument("--manifest", type=Path, required=True)
        p.add_argument("--pod-url", default=os.environ.get("ORRERY_MEASUREMENT_POD_URL", ""))
        p.add_argument("--tenant-id", default=os.environ.get("ORRERY_MEASUREMENT_TENANT_ID", "orrery"))
        p.add_argument("--resource-map", type=Path, help="Path to explicit domain->(tenantId,resourceId) JSON map")
        p.add_argument("--expected-version", default=PINNED_MEASUREMENT_API_VERSION)
        p.add_argument("--batch-size", type=int, default=200)
        p.add_argument("--allow-loopback-http", action="store_true")
        if name == "migrate":
            p.add_argument("--skip-replay-check", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "snapshot":
        result = create_protected_snapshot(args.source, args.dest, args.manifest)
        print(json.dumps(result, indent=2))
        return 0

    token = os.environ.get("ORRERY_MEASUREMENT_POD_TOKEN", "").strip()
    raw_ev_token = os.environ.get("ORRERY_MEASUREMENT_RAW_EVIDENCE_TOKEN", "").strip() or None
    if args.resource_map:
        rmap = parse_resource_map(args.resource_map.read_text(encoding="utf-8"), default_tenant_id=args.tenant_id)
    elif os.environ.get("ORRERY_MEASUREMENT_RESOURCE_MAP_FILE"):
        rmap = parse_resource_map(
            Path(os.environ["ORRERY_MEASUREMENT_RESOURCE_MAP_FILE"]).read_text(encoding="utf-8"),
            default_tenant_id=args.tenant_id,
        )
    elif os.environ.get("ORRERY_MEASUREMENT_RESOURCE_MAP"):
        rmap = parse_resource_map(os.environ["ORRERY_MEASUREMENT_RESOURCE_MAP"], default_tenant_id=args.tenant_id)
    else:
        parser.error(
            "Explicit resource map is required via --resource-map, ORRERY_MEASUREMENT_RESOURCE_MAP_FILE, "
            "or ORRERY_MEASUREMENT_RESOURCE_MAP (implicit hostname-to-tenant derivation is disallowed)"
        )

    config = MeasurementPodConfig(
        base_url=args.pod_url,
        bearer_token=token,
        resource_map=rmap,
        tenant_id=args.tenant_id,
        raw_evidence_token=raw_ev_token,
        expected_api_version=args.expected_version,
        batch_size=args.batch_size,
        allow_loopback_http=args.allow_loopback_http or (
            os.environ.get("ORRERY_MEASUREMENT_ALLOW_LOOPBACK_HTTP", "").strip().lower() in {"1", "true", "yes"}
        ),
    )
    client = MeasurementPodClient(config)
    if args.cmd == "migrate":
        result = migrate_snapshot_to_pod(
            args.snapshot, args.manifest, client, verify_replay=not args.skip_replay_check
        )
        print(json.dumps(result, indent=2))
        return 0 if result["reconciliation"]["reconciled"] else 1
    result = reconcile_snapshot_with_pod(args.snapshot, args.manifest, client)
    print(json.dumps(result, indent=2))
    return 0 if result["reconciled"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
