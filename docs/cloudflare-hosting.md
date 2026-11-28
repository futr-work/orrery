# Cloudflare hosting

## Finding a saved report

Open **Saved reports → Website reports**. Every finished scan has a **Read report**
link that opens its native HTML report directly, plus **View findings** to open
the recorded results and focus the recommendations. Cards show captured page
counts and retain partial/failed status. Opening these records runs no crawl or
model request. **AI answer research** is separate saved history; its empty state
does not mean that website findings are absent.

Orrery runs at https://orrery.walterhudson462.workers.dev in Walter's account
(`8d72c542df9a473124b81ca5cb2c1369`). This deployment hosts Orrery and its reports.
It does not migrate or publish the websites being scanned.

## Runtime and state

`cloudflare/worker.mjs` verifies the Cloudflare Access JWT and forwards requests
to one Durable Object and its Python container. The existing application,
scanner, recommendation engine and report renderer run in that container.
`cloudflare_server.py` adapts the local server without changing the local entry
point. `Dockerfile` runs as an unprivileged user and includes no database or keys.

Container disk is disposable. A SQLite backup lives in the private `orrery-state`
R2 bucket at `state/orrery.sqlite3`. Startup restores and validates that backup
before serving application traffic. Successful mutations wait for an R2
checkpoint before returning success. API reads also checkpoint current state,
and active jobs checkpoint at bounded 30-second intervals. Restore waits for any
prior checkpoint write and refuses recovery if durable state is unconfirmed.
Missing required state fails closed instead of silently creating a fresh account.
Checkpoint writes are serialized and spaced at least 1.1 seconds apart to respect
R2's limit for a single object key. Bursts can wait in that queue.

An unexpected restart can interrupt an active crawl or research job. Recovery
preserves captured evidence and marks interrupted work honestly; it does not
automatically repeat provider requests. Up to one checkpoint interval of
unacknowledged background progress may be lost in an abrupt runtime failure.

The current pilot uses one `lite` container, a 64 MiB SQLite snapshot ceiling,
a 64 KiB JSON request ceiling, five-minute idle shutdown and a 65-minute active
job housekeeping window. The native full crawl defaults remain 20,000 requests
and one hour. Reaching a limit is reported as incomplete coverage. The
`/api/ui-version` response comes from the edge so routine version checks do not
keep the Python container alive. There is no scheduled model research.
Cold recovery waits up to 90 seconds for health, with probes bounded to five
seconds and at most three fenced start attempts. Hosted worker clients allow
150 seconds per request to cover startup, restore and persistence; local clients
retain their 20-second timeout.

## Access and credentials

Cloudflare Access protects the app and report URLs. The operator policy allows
`walterhudson462@gmail.com` through the account's existing one-time-code identity
provider. Worker-side signature, issuer, audience and expiration checks remain
required even behind Access. Internal restore/checkpoint endpoints are blocked
at the public edge. Native Host, Origin and CSRF checks remain enabled.

`ORRERY_CLOUD_TOKEN` is a Cloudflare Worker secret used only for internal runtime
operations and authenticated administrative restart. Provider keys are never
included in SQLite or R2 backups. Keys entered in the UI remain process-local
and must be reconnected after a cold start. Website scanning and deterministic
recommendations require no model key. A model key being absent does not turn a
saved crawl into live answer-engine evidence.

To enable the hosted read-only **Accounts & vault control plane** integration
with `accounts-pod`, configure `ORRERY_ACCOUNTS_POD_URL` (HTTPS),
`ORRERY_ACCOUNTS_POD_TOKEN` (scoped read-only Worker secret, never exposed to
browsers), and optional `ORRERY_ACCOUNTS_TENANT_ID` (defaults to `orrery`) on
the Worker; `cloudflare/controller.mjs` forwards only these allowlisted keys
into the container environment.

Hosted posting workers must explicitly pass `--allow-hosted` to
`scripts/orrery_worker.py` and receive `ORRERY_ACCESS_CLIENT_ID` and
`ORRERY_ACCESS_CLIENT_SECRET` through their secret manager. The client restricts
credentials to the exact HTTPS origin, refuses redirects, and retains local-only
behavior by default. No external posting worker was activated by this deployment.

## Deploy

For interface-only changes, use the Worker/R2 publisher after pinning `UI_VERSION`:

```sh
bin/aw run orrery -- python3 scripts/deploy_cloudflare_ui.py --cf-cli /Users/admin/orca/workspaces/agent-workspace/operator-live/bin/cf --dry-run
bin/aw run orrery -- python3 scripts/deploy_cloudflare_ui.py --cf-cli /Users/admin/orca/workspaces/agent-workspace/operator-live/bin/cf
```

