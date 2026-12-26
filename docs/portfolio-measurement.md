# Portfolio measurement

Open **Portfolio metrics** in Orrery. The weekly table aligns complete Monday–Sunday periods from Search Console. Each property’s scope and method appear beside its result. Use the detail filters to inspect a page, a search query, or a buyer question. Expand history to see the denominator and open the source receipt. The latest available week can lag the calendar. A missing date prevents that week from being scored.

## Google search performance

**Google search performance** compares the latest 28 collected days with the 28 before them for every property. It reads the shared Measurement Pod's scheduled Search Console data and needs a pod version with `/api/measurement/search/*`. Site totals are Search Console's own. An earlier figure appears only when every day in both periods was collected.

**Pages** and **Searches** rank one property's rows by estimated missed clicks. They cover identified searches only, because Search Console withholds rare ones. The estimate uses an illustrative click rate by position (`EXPECTED_CTR_CURVE`), not a rate measured for these sites. A property must be in the resource map to appear with figures; collected properties that are not are listed above the table.

## Record search and answer observations

Upload the original Search Console Performance ZIP in Portfolio metrics. Select the exact property used for the export, including the URL prefix or domain-property scope. The daily property chart supplies clicks, impressions, CTR and impression-weighted position. Pages and Queries are separate export-period slices. Their rows can have different denominators from the property chart.

For a buyer-question run, use the site's versioned config in `docs/inputs/`. From an authorized worker with the Factory Hub credential already available in its environment, run:

```sh
python3 scripts/run_question_benchmark.py --config docs/inputs/callfinix-buyer-questions-v1.json --output callfinix-new-run.json
```

Import the resulting JSON under its domain and brand. The method records the US Google results used as context. A mention or citation comes from an answer constrained to those sources. Changes to the question, question set version, retrieval depth, geography, or answer model can change what comparisons are valid. Preserve old receipts. Failed inference leaves answer metrics unknown. No ongoing collection is started by importing a receipt.

The command-line importer accepts larger files and requires the target local Orrery database explicitly:

```sh
python3 scripts/import_measurements.py gsc export.zip --domain callfinix.com --property https://callfinix.com/ --data-dir "$HOME/Library/Application Support/Orrery"
python3 scripts/import_measurements.py governor callfinix-new-run.json --domain callfinix.com --brand Callfinix --data-dir "$HOME/Library/Application Support/Orrery"
```

When `ORRERY_MEASUREMENT_AUTHORITY=local` (pre-cutover), original bytes and normalized observations share one SQLite transaction. When `ORRERY_MEASUREMENT_AUTHORITY=pod` (post-cutover), Orrery durably stages original immutable bytes locally (with tenant/resource ownership metadata) before publishing observations to the shared Measurement Pod, and commits ownership only after pod ingestion succeeds—never dual-writing observations to local `measurement_receipts`. Re-importing the same file is an idempotent no-op; conflicting replays fail atomically. Source ZIPs can include private search queries; raw downloads require server-side ownership and pod `evidence:read` authorization.

## Interpret coverage

A zero denominator has no rate (`value: null`, `value_status: unknown`—never stored or rendered as zero coverage). A test click, an indexing request, a published page or a completed crawl cannot establish organic traffic or conversions. Use the measurement API for dated URL Inspection observations and verified signup-click numerators and denominators. Keep signup intent distinct from a completed signup. New domains appear when a real project or a validated receipt introduces them.

To reconcile the declared portfolio, run `scripts/import_portfolio_coverage.py` with the Authority Network's current `PORTFOLIO.md` and the target local `--data-dir`. This includes literal hostnames labeled business-product or owned authority plus existing real Orrery projects and measured domains. Ambiguous grouped labels are reported for resolution. Membership is a coverage obligation, not proof of a live website or measured performance.

## Shared Measurement Pod Cutover & Rollback Runbook (#11)

