"""Adapt domain-checked source files to immutable portfolio observations."""
import csv
from datetime import date, timedelta
import hashlib
import io
import json
from pathlib import Path
import tempfile
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile
from scripts.governor_measurements import governor_rows

def host_matches(url, domain):
    host = urlsplit(url).hostname or ""
    return host == domain or host.endswith("." + domain)


def csv_rows(archive, name):
    entry = archive.getinfo(name)
    if entry.file_size > 16_000_000:
        raise ValueError(f"{name} exceeds 16 MB")
    return list(csv.DictReader(io.StringIO(archive.read(entry).decode("utf-8-sig"))))


def gsc_rows(path, domain, prop):
    with ZipFile(path) as archive:
        chart = csv_rows(archive, "Chart.csv")
        pages = csv_rows(archive, "Pages.csv")
        filters = csv_rows(archive, "Filters.csv")
        queries = csv_rows(archive, "Queries.csv")
    if not prop or not pages or not chart:
        raise ValueError("The GSC property, page evidence, and daily chart are required")
    if prop != "sc-domain:" + domain and not (prop.startswith("https://") and host_matches(prop, domain)):
        raise ValueError("GSC property must belong to the specified domain")
    for row in pages:
        url = row["Top pages"]
        if not host_matches(url, domain) or (prop.startswith("https://") and not url.startswith(prop)):
            raise ValueError("Export pages do not match the declared GSC property")
    settings = sorted((r["Filter"], r["Value"]) for r in filters if r["Filter"] != "Date")
    if not any(k == "Search type" for k, _ in settings):
        raise ValueError("Missing GSC search type")
    method = "GSC Chart.csv | " + prop + " | " + ", ".join(f"{k}={v}" for k, v in settings)
    daily = {}
    for row in chart:
        day = date.fromisoformat(row["Date"])
        if day in daily:
            raise ValueError("Duplicate daily chart row")
        clicks, impressions = (int(row[k].replace(",", "")) for k in ("Clicks", "Impressions"))
        position = float(row["Position"].replace(",", "")) if impressions else 0.0
        if not 0 <= clicks <= impressions or not 0 <= position < float("inf"):
            raise ValueError("Invalid Search Console chart values")
        daily[day] = clicks, impressions, position * impressions

    def period(start, end, cadence):
        values = [daily[start + timedelta(days=n)] for n in range((end-start).days+1)]
        clicks, impressions, weighted_position = map(sum, zip(*values))
        for metric, num, den in [("gsc_clicks", clicks, None), ("gsc_impressions", impressions, None),
                                 ("gsc_ctr", clicks, impressions), ("gsc_position", weighted_position, impressions)]:
            yield dict(metric=metric, numerator=num, denominator=den, start_date=str(start),
                       end_date=str(end), scope="Property", method=method+" | "+cadence)
    for day in sorted(daily):
        yield from period(day, day, "daily")
        if day.weekday() == 0 and all(day + timedelta(days=n) in daily for n in range(7)):
            yield from period(day, day+timedelta(days=6), "Mon-Sun")

    for label, key, rows in (("Page", "Top pages", pages), ("Query", "Top queries", queries)):
        for row in rows:
            clicks = int(row["Clicks"].replace(",", ""))
            impressions = int(row["Impressions"].replace(",", ""))
            position = float(row["Position"].replace(",", "")) if impressions else 0.0
            for metric, num, den in (("gsc_clicks", clicks, None), ("gsc_impressions", impressions, None),
                                     ("gsc_ctr", clicks, impressions), ("gsc_position", position * impressions, impressions)):
                yield dict(metric=metric, numerator=num, denominator=den, start_date=str(min(daily)),
                           end_date=str(max(daily)), scope=f"{label}: {row[key]}", method=method+" | export rows")



def _parse_import_receipt(body, kind, domain, property_id=None, brand=None):
    if not isinstance(body, bytes) or not 0 < len(body) <= 16_000_000:
        raise ValueError("Receipt must contain at most 16 MB")
    if not isinstance(domain, str) or not domain.strip():
        raise ValueError("Specify the source domain")
    domain = domain.strip().lower()
    digest = hashlib.sha256(body).hexdigest()
    if kind not in ("gsc", "governor", "governor-legacy"):
        raise ValueError("Unsupported receipt format")
    if kind != "gsc" and (not isinstance(brand, str) or not brand.strip()):
        raise ValueError("Specify the brand used for answer scoring")
    try:
        if kind == "gsc":
            records = list(gsc_rows(io.BytesIO(body), domain, property_id))
        else:
            with tempfile.NamedTemporaryFile() as tmp:
                tmp.write(body)
                tmp.flush()
                records = list(governor_rows(Path(tmp.name), domain, brand, kind == "governor-legacy"))
    except (BadZipFile, KeyError, TypeError, csv.Error, UnicodeError, RuntimeError) as exc:
        raise ValueError("Invalid or incomplete measurement receipt") from exc
    if not records:
        raise ValueError("No measured observations found in this receipt")
    for row in records:
        row.update(domain=domain, run_id=kind+"-"+digest, evidence="sha256:"+digest)
    return records, (digest, body, "zip" if kind == "gsc" else "json")


def stage_import_receipt(service, body, kind, domain, property_id=None, brand=None):
    records, source = _parse_import_receipt(body, kind, domain, property_id, brand)
    return service.stage_import_source(records, max_rows=20_000, source=source)


def import_receipt(service, body, kind, domain, property_id=None, brand=None, *, pre_staged_token=None):
    records, source = _parse_import_receipt(body, kind, domain, property_id, brand)
    return service.record_many(records, max_rows=20_000, source=source, pre_staged_token=pre_staged_token)