It stages the four public files under the private `ui/<version>/` R2 prefix,
then atomically activates a Worker version with that prefix. Access verification
precedes asset lookup. Native API/report requests retain the existing container
route, and bootstrap reports the delivered interface version. Missing interface
objects fail closed; no database object is served as an asset.

The UI publisher omits container provisioning and preserves the existing
`containers: [{"class_name":"OrreryContainer"}]` Worker upload metadata through
Wrangler's metadata pass-through. This is compatible with the installed 4.77
CLI but is an experimental Wrangler field; revalidate it on a CLI upgrade.
It cannot initialize a new container deployment. A completed upload must still
pass hosted API and report checks. The October 19 interface release passed
these checks with the original container image and all sixteen scans retained.

Full runtime or container-image changes still use the normal deployment below.

Use the canonical operator root and Walter's brokered credentials:

```sh
eval "$(bin/cf-load walter --print)"
bin/aw run orrery -- /Users/admin/orca/workspaces/agent-workspace/operator-live/bin/cf wrangler deploy --config cloudflare/wrangler.jsonc --dry-run
bin/aw run orrery -- /Users/admin/orca/workspaces/agent-workspace/operator-live/bin/cf wrangler deploy --config cloudflare/wrangler.jsonc
```

Provision Access and the private bucket before exposing an initialized runtime.
Install the internal token using Wrangler secret storage, never a tracked file.
The configured Access audience must match the app for this exact hostname.
Preview URLs are disabled. Do not switch accounts, clear required state, or copy
a development database over the live R2 object during a routine redeploy.
Worker upload success does not prove that all Durable Object instances already
run the new code. Wait for hosted acceptance readbacks before declaring a change
live; this account exhibited deferred code propagation during deployment.
For a quiescent deployment, current Wrangler supports
`--durable-objects-code-update-mode immediate`. The installed 4.77 CLI lacks that
flag; this release used the official deployment API to promote the uploaded
version at 100% with `code_update_strategy: {"mode":"immediate"}`. This changes
the code activation strategy without changing the container image or capacity.

The initial migration used SQLite's backup API: six projects, eleven missions,
fourteen site scans, eight growth cycles and two worker briefs. BirthVerse's
438-page saved crawl retains the native analysis and readable HTML export.
The cloud instance also has a BirthVerse project created for restart verification.
The subsequent native cloud crawl (`scan_f31f424d7d464f4c`) completed all 438
discovered pages in 620.7 seconds with zero fetch failures and three native review
proposals. The earlier imported scan remains available independently.

## Verification evidence

Runtime evidence is outside the repository under the operator artifact root:
`evidence/2026-10/orrery/cloudflare-hosting-2026-10-18/`. It includes the full Python
test log, hosted API readbacks, restart verification, readable BirthVerse report,
and isolated real-browser desktop/mobile checks. Deployment credentials, Access
tokens and raw request headers must not be included in that evidence packet.

Run the runtime, transport and client tests with:

```sh
python3 -W error::ResourceWarning -m unittest discover -s tests
node --test tests/test_cloudflare_controller.mjs
node tests/test_scan_ui.mjs
node tests/test_dashboard_ui.mjs
```

The hosted acceptance flow is: anonymous request reaches Access; authenticated
bootstrap advertises Cloudflare hosting; the saved report returns all 438 pages
and three native proposals; an acknowledged project write and old history
survive an authenticated container restart; the browser can load and refresh the
saved scan and open its readable report without horizontal overflow.

The final live cold-restart acceptance passed: bootstrap returned 200 after
33.081 seconds in a fresh runtime, all seven projects remained, and both the
imported scan and the new 438-page cloud scan reloaded successfully. The original
SQLite rows were also independently read back from R2 with no missing or changed
records. Desktop/mobile browser acceptance and the fresh report check passed
without console, page or server errors. The local server and local Docker test
container were stopped during the cloud acceptance checks.

Validation: 343 Python tests passed; the hosted client changes passed a focused
18-test rerun; 32 controller tests and 47 interface checks passed. The temporary
deployment Access service token and its test policy are removed after acceptance;
the Walter operator login remains the entry point.

The Authority SEO Pod uses its existing bearer on `POST /api/audit` through the Orrery service binding. Configure `ORRERY_AUDIT_TOKEN_SHA256` as the lowercase hexadecimal SHA-256 digest of that bearer, with whitespace trimmed before hashing. Rotate the digest when the pod credential rotates.
