"""Prepare local Google Search Console performance exports for Orrery.

Use the English Pages.csv and optionally Queries.csv for the same property,
28 days and filters. Previous files must cover the immediately preceding 28
days with identical settings. Google does not include this context in these
tables, so verify the dates before importing. Exported rows may be incomplete.
Review query text for sensitive information before importing or sharing.

python3 scripts/prepare_search.py Pages.csv --site Northwind --through 2026-12-23 \
    --previous-pages prior/Pages.csv --queries Queries.csv \
    --previous-queries prior/Queries.csv > search.json
"""
import argparse
import csv
from datetime import date
import json
import math
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit


def count(text):
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", text.strip()):
        raise ValueError("invalid count")
    return int(text.replace(",", ""))


def page_key(url):
    parsed = urlsplit(url)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username is not None or parsed.port is not None
            or not re.fullmatch(r"[a-z0-9.-]+", parsed.hostname)
            or any(c.isspace() for c in url)):
        raise ValueError("expected a public page URL")
    if parsed.query or parsed.fragment:
        return None
    return parsed.scheme, parsed.hostname, parsed.path or "/"


def read_rows(path, dimension):
    if path is None:
        return {}
    rows = {}
    skipped = 0
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        if reader.fieldnames != [dimension, "Clicks", "Impressions", "CTR", "Position"]:
            raise ValueError(f"Expected English {dimension} export with Clicks, Impressions, CTR, Position")
        for row in reader:
            try:
                if None in row or None in row.values() or not row[dimension].strip():
                    raise ValueError("missing or extra field")
                key = page_key(row[dimension]) if dimension == "Top pages" else row[dimension].strip()
                if key is None:
                    skipped += 1
                    continue
                if key in rows:
                    raise ValueError("duplicate row")
                clicks, impressions = count(row["Clicks"]), count(row["Impressions"])
                position = float(row["Position"])
                if not (clicks <= impressions < 2**53 and impressions > 0 and
                        math.isfinite(position) and 1 <= position <= 1000000):
                    raise ValueError("invalid metrics")
            except ValueError:
                raise ValueError(f"Invalid or duplicate {dimension} row at line {reader.line_num}") from None
            # CTR is recomputed from counts. Google's displayed percentages are rounded.
            rows[key] = {"clicks": clicks, "impressions": impressions, "position": position}
    if skipped:
        print(f"Excluded {skipped} URLs with query strings or fragments from {path}", file=sys.stderr)
    return rows


def prepare(pages, site, through, previous_pages=None, queries=None, previous_queries=None):
    if not site.strip() or date.fromisoformat(through).isoformat() != through:
        raise ValueError("Supply a site label and inclusive YYYY-MM-DD end date")
    if previous_queries and not queries:
        raise ValueError("--previous-queries requires --queries")
    current = read_rows(pages, "Top pages")
    if not current:
        raise ValueError("No usable pages in current export")
    previous = read_rows(previous_pages, "Top pages")
    page_rows = []
    seen = set()
    for key, metrics in current.items():
        _, domain, path = key
        if (domain, path) in seen:
            raise ValueError("Duplicate domain and path across protocols. Resolve these rows before import.")
        seen.add((domain, path))
        page_rows.append({"domain": domain, "path": path, **metrics, "previous": previous.get(key)})

    prior_queries = read_rows(previous_queries, "Top queries")
    keywords = [
        {"query": query, **metrics, "previous": prior_queries.get(query, {}).get("position"),
         "volume": None, "market": "All", "device": "All", "competitors": {}}
        for query, metrics in read_rows(queries, "Top queries").items()
    ]
    return {"site": site.strip(), "searchConsole": {"through": through, "pages": page_rows},
            "keywords": keywords}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("pages", type=Path)
    parser.add_argument("--site", required=True)
    parser.add_argument("--through", required=True)
    parser.add_argument("--previous-pages", type=Path)
    parser.add_argument("--queries", type=Path)
    parser.add_argument("--previous-queries", type=Path)
    try:
        print(json.dumps(prepare(**vars(parser.parse_args())), ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
