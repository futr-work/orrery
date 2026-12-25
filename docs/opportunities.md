# Search and conversion opportunities

Start Orrery locally and select **Opportunities**. The initial report is fictional.
Use **Sample JSON** for the input shape and **Import JSON** for a single site or
a consistently scoped portfolio. Imports replace the current dataset. Decisions
live in the tab. Export approved work before leaving. No schedules, account
access, model downloads, tracking installation or publishing are included.

## Search data

Use matching 28-day English Search Console exports. Verify the property, dates,
filters and device scope yourself. The CSV files omit that context. Run in the
Orrery root with local paths outside the repository.

```sh
python3 scripts/prepare_search.py /data/Pages.csv --site example.org --through 2026-12-23 \
  --queries /data/Queries.csv --previous-pages /data/prior/Pages.csv \
  --previous-queries /data/prior/Queries.csv > /data/search.json
```

The page and query datasets are separate. Truncated exports do not establish
property totals. Do not add search volume, competitors or page mappings unless
you have matching evidence. Search Console positions are averages. Compare only
equivalent observations. Use 0 for a verified outside-range keyword and omit
missing competitor observations. Positive movement means the position improved.
Gaps require an observed rival in the top ten and the site outside it.
Backlinks are supplied observations with new, active or lost status. Use clean
public URLs and remove sensitive anchors, paths and queries before import.

The missed-click estimate uses an illustrative CTR curve unless the import
supplies searchConsole.ctrCurve as fractional CTR by rank starting at 1.
Review the current page before editing metadata. Approval enables a JSON brief.
Fill in a target keyword to also download a Futr.Work optimize_metadata request.
The request checks the proposed text. Review the destination before use.
The follow-up date defaults to 28 days from drafting. Adjust to the release date
plus 28 days and import comparable evidence after the observation period.

**Export SEO evidence** saves an orrery.seo.v1 report covering all imported SEO
rows, including queries and links, regardless of display filters. It omits
session data. Keep exports private. This is a portable report, with no verified
Shipyard or Shipbroker execution contract.

## Conversions

Use the input example in scripts/prepare_journeys.py to group events for each
consented, complete visit before conversion. Pass an ordered stages array such
as ["landing","article","cta","call"] for a call funnel. Define the last event
as a verified call if measuring connected calls. A click alone cannot prove it.

```sh
python3 scripts/prepare_journeys.py /data/events.json /data/journeys.json --site example.org
```

Playbacks show sanitized event timelines. Missing interactions can distort
friction counts. Three rapid same-target clicks, an observed 1.5-second wait
without response, or a back action within ten seconds of entry are signals for
review. Groups can overlap. Suggestions use rules and optional on-device AI
when a browser model is already available. AI sees aggregate counts only.
Validate proposed changes with comparable cohorts and a guardrail metric.

## Optional catalog

A products array enables Assortment. Each row requires brand, model, sku and
a boolean stocked flag. Supply market weights in markets and monthly search
volumes keyed by market in each row's search object. Other fields are price,
cost, impressions, reviews, bestseller, lineFit, priceFit and engravable.
The score caps search at 1,000 weighted searches, impressions at 10,000,
reviews at 100 and gross margin at 50%. These are uncalibrated defaults.
Missing evidence earns zero points. Variants use peak demand per market and
the lowest known margin when all missing variants have cost evidence.
