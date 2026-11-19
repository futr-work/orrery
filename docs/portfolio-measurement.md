# Portfolio measurement

Open **Portfolio metrics** in Orrery. The weekly table aligns complete Monday–Sunday periods from Search Console. Each property’s scope and method appear beside its result. Use the detail filters to inspect a page, a search query, or a buyer question. Expand history to see the denominator and open the source receipt. The latest available week can lag the calendar. A missing date prevents that week from being scored.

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

The original bytes and normalized observations share one SQLite transaction. Re-importing the same file is safe. The evidence digest identifies a downloadable original. Source ZIPs can include private search queries; use the intended Orrery instance and its existing access controls. A local import populates only that database.

## Interpret coverage

A zero denominator has no rate. A test click, an indexing request, a published page or a completed crawl cannot establish organic traffic or conversions. Use the measurement API for dated URL Inspection observations and verified signup-click numerators and denominators. Keep signup intent distinct from a completed signup. New domains appear when a real project or a validated receipt introduces them.

To reconcile the declared portfolio, run `scripts/import_portfolio_coverage.py` with the Authority Network's current `PORTFOLIO.md` and the target local `--data-dir`. This includes literal hostnames labeled business-product or owned authority plus existing real Orrery projects and measured domains. Ambiguous grouped labels are reported for resolution. Membership is a coverage obligation, not proof of a live website or measured performance.
