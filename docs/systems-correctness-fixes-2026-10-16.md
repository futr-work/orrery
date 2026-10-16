# Systems correctness implementation — October 16, 2026

This implements ST-01 through ST-06 from the original systems review. It uses the
existing brief, growth cycle and SQLite records; no new orchestrator, dependency,
publishing permission, model account or recurring job was added.

| Review finding | Implemented behavior | Main verification |
| --- | --- | --- |
| ST-01: wrong target or unsupported positive result | Forge binds the exact affected target and finding question. Original/follow-up observations remain distinct. Mention delta is separate; unknown semantic support is inconclusive. Deterministic negative controls use no extra model calls. | Forge, provider, swarm and mission invariant tests |
| ST-02: retries restart or strand a job | Identical draft/review retries preserve version and downstream proof. Explicit reconciliation uses durable receipts and the same frozen cycle. Empty manual placeholders recover without models. Divergent approved text is a conflict, never inherited publication. | Worker invariants and seven reconciliation API cases |
| ST-03: old evidence silently treated as current | Current applicability derives from project, target page and required/cited fact dependencies. GET remains read-only. Unrelated changes do not invalidate work. Legacy evidence stays historical and offers recapture. | Freshness, dependency and read-only assertions |
| ST-04: component presence confused with usefulness | Actual source/CTA destinations checked separately from operator adequacy. Public HTML delivery and worker-reported functional capture have separate states. Calculators have an achievable combined evidence path. | Worker fixtures, capture interactions, delivery and calculator E2E |
| ST-05: operator must infer the next step | Active improvement shows target, next action, owner, blocker, evidence age and linked measurement. Conflicts, recapture and explicit delivery review have direct actions. | Systems E2E and desktop/mobile captures |
| ST-06: unrelated metrics imply success | Comparable target-page exposure is required in both windows. No exposure/unchanged results cannot become Keep. Outcomes and existing active work influence bounded prioritization. | Growth measurement/learning and browser journeys |

## Deployment and concurrency

A relevant source change blocks drafting, preview approval and ordinary delivery.
An expected deployment changes the target page by design. A page-only change can
be acknowledged explicitly for delivery checks after approval; project or fact
changes cannot. Independent public readback still must match the approved draft
and required structure. Verified evidence binds to the new page fingerprint,
while the original frozen baseline stays intact. A subsequent page change
invalidates that delivery proof.

Public network readback runs outside the store lock. A concurrent new revision
can save, and the old readback cannot approve or verify the replacement draft.
Projection happens from the latest durable worker state. GET does not repair
records or create cycles. Reconciliation is an explicit mutation.

## Verification and practical limits

Final frozen-code verification passed **275 Python tests** with ResourceWarning
elevated, **43 client checks**, and **49 browser journeys across 11 suites**.
Python compilation, JavaScript syntax and diff whitespace checks passed. Browser
results include desktop, 390px and 320px views; the fixture captures report no
horizontal overflow. Independent final source review found no remaining blockers
in the interruption, conflict and deployment transitions. Tests use temporary databases, offline provider/publication
transports and isolated browser servers. They do not publish a customer page,
connect the hosted Grok bot, measure consumer answer-engine visibility or prove
SEO gains. Imported DOM and human adequacy reviews are explicitly attributed;
there is no calibrated automatic semantic judge.

The existing pilot database is preserved. Older briefs without dependency
bindings remain legacy; the user can recapture rather than silently rewrite
history. Native remote worker connection and publisher credentials remain with
the existing deployment environment.

## Evidence and running pilot

Evidence directory:
`/Users/admin/Library/Application Support/agent-workspace/evidence/2026-10/orrery/systems-correctness-fixes`

- `python-tests-final.log`: complete 275-test result.
- `browser-final/suite-results.json`: all 11 suites, counts, timings and 24 screenshots.
- `browser-final/systems_updates/`: active improvement, desktop/mobile and functional capture evidence.
- `runtime-verification.json`: restarted local app health, served lifecycle UI and unchanged record counts.
- `pre-restart.sqlite3`: consistent SQLite backup, integrity checked; local private evidence, not committed.

The app was restarted at `http://127.0.0.1:8787/` using the original pilot data
directory. Read-only verification preserved 6 projects, 12 scans, 11 missions,
7 growth cycles and 1 brief; SQLite integrity returned `ok`. The old brief is
explicitly legacy and needs recapture before advancing. Both model providers are
currently unconfigured in this process. Website checks, local recommendations
and manual worker review do not require a model key.

Changes are on `codex/systems-correctness-fixes`; they were not merged or pushed.
Operator closeout was attempted but requires a linked Linear objective. No new
issue, schedule or competing continuity record was created to bypass that gap.
