# External growth discovery

Orrery's **Improve pages > Discover growth opportunities** adds a project-scoped
prospecting and evidence journal. It complements the existing site scans,
reviewed brand facts, revision cycles and posting-worker briefs. No recurring
collection, directory submission, account creation or external publication is
activated by this feature.

## English reading brief

The following is an English translation of the ideas and operating constraints,
with the promotional material and already-English agent prompt omitted.

### Search operators for finding prospects

[Jinlv11's October 29 post](https://x.com/jinlv11/status/2115790132230111394)
suggests looking for relevant websites through Google searches:

- Blog discussions: `inurl:blog "leave a reply" "ai image generator"`.
- Resource lists: `"ai tools" inurl:resources`, or
  `"ai tools" inurl:links "submit"`.
- Guest contributions: `"ai" "write for us"`, or
  `"ai" "guest post guidelines"`.

Replace the example topic with your own subject. The author's claim that a
search match guarantees an available link is not verified. Orrery treats these
as discovery queries. A matching page does not prove acceptance, relevance,
editorial quality or search impact. Comment searches remain manual research.

### A directory workflow with evidence

[Ai_chuhai's October 30 post](https://x.com/ai_chuhai/status/2116013045080092686)
describes a quality-first directory workflow for a Grok bot: use verified product
facts; refresh the historical candidate list; review at most ten candidates per
batch; check audience relevance, discovery value, editorial governance, payment
conditions, network quality, automation rules and reciprocal-link requirements.
Obtain per-site approval and record each result. An uncertain submission must
not be repeated blindly. Track actual published URLs, anchor text, link
attributes, listing survival and referral outcomes rather than submission volume.

The post's 743-site liveness figures are historical author-reported measurements,
not current Orrery observations. Its bot/Vault/challenge instructions describe
that author's runtime; they do not authorize Orrery to accept terms, create
accounts, solve challenges, pay or submit forms.

### Columbus: a growth-intelligence reference

[Columbus](https://columbus.tools/) describes a database of growing AI-tool
websites with traffic trends, backlink sources, keywords, model releases and
social digests, plus MCP/API access. It describes monthly dataset refreshes and
manual checks against public sources and third-party estimates. Its payment
rankings use traffic heading toward payment providers: these are payment-intent
signals, not verified collected revenue.

For Orrery, the useful idea is dated, attributable snapshots and comparisons.
Import access does not authenticate Columbus, Similarweb, Ahrefs or another data
provider. No integration credentials or paid plan were provisioned.

## What is implemented

- Topic/market-specific search links for resource pages, guest contributions,
  directories and optional community research. Opening the feature does not
  execute searches or call a model.
- A bundled candidate inventory of 743 historical Flaq AI entries, pinned to
  commit `902b06d31d39dc2362de315b670bdc20e64b75f5`. Browse/filter at most ten
  results at once; choose a candidate before saving it. The MIT notice travels
  with the data. No historical quality, traffic or free-submission claim is
  imported as current fact.
- A durable prospect ledger, normalized URLs and duplicate prevention per
  project, account alias, platform and route. Quality reviews retain evidence
  links, notes, reviewer and version. Unknown checks cannot become passes.
- Explicit bounded read-only page checks. A reachable page is not a quality
  endorsement. Redirects, blocked/error responses and failures remain visible.
- At most ten version-bound manual handoffs per approval. Handoffs record intent
  for the exact saved project and review, and perform no external submission.
- Outcome records with receipt/evidence URLs. Published listings require a public
  URL and recorded link attributes; these are human-reported, not an independent
  live verification. Ambiguous outcomes block blind resubmission.
- Bounded CSV snapshot imports for estimated visits, keyword volume, referring
  domains and payment-intent visits. Missing or zero baselines do not produce
  invented growth percentages. Comparisons require compatible sources/metrics.
- JSON and Markdown exports preserve the saved evidence and estimate labels.

## Use

Choose the correct brand under **Improve pages**, expand **Discover growth
opportunities**, and start with a subject or the historical candidate catalog.
Save relevant prospects. Check pages only when requested, review the seven
criteria with evidence, and select eligible entries for a manual handoff.
After performing an authorized action outside Orrery, journal its actual result.

CSV snapshots use `domain,value` with optional `keyword`. Declare the source URL,
observation date and metric. Payment-intent visits are never rendered as revenue.
Keep geography/device/time-window settings consistent in the source exports;
compatible source labels alone cannot establish methodological comparability.

## Deliberately separate work

Live Columbus/MCP access, paid traffic/backlink providers, recurring monitoring,
automated directory forms and verified referral/revenue attribution require
separate adapters, credentials and validation. The new ledger does not claim
these capabilities. Existing GSC/PostHog imports remain the place for owned
page-performance measurements.

The design also follows Google's primary-source guidance on
[link spam](https://developers.google.com/search/docs/essentials/spam-policies#link-spam)
and [outbound-link qualification](https://developers.google.com/search/docs/crawling-indexing/qualify-outbound-links).
Directory prospecting is a discovery workflow, not a guarantee of links or rank.
