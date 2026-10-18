# Evidence gaps

Open **Improve pages → Evidence gaps** to organize external evidence for one
buyer criterion. This is a local, manual workflow that requires no model key.
Orrery does not discover publishers, contact them or publish articles from this
section.

## Use it

1. Choose the brand and add a buyer criterion. Use a real owned target URL and a
   buyer question. State the claim you want to evaluate, including relevant
   product, region, dates or other qualifications.
2. Choose the evidence format: capability demonstration, customer case study,
   comparison, award record or research. Publisher-fit guidance is a heuristic
   about the type of outlet and material needed; it does not invent a publisher
   or establish that a placement is available.
3. Save with no sources to record a gap, or add up to ten source URLs and exact
   passages. Label the relationship and whether the passage reportedly supports,
   contradicts or leaves the claim unknown. Optional publisher/origin groups help
   identify common ownership or syndication. Dates are supplied by the operator.
4. Use **Prepare evidence brief** to open the existing worker handoff with the
   frozen criterion, source passages, relationship labels, suggested publisher
   type, proof requirements and acceptance criteria. It also uses the existing
   measurement journal. It does not create an approved fact or publish anything.
5. Edit a gap when the evidence changes. The new version can prepare a new brief;
   older briefs remain reproducible and become stale if their frozen gap changed.

## Reading the table

The table links buyer criterion, brand claim, recorded evidence, source
relationship and next action. Missing evidence remains visible. Claimed support
is operator-reported, and semantic adequacy stays unverified until reviewed in the
normal worker process. An external URL is not, by itself, independent editorial
validation or an observed answer-engine citation.

Relationship labels are owned, controlled, customer/partner, sponsored,
independent editorial and unknown. Unknown is the default. A customer-authored or
paid article must retain that relationship even if it lives on another domain.
The product groups identical passages, shared publisher hosts and declared
publisher/origin groups transitively, so copied material is not presented as
multiple confirmations. Group counts describe declared sources, not a validated
trust score or proof that an engine will cite the brand.

Current statuses are no sources, contradictory evidence recorded, independent
evidence still needed, and evidence recorded. These describe the submitted
records; even evidence recorded does not establish the truth of the claim or its
adequacy for the buyer's question.

## API

The existing loopback host/origin and `X-CSRF-Token` protections apply.

- GET `/api/projects/:project_id/workers/evidence-gaps` returns the project-scoped
  records and limits without mutations.
- POST to the same route creates or updates a gap. Fields: `target_url`,
  `buyer_intent`, `criterion`, `claim`, optional `qualification`, `evidence_type`,
  and `sources`. Use `request_id` for bounded idempotent retries (the most recent 20 receipts per gap). For an edit,
  include `id` and current `expected_version`; each changed mutation needs its own
  request ID.
- POST `/api/projects/:project_id/workers/evidence-gaps/:gap_id/brief` with the
  current `expected_version` prepares the existing worker brief. Repeating it for
  the same gap version reuses the same brief and journal. A changed version cannot
  silently use an older expected version.

Evidence types: `case_study`, `capability`, `comparison`, `award`, `research`.
A source contains `source_url`, `supporting_quote`, `relationship`, `stance`, and
optional `publisher_group`, `origin_group`, `date`. Relationship values are
`owned`, `controlled`, `customer_partner`, `sponsored`, `independent_editorial`,
`unknown`; stance values are `support`, `contradict`, `unknown`. Sources are not
fetched by this API. Do not send credentials or private URLs. An engine-citation
flag cannot be supplied as a substitute for an actual answer observation.

The prepared brief's `evidence_request` freezes the gap; `external_evidence`
contains usable reference IDs and explicitly reported provenance. Existing draft,
preview, operator adequacy, publication readback and measurement controls remain
in force. A missing scan or analytics baseline remains missing rather than being
fabricated from this evidence table.

## Verification

`python3 -m unittest tests.test_evidence_gaps tests.test_evidence_gap_api -v`
checks grouping, input guards, revision ownership, read-only retrieval and frozen
handoff behavior. `node tests/e2e_evidence_gaps.mjs` exercises the real interface
with an isolated temporary database. Source URLs and quotes used in the tests are
fixtures; no external publisher, model or customer publication is involved.

Final October 18 verification: **295 Python tests**, **43 client checks**, and
**55 browser scenarios across 12 suites** pass. Browser evidence covers 1280px,
390px and 320px, including visible mobile brief actions, brand isolation, saved
revisions, unchanged full ISO source timestamps and inert source text. An existing
dashboard assertion was corrected to distinguish raw findings from separately
returned recommendations; it now checks the actual recommended action.

Logs, screenshots and the final manifest are under
`/Users/admin/Library/Application Support/agent-workspace/evidence/2026-10/orrery/evidence-gaps-2026-10-18`.
The local app was started at `http://127.0.0.1:8787/` with the original pilot
database after an integrity-checked SQLite backup. Existing record counts remain
6 projects, 13 scans, 11 missions, 8 growth cycles and 2 briefs. No sample evidence
gaps were inserted into the pilot database. The feature requires no AI key;
actual external publisher discovery, contact and publication remain outside this
manual MVP.