- **Reviewed shared-core contract**: `futr-work/factory-pods` `0.2.0` (`ee8655c` / `pods/measurement`, MCP/API version pinned to `2026-07-28`, including single-transaction `POST /api/measurement/ingest-atomic` for up to 1,000 observations across up to 1,000 groups, invisible multi-chunk staged imports `POST /api/measurement/imports/{stage,:importId/commit,:importId/abort}` for up to 20,000 observations across up to 50 chunks, strict `evidence:read` authorization via `GET /api/measurement/evidence/:evidenceId/authorize`, and durable monotonic `recordSeq`) and private deployment overlay `hdiesel323/factory-fleet` (`346ac6f` / `deploy/measurement/wrangler.jsonc`).
- **Required server-side environment variables** (never exposed to browser):
  - `ORRERY_MEASUREMENT_AUTHORITY=pod` (default: `local`)
  - `ORRERY_MEASUREMENT_POD_URL=https://measurement-pod.walterhudson462.workers.dev` (`https://` required; loopback `http://` requires explicit `ORRERY_MEASUREMENT_ALLOW_LOOPBACK_HTTP=1`)
  - `ORRERY_MEASUREMENT_POD_TOKEN=<scoped-tenant-token>` (aggregate read/write credential; never grants raw evidence downloads by itself)
  - `ORRERY_MEASUREMENT_RAW_EVIDENCE_TOKEN=<dedicated-raw-evidence-token>` (separate credential required alongside per-resource `rawEvidenceAllowed: true` to serve `/api/measurement/evidence/<digest>`)
  - `ORRERY_MEASUREMENT_RESOURCE_MAP` or `ORRERY_MEASUREMENT_RESOURCE_MAP_FILE` (required explicit `{ "<domain>": { "tenantId": "...", "resourceId": "...", "resourceType": "site", "sourceResourceId": "...", "rawEvidenceAllowed": false } }`; implicit hostname-to-tenant derivation is rejected in both runtime and migration CLI)
  - `ORRERY_MEASUREMENT_POD_VERSION=2026-07-28` (revalidated on every operation boundary; mismatches fail closed with HTTP `503`)

### Cutover sequence (one authoritative writer)
1. **Freeze Orrery measurement writes**: set `ORRERY_MEASUREMENT_FREEZE_WRITES=1` and restart Orrery so writes fail closed with HTTP `503` while reads remain available.
2. **Create a fresh mode-0600 protected snapshot + manifest** (refuses live aliasing or overwriting existing files):
   ```sh
   python3 scripts/migrate_measurement_pod.py snapshot \
     --source "$HOME/Library/Application Support/Orrery/orrery.sqlite3" \
     --dest "$RUNTIME_ROOT/orrery-snapshot-$(date -u +%Y%m%dT%H%M%SZ).sqlite3" \
     --manifest "$RUNTIME_ROOT/orrery-snapshot-$(date -u +%Y%m%dT%H%M%SZ).manifest.json"
   ```
3. **Migrate & reconcile** using the digest-bound snapshot (opened strictly in SQLite `mode=ro&immutable=1`):
   ```sh
   python3 scripts/migrate_measurement_pod.py migrate \
     --snapshot "$SNAPSHOT" --manifest "$MANIFEST" \
     --resource-map "$RESOURCE_MAP_JSON"
   ```
   Confirm `"reconciled": true`, `"missing_in_pod": 0`, `"value_mismatches": 0`, `"evidence_link_mismatches": 0`, `"provenance_mismatches": 0`, `"incompatible_series": 0`, `"weekly_search_match": true`, and `"missing_evidence_handles": 0`.
4. **Flip authority**: set `ORRERY_MEASUREMENT_AUTHORITY=pod`, unset `ORRERY_MEASUREMENT_FREEZE_WRITES`, and restart Orrery. Historical local `measurement_receipts` remain frozen read-only audit/rollback state; all post-cutover writes go solely to the pod.

### Rollback procedure
- **Before flip**: discard the isolated pod destination, unset `ORRERY_MEASUREMENT_FREEZE_WRITES`, and keep `ORRERY_MEASUREMENT_AUTHORITY=local`.
- **After flip**: set `ORRERY_MEASUREMENT_FREEZE_WRITES=1` to halt shared writes immediately; either restore the pod D1 checkpoint or serve a read-only copy restored from the immutable pre-cutover snapshot (`ORRERY_MEASUREMENT_AUTHORITY=local`, `ORRERY_MEASUREMENT_FREEZE_WRITES=1`). Never resume two writers or silently merge divergent histories.
