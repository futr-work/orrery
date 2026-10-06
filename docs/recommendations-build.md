# Guided recommendations and live setup

The user asked why Live was disabled and rejected the bracketed, human-authored
buyer-question template. Current server capabilities confirm no OpenAI key is
configured. Fix the setup explanation and make recommendations the default path.

## Contract

`GET /api/projects/:id/recommendations` is read-only and calls no model/crawler.
It uses the newest saved scan for the project's normalized domain, never another
brand's scan. It returns:

```
{
  project_id, domain, status: "ready" | "scan_needed" | "no_evidence",
  source_scan_id, source_scan_at, evidence_mode: "public-html",
  investigations: [{ id, question, title, reason, target_url, topic_basis,
                      evidence: [{page_id, url, field, observed}] }],
  actions: [{ id, title, reason, proposed_action, verification_plan,
              affected_urls, evidence, suggested_titles? }]
}
```

Recommendations are suggested tests/fixes grounded in captured page observations,
not measured engine visibility or guaranteed impact. Prioritize distinct captured
H1/title topics and clear comparison/buyer intent; URL-derived topics are explicit
inferences. Exclude navigation/legal/privacy/support routes and duplicated generic
homepage titles. Do not use business-type canned personas for real websites.
Do not invent prices, features, competitors, rankings or traffic potential.

New scan buyer questions should use the same meaningful topic extraction. Existing
scan records remain historical; the new endpoint recomputes current suggestions
from their saved evidence without mutating them.

## User flow

AI answers shows a recommended next investigation for the selected brand, with a
real ready-to-run question, reason and source page. More tests and scan-based fixes
are compact disclosures. The first recommendation pre-fills an empty/generated
question. Preserve manual edits, and discard stale responses after brand changes.
The custom question remains editable; generic bracket templates are removed for
real brands. Explicit fictional examples keep their labeled demo path.

Missing-key setup appears beside Live with a working Connect OpenAI action. It
opens the existing local key dialog. Key presence is not authentication proof.
Neither loading recommendations nor selecting one launches a model request.
Real suggestions must not silently switch into a fictional demo. Users explicitly
connect/select Live and launch research; recommendations remain useful without it.

## Verification

Test domain isolation, inference labeling, meaningful topic selection, provenance,
no fabricated claims, no brackets, manual-edit preservation, race handling,
read-only recommendation loading and missing-key/live setup interaction. Browser
E2E uses a real server/store with saved fixture evidence and no paid API calls.
Verify recommendations against the actual saved 40-page QuoteOtter crawl as well.
Keep the existing lightweight design, dependencies, data and API safety controls.

## Implemented verification

The actual local server reports `openai_configured=false` and `live_available=false`.
No credentials were retrieved or supplied. The nearby setup button opens/cancels
the local dialog, while recommendation reads remain independent of model access.

The saved QuoteOtter crawl yields seven concrete investigations, including moving
estimate comparisons, home-insurance comparisons, plumbing repair comparisons and
reading an auto-insurance declarations page. It also yields two deduplicated fixes:
verify server-delivered H1 headings and make duplicate raw titles specific. Source
URLs/fields and rendered-heading uncertainty are preserved; info-only canonical
observations are not disguised as fixes, and HTTP error pages do not seed queries.

Verification: 111 Python tests, 41 client checks, six recommendation browser journeys,
five existing dashboard journeys and four full-crawl journeys passed. The browser
suite uses a real server/store with explicitly seeded evidence. A placeholder key
tests option enablement only in the isolated fixture; it is not authentication
proof and no live model calls run. Native real-site inspection confirmed prefilled
questions, source links and the inline dialog. Mobile390px overflow is zero.

Changed surfaces: recommendations.py; sitescan.py buyer-question wrapper;
orrery.py read-only API/store lookup/capability reason; dashboard HTML/JS/CSS;
recommendation unit/API/browser fixtures and existing client/neutral-question tests.
No new dependencies, publication, external tickets or recurring work were added.
