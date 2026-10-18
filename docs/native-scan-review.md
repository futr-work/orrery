# Native saved-crawl review

Orrery now analyzes saved crawl evidence directly in its recommendation path.
It does not need a separate SEO skill, external analyst report or model call.
Opening a saved scan or choosing **Refresh analysis** runs these checks again
without changing the captured records or starting another crawl.

The visible **What Orrery checked** section separates captured metadata,
HTML navigation and passage review from areas that have not run. In-app JSON,
Markdown and **Readable report** exports use the same native analysis/version.

## Current checks

- Captured navigation: report disconnected page groups, including groups whose
  members link to each other. These are not mislabeled zero-inlink orphans.
  Complete link capture is required. Incomplete or malformed inputs remain
  unknown. Query routes stay distinct; a wrong canonical cannot merge unrelated
  pages and hide a navigation gap.
- Repeated supporting copy: identify large path families with recurring main
  paragraphs. This is a review proposal, not whole-page duplicate detection or a
  word-count penalty. Unique quotations and the page's actual reader task still
  matter.
- Numerical precision claims: quote explicit accuracy/tolerance promises when
  the capture shows no external source links. This does not prove a claim false;
  add or verify a traceable validation method and its limitations.

Analysis emits at most 20 native proposals with explicit truncation metadata.
Navigation counts include the full captured graph; suggested placement searches
are bounded. Existing recommendation display remains capped and prioritizes
review actions. No automatic semantic truth or contradiction verdict is made.

## BirthVerse replay

The existing 438-page saved crawl produces these native proposals:

1. Twelve Chinese Zodiac guide pages are disconnected from the crawl start in
   the captured HTML graph; 426/438 pages are reachable.
2. Two supporting paragraphs recur across all 366 daily birthday pages. Review
   template usefulness while preserving each unique verse; do not add filler.
3. The birth-chart calculator promises accuracy within 1-2 arc-minutes, while
   the stored source-link capture records zero external links. Review linked
   substantiation; no calculation-accuracy failure has been established.

Google indexing, actual answer-engine visibility, browser calculator correctness
and contextual semantic contradiction checks remain explicitly untested.

## Validation

The full Python suite passed 326 tests with ResourceWarning elevated. Forty-seven
client checks and 37 real-browser scenarios across six native/relevant suites
passed. Tests verify read-only analysis, same-version JSON/Markdown/HTML reports,
source escaping, restrictive report CSP, partial-crawl uncertainty and layouts at
1280/390/320px. All browser checks used isolated fixture databases and no external
provider calls.
