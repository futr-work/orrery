#!/usr/bin/env python3
"""Orrery recurring baseline, GSC weekly KPI scorecard & cadence tracker (SQLite-backed).

Stores Day-0 and weekly snapshots (GSC 7d vs prior-7d Found/Top-10/Top-20/Visits,
5-engine RAG citation probes, humanization scores, and RAG chunkability) inside
Orrery's data directory:
  ~/Library/Application Support/Orrery/cadence_baselines.sqlite
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import rag_citation_probes
import recommendations

DEFAULT_DB = Path.home() / "Library" / "Application Support" / "Orrery" / "cadence_baselines.sqlite"
DEFAULT_SA_CANDIDATES = [
    Path.home() / ".config" / "orrery" / "gsc-service-account.json",
    Path.home() / "Downloads" / "birthverse-seo-da4cc4481b13.json",
]

# Canonical active portfolio map: domain -> {cf_account, gsc_account, chrome_slot}
# Covers all 52 active/live sites across Walter CF, Netlify/External, and Huw CF.
# Excludes cold-email redirect aliases and lost/dropped domains.
PORTFOLIO_ACCOUNT_MAP: dict[str, dict[str, str]] = {
    # Walter Cloudflare + Netlify / External (GSC /u/2 - walterhudson462@gmail.com)
    "birthverse.com": {"cf_account": "netlify", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "5bestsupplements.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "aaa-credit.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "applyforsavings.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "astrologytraining.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "backflowfittings.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "blynkstyle.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "brazenkitchen.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "cannabiscreate.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "caryemergencytreeremoval.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "character-toys.co.uk": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "divisionathletics.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "eesa.app": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "elritoholdings.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "firehawkcoffee.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "flexformlabs.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "fractionpath.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "funnelventures.com": {"cf_account": "external", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "futr.work": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "golfinggurus.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "hayekgold.co": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "homesavingsdirect.com": {"cf_account": "external", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "lifeartwork.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "medsafewaste.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "nailfungusalert.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "olivebuildingltd.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "patriotwarrior.org": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "potlucktime.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "realestateinthesanjuans.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "redcloudventures.co": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "shredmotoco.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "solarpowersurvey.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "stock-market-lessons.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "supplementheadquarters.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "usefulspaces.net": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "werkplaces.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "whitechapel.world": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    "workbot.work": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
    # Huw Cloudflare (GSC /u/4 - huw@quoteotter.com)
    "assuredautoinsurance.com": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
    "assuredfinalexpense.com": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
    "callexchange.io": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
    "callfinix.com": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
    "healthcoveragepros.com": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
    "heritagefamilysolutions.com": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
    "insuranceratesfinder.com": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
    "mediwells.com": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
    "pearlfinancing.com": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
    "quoteotter.com": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
    "rxrev.com": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
    "totalbenefitsguide.com": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
    "westhavenpartners.co": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
    "yellowtack.com": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
}

CUSTOM_TARGETS: dict[str, list[tuple[str, str]]] = {
    "mediwells.com": [
        ("https://mediwells.com/resources/glp-1-eating-plan-what-to-eat/", "GLP-1 eating plan what to eat"),
        ("https://mediwells.com/resources/protein-and-muscle-preservation-on-glp-1/", "protein and muscle preservation on GLP-1"),
        ("https://mediwells.com/resources/strength-training-and-exercise-routine-on-glp-1/", "strength training exercise routine on GLP-1"),
        ("https://mediwells.com/resources/foods-to-limit-and-nausea-friendly-meals-on-glp-1/", "foods to limit nausea friendly meals on GLP-1"),
        ("https://mediwells.com/resources/oral-wegovy-vs-injectable-wegovy/", "oral Wegovy vs injectable Wegovy"),
        ("https://mediwells.com/resources/glp-1-cost-insurance-vs-cash-pay-breakdown/", "GLP-1 weight loss cost insurance vs cash pay"),
    ],
    "quoteotter.com": [("https://quoteotter.com/", "compare insurance quotes online")],
    "callexchange.io": [("https://callexchange.io/", "pay per call marketplace TCPA consent verification")],
    "pearlfinancing.com": [("https://pearlfinancing.com/", "small business and personal financing options")],
    "heritagefamilysolutions.com": [("https://heritagefamilysolutions.com/", "final expense and family life insurance options")],
    "assuredfinalexpense.com": [("https://assuredfinalexpense.com/", "final expense life insurance burial coverage quotes")],
    "healthcoveragepros.com": [("https://healthcoveragepros.com/", "under 65 affordable health insurance plans")],
    "rxrev.com": [("https://rxrev.com/", "telehealth prescription and pharmacy revenue platform")],
    "brazenkitchen.com": [
        ("https://brazenkitchen.com/vitamix-6300-review-is-the-vitamix-6300-good-youll-see/", "Vitamix 6300 review"),
        ("https://brazenkitchen.com/vitamix-5200-vs-vitamix-7500/", "Vitamix 5200 vs 7500"),
        ("https://brazenkitchen.com/8-easy-food-blender-tips/", "best blender setup tips"),
    ],
    "futr.work": [("https://futr.work/", "autonomous AI agent pods and workflows")],
    "5bestsupplements.com": [("https://5bestsupplements.com/", "best daily health supplements compared")],
    "golfinggurus.com": [("https://golfinggurus.com/", "golf clubs and gear buying guides")],
    "nailfungusalert.com": [("https://nailfungusalert.com/", "toenail fungus treatment options guide")],
    "backflowfittings.com": [("https://backflowfittings.com/", "backflow preventer testing and fittings guide")],
    "solarpowersurvey.com": [("https://solarpowersurvey.com/", "residential solar panel eligibility and savings survey")],
    "redcloudventures.co": [("https://redcloudventures.co/", "Red Cloud Ventures digital portfolio")],
    "birthverse.com": [("https://birthverse.com/", "life path and birth chart calculator")],
    "caryemergencytreeremoval.com": [("https://caryemergencytreeremoval.com/", "emergency tree removal Cary NC")],
    "medsafewaste.com": [("https://medsafewaste.com/", "medical waste disposal compliance quote")],
    "shredmotoco.com": [("https://shredmotoco.com/", "motocross riding gear reviews")],
    "aaa-credit.com": [("https://aaa-credit.com/", "credit repair and score rebuilding guide")],
    "applyforsavings.com": [("https://applyforsavings.com/", "best cash back apps and utility savings")],
    "fractionpath.com": [("https://fractionpath.com/", "FractionPath venture studio portfolio")],
    "yellowtack.com": [
        ("https://yellowtack.com/", "exclusive personal auto insurance leads for agencies"),
        ("https://yellowtack.com/guides/exclusive-vs-shared-auto-insurance-leads", "exclusive vs shared auto insurance leads"),
        ("https://yellowtack.com/guides/questions-to-ask-a-lead-vendor", "questions to ask an auto insurance lead vendor"),
    ],
}

DEFAULT_TARGETS: dict[str, list[tuple[str, str]]] = {
    domain: CUSTOM_TARGETS.get(domain, [(f"https://{domain}/", domain)])
    for domain in PORTFOLIO_ACCOUNT_MAP
}

EXTRA_SNAPSHOT_COLUMNS: list[tuple[str, str]] = [
    ("gsc_found_pages", "INTEGER"),
    ("gsc_top10_pages", "INTEGER"),
    ("gsc_top20_pages", "INTEGER"),
    ("gsc_clicks_7d", "INTEGER"),
    ("gsc_impressions_7d", "INTEGER"),
    ("gsc_prev_found_pages", "INTEGER"),
    ("gsc_prev_top10_pages", "INTEGER"),
    ("gsc_prev_top20_pages", "INTEGER"),
    ("gsc_prev_clicks_7d", "INTEGER"),
    ("gsc_window_start", "TEXT"),
    ("gsc_window_end", "TEXT"),
]


def connect(db_path: Path = DEFAULT_DB) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cadence_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            domain TEXT NOT NULL,
            captured_at TEXT NOT NULL,
            label TEXT NOT NULL,
            sitemap_urls INTEGER,
            gsc_clicks INTEGER,
            gsc_impressions INTEGER,
            gsc_indexed INTEGER,
            gsc_not_indexed INTEGER,
            engines_probed INTEGER,
            urls_cited INTEGER,
            payload_json TEXT NOT NULL
        )
        """
    )
    existing = {r["name"] for r in conn.execute("PRAGMA table_info(cadence_snapshots)").fetchall()}
    for col, col_type in EXTRA_SNAPSHOT_COLUMNS:
        if col not in existing:
            conn.execute(f"ALTER TABLE cadence_snapshots ADD COLUMN {col} {col_type}")
    conn.commit()
    return conn


def record_snapshot(
    conn: sqlite3.Connection,
    domain: str,
    label: str,
    payload: dict[str, Any],
    captured_at: str | None = None,
) -> int:
    ts = captured_at or datetime.now(timezone.utc).isoformat()
    cur = conn.execute(
        """
        INSERT INTO cadence_snapshots (
            domain, captured_at, label, sitemap_urls, gsc_clicks, gsc_impressions,
            gsc_indexed, gsc_not_indexed, engines_probed, urls_cited,
            gsc_found_pages, gsc_top10_pages, gsc_top20_pages, gsc_clicks_7d, gsc_impressions_7d,
            gsc_prev_found_pages, gsc_prev_top10_pages, gsc_prev_top20_pages, gsc_prev_clicks_7d,
            gsc_window_start, gsc_window_end, payload_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            domain,
            ts,
            label,
            payload.get("sitemap_urls"),
            payload.get("gsc_3m_clicks", payload.get("gsc_clicks_7d")),
            payload.get("gsc_3m_impressions", payload.get("gsc_impressions_7d")),
            payload.get("gsc_indexed_pages", payload.get("gsc_found_pages")),
            payload.get("gsc_not_indexed_pages"),
            payload.get("engines_probed"),
            payload.get("urls_cited"),
            payload.get("gsc_found_pages"),
            payload.get("gsc_top10_pages"),
            payload.get("gsc_top20_pages"),
            payload.get("gsc_clicks_7d"),
            payload.get("gsc_impressions_7d"),
            payload.get("gsc_prev_found_pages"),
            payload.get("gsc_prev_top10_pages"),
            payload.get("gsc_prev_top20_pages"),
            payload.get("gsc_prev_clicks_7d"),
            payload.get("gsc_window_start"),
            payload.get("gsc_window_end"),
            json.dumps(payload, sort_keys=True),
        ),
    )
    conn.commit()
    return int(cur.lastrowid)


def count_sitemap_urls(domain: str, timeout: int = 10) -> int | None:
    try:
        sm_req = urllib.request.Request(
            f"https://{domain}/sitemap.xml", headers={"User-Agent": "OrreryCadence/1.0"}
        )
        sm_xml = urllib.request.urlopen(sm_req, timeout=timeout).read().decode("utf-8", errors="ignore")
        count = len(re.findall(r"<loc>", sm_xml))
        return count if count > 0 else None
    except Exception:
        return None


def resolve_service_account_path(explicit: Path | None = None) -> Path:
    if explicit and explicit.exists():
        return explicit
    env_path = os.environ.get("GSC_SERVICE_ACCOUNT_PATH")
    if env_path and Path(env_path).exists():
        return Path(env_path)
    for cand in DEFAULT_SA_CANDIDATES:
        if cand.exists():
            return cand
    raise FileNotFoundError(
        "No GSC service account JSON found. Set GSC_SERVICE_ACCOUNT_PATH or place it at "
        f"{DEFAULT_SA_CANDIDATES[0]}."
    )


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def get_gsc_access_token(sa_path: Path) -> tuple[str, str]:
    sa = json.loads(sa_path.read_text(encoding="utf-8"))
    client_email = sa["client_email"]
    now = int(time.time())
    header = _b64u(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claims = _b64u(
        json.dumps(
            {
                "iss": client_email,
                "scope": "https://www.googleapis.com/auth/webmasters.readonly",
                "aud": "https://oauth2.googleapis.com/token",
                "iat": now,
                "exp": now + 3600,
            }
        ).encode()
    )
    signing_input = f"{header}.{claims}".encode()
    with tempfile.NamedTemporaryFile("w", delete=False) as kf:
        kf.write(sa["private_key"])
        kpath = kf.name
    try:
        sig = subprocess.check_output(["openssl", "dgst", "-sha256", "-sign", kpath], input=signing_input)
    finally:
        Path(kpath).unlink(missing_ok=True)
    jwt_tok = f"{header}.{claims}.{_b64u(sig)}"
    token_req = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=urllib.parse.urlencode(
            {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": jwt_tok}
        ).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(token_req, timeout=15) as resp:
        return json.loads(resp.read().decode())["access_token"], client_email


def normalize_gsc_domain(site_url: str) -> str:
    s = site_url.strip().lower()
    if s.startswith("sc-domain:"):
        return s[len("sc-domain:") :].strip("/")
    parsed = urllib.parse.urlparse(s)
    host = parsed.hostname or s
    if host.startswith("www."):
        host = host[4:]
    return host.strip("/")


def deduplicate_gsc_properties(entries: list[dict[str, Any]]) -> dict[str, str]:
    """Return {domain: preferred_siteUrl}, preferring sc-domain: over URL-prefix."""
    selected: dict[str, str] = {}
    for entry in entries:
        site_url = str(entry.get("siteUrl") or "")
        if not site_url:
            continue
        dom = normalize_gsc_domain(site_url)
        if dom not in selected or site_url.startswith("sc-domain:"):
            selected[dom] = site_url
    return selected


def list_gsc_properties(access_token: str) -> dict[str, str]:
    req = urllib.request.Request(
        "https://www.googleapis.com/webmasters/v3/sites",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        entries = json.loads(resp.read().decode()).get("siteEntry", [])
    return deduplicate_gsc_properties(entries)


def query_gsc_window(access_token: str, site_url: str, start_date: str, end_date: str) -> dict[str, int]:
    enc_url = urllib.parse.quote(site_url, safe="")
    req = urllib.request.Request(
        f"https://www.googleapis.com/webmasters/v3/sites/{enc_url}/searchAnalytics/query",
        data=json.dumps(
            {
                "startDate": start_date,
                "endDate": end_date,
                "dimensions": ["page"],
                "rowLimit": 25000,
            }
        ).encode(),
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        rows = json.loads(resp.read().decode()).get("rows", [])
    return {
        "found_pages": len(rows),
        "top10_pages": sum(1 for r in rows if float(r.get("position", 999)) <= 10.0),
        "top20_pages": sum(1 for r in rows if float(r.get("position", 999)) <= 20.0),
        "clicks": int(sum(r.get("clicks", 0) for r in rows)),
        "impressions": int(sum(r.get("impressions", 0) for r in rows)),
    }


def compute_gsc_windows(today: date | None = None) -> tuple[tuple[str, str], tuple[str, str]]:
    """Return ((prev_start, prev_end), (curr_start, curr_end)) accounting for ~48h GSC lag."""
    ref = today or date.today()
    curr_end = ref - timedelta(days=2)
    curr_start = curr_end - timedelta(days=6)
    prev_end = curr_start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=6)
    return (prev_start.isoformat(), prev_end.isoformat()), (curr_start.isoformat(), curr_end.isoformat())


def sync_gsc_portfolio(
    db_path: Path = DEFAULT_DB,
    sa_path: Path | None = None,
    label: str = "gsc-weekly",
) -> dict[str, Any]:
    resolved_sa = resolve_service_account_path(sa_path)
    token, client_email = get_gsc_access_token(resolved_sa)
    props = list_gsc_properties(token)
    (prev_start, prev_end), (curr_start, curr_end) = compute_gsc_windows()

    conn = connect(db_path)
    synced: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    for domain, site_url in sorted(props.items()):
        try:
            curr = query_gsc_window(token, site_url, curr_start, curr_end)
            prev = query_gsc_window(token, site_url, prev_start, prev_end)
            sitemap_urls = count_sitemap_urls(domain)
            payload = {
                "domain": domain,
                "gsc_property": site_url,
                "sitemap_urls": sitemap_urls,
                "gsc_found_pages": curr["found_pages"],
                "gsc_top10_pages": curr["top10_pages"],
                "gsc_top20_pages": curr["top20_pages"],
                "gsc_clicks_7d": curr["clicks"],
                "gsc_impressions_7d": curr["impressions"],
                "gsc_prev_found_pages": prev["found_pages"],
                "gsc_prev_top10_pages": prev["top10_pages"],
                "gsc_prev_top20_pages": prev["top20_pages"],
                "gsc_prev_clicks_7d": prev["clicks"],
                "gsc_window_start": curr_start,
                "gsc_window_end": curr_end,
            }
            snap_id = record_snapshot(conn, domain, label, payload)
            synced.append({"snapshot_id": snap_id, **payload})
        except Exception as exc:
            errors.append({"domain": domain, "site_url": site_url, "error": str(exc)})

    conn.close()
    missing = [d for d in sorted(PORTFOLIO_ACCOUNT_MAP) if d not in props]
    return {
        "service_account": client_email,
        "window_curr": [curr_start, curr_end],
        "window_prev": [prev_start, prev_end],
        "authorized_count": len(props),
        "total_portfolio": len(PORTFOLIO_ACCOUNT_MAP),
        "synced": synced,
        "missing_domains": missing,
        "errors": errors,
    }


def load_latest_gsc_rows(db_path: Path = DEFAULT_DB) -> list[dict[str, Any]]:
    conn = connect(db_path)
    rows = conn.execute(
        """
        SELECT c.*
        FROM cadence_snapshots c
        INNER JOIN (
            SELECT domain, MAX(id) AS max_id
            FROM cadence_snapshots
            WHERE gsc_found_pages IS NOT NULL
            GROUP BY domain
        ) latest ON c.id = latest.max_id
        ORDER BY COALESCE(c.gsc_clicks_7d, 0) DESC, COALESCE(c.gsc_found_pages, 0) DESC, c.domain ASC
        """
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def format_weekly_scorecard(rows: list[dict[str, Any]], total_portfolio: int = len(PORTFOLIO_ACCOUNT_MAP)) -> str:
    if not rows:
        return (
            "No GSC weekly snapshots recorded yet. Run `python3 cadence_tracker.py gsc-sync` "
            "after adding `seo-bot@birthverse-seo.iam.gserviceaccount.com` to your GSC properties."
        )

    tot_found_now = sum(r.get("gsc_found_pages") or 0 for r in rows)
    tot_found_prev = sum(r.get("gsc_prev_found_pages") or 0 for r in rows)
    tot_sitemap = sum(r.get("sitemap_urls") or 0 for r in rows)
    tot_top10_now = sum(r.get("gsc_top10_pages") or 0 for r in rows)
    tot_top10_prev = sum(r.get("gsc_prev_top10_pages") or 0 for r in rows)
    tot_top20_now = sum(r.get("gsc_top20_pages") or 0 for r in rows)
    tot_top20_prev = sum(r.get("gsc_prev_top20_pages") or 0 for r in rows)
    tot_clicks_now = sum(r.get("gsc_clicks_7d") or 0 for r in rows)
    tot_clicks_prev = sum(r.get("gsc_prev_clicks_7d") or 0 for r in rows)

    of_str = f" of {tot_sitemap}" if tot_sitemap > 0 else ""
    w_start = rows[0].get("gsc_window_start") or "?"
    w_end = rows[0].get("gsc_window_end") or "?"

    lines = [
        f"Google now finds {tot_found_now}{of_str} pages across {len(rows)} connected site(s) ({w_start} to {w_end}). Last week it found {tot_found_prev}.",
        "",
        "| Site | Found in Google (last week -> now) | In Google's top 10 | In top 20 | Google visits (7 days) |",
        "|---|---|---:|---:|---:|",
    ]
    for r in rows:
        prev_f = r.get("gsc_prev_found_pages") or 0
        now_f = r.get("gsc_found_pages") or 0
        sm = r.get("sitemap_urls")
        found_cell = f"{prev_f} -> {now_f} of {sm}" if sm else f"{prev_f} -> {now_f}"
        clicks_prev = r.get("gsc_prev_clicks_7d") or 0
        clicks_now = r.get("gsc_clicks_7d") or 0
        clicks_cell = f"{clicks_now} (prev {clicks_prev})"
        lines.append(
            f"| {r['domain']} | {found_cell} | {r.get('gsc_top10_pages') or 0} | "
            f"{r.get('gsc_top20_pages') or 0} | {clicks_cell} |"
        )

    lines.extend(
        [
            "",
            f"In all, {tot_top10_now} pages are in Google's top 10 ({tot_top10_prev} last week) and "
            f"{tot_top20_now} are in the top 20 ({tot_top20_prev} last week). "
            f"Visits from Google went from {tot_clicks_prev} to {tot_clicks_now}.",
            f"Portfolio GSC API coverage: {len(rows)}/{total_portfolio} active sites connected.",
        ]
    )
    return "\n".join(lines)


def run_cadence(domain: str, db_path: Path = DEFAULT_DB, label: str = "weekly") -> dict[str, Any]:
    targets = DEFAULT_TARGETS.get(domain, [(f"https://{domain}/", domain)])
    pages = []
    urls_cited = 0
    engines_probed = 0
    sitemap_urls = count_sitemap_urls(domain)

    for url, query in targets:
        hum = {"word_count": 0, "humanization_score": None}
        rag = {"rag_score": None}
        fetch_status = "ok"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "OrreryCadence/1.0"})
            html = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", errors="ignore")
            main = re.search(r"<main[^>]*>([\s\S]*?)</main>", html)
            body = re.sub(r"<[^>]+>", " ", re.sub(r"<svg[\s\S]*?</svg>", " ", main.group(1) if main else html))
            hum = recommendations.analyze_content_humanization(body, url)
            rag = recommendations.analyze_rag_chunkability(html, url)
        except Exception as exc:
            fetch_status = f"fetch_error: {exc}"
        probe = rag_citation_probes.probe_rag_citations(query, domain)
        engines_probed = max(engines_probed, probe["engines_probed"])
        if probe["engines_cited"]:
            urls_cited += 1
        pages.append(
            {
                "url": url,
                "query": query,
                "fetch_status": fetch_status,
                "words": hum["word_count"],
                "humanize_score": hum["humanization_score"],
                "rag_score": rag["rag_score"],
                "engines_cited": probe["engines_cited"],
            }
        )

    conn = connect(db_path)
    prev = conn.execute(
        "SELECT * FROM cadence_snapshots WHERE domain = ? ORDER BY id DESC LIMIT 1",
        (domain,),
    ).fetchone()
    payload = {
        "domain": domain,
        "sitemap_urls": sitemap_urls,
        "engines_probed": engines_probed,
        "urls_cited": urls_cited,
        "pages": pages,
    }
    snap_id = record_snapshot(conn, domain, label, payload)
    delta = {
        "snapshot_id": snap_id,
        "domain": domain,
        "label": label,
        "sitemap_urls": sitemap_urls,
        "urls_cited": urls_cited,
        "delta_urls_cited": (urls_cited - (prev["urls_cited"] or 0)) if prev else 0,
        "engines_probed": engines_probed,
        "pages": pages,
    }
    conn.close()
    return delta


def run_portfolio(db_path: Path = DEFAULT_DB, label: str = "weekly") -> list[dict[str, Any]]:
    return [run_cadence(domain, db_path=db_path, label=label) for domain in DEFAULT_TARGETS]


def list_history(domain: str | None = None, db_path: Path = DEFAULT_DB) -> list[dict[str, Any]]:
    conn = connect(db_path)
    if domain:
        rows = conn.execute("SELECT * FROM cadence_snapshots WHERE domain = ? ORDER BY id ASC", (domain,)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM cadence_snapshots ORDER BY id ASC").fetchall()
    conn.close()
    return [
        {
            "id": r["id"],
            "domain": r["domain"],
            "captured_at": r["captured_at"],
            "label": r["label"],
            "sitemap_urls": r["sitemap_urls"],
            "gsc_clicks": r["gsc_clicks"],
            "gsc_impressions": r["gsc_impressions"],
            "gsc_indexed": r["gsc_indexed"],
            "gsc_not_indexed": r["gsc_not_indexed"],
            "gsc_found_pages": r["gsc_found_pages"],
            "gsc_top10_pages": r["gsc_top10_pages"],
            "gsc_top20_pages": r["gsc_top20_pages"],
            "gsc_clicks_7d": r["gsc_clicks_7d"],
            "engines_probed": r["engines_probed"],
            "urls_cited": r["urls_cited"],
        }
        for r in rows
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="orrery-cadence")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_rec = sub.add_parser("import-baseline", help="Import a baseline.json file into Orrery SQLite")
    p_rec.add_argument("json_file", type=Path)

    p_run = sub.add_parser("run", help="Run live 5-engine RAG + humanization cadence check for a domain")
    p_run.add_argument("domain")
    p_run.add_argument("--label", default="weekly")

    p_all = sub.add_parser("run-all", help="Run live cadence check across the entire active portfolio")
    p_all.add_argument("--label", default="weekly")

    p_hist = sub.add_parser("history", help="Print stored baseline and cadence snapshots")
    p_hist.add_argument("domain", nargs="?")

    p_gsc = sub.add_parser("gsc-sync", help="Sync 7d vs prior-7d GSC KPIs across all authorized properties")
    p_gsc.add_argument("--sa", type=Path, default=None, help="Path to GSC service account JSON")
    p_gsc.add_argument("--label", default="gsc-weekly")
    p_gsc.add_argument("--json", action="store_true", help="Print JSON instead of markdown scorecard")

    sub.add_parser("scorecard", help="Render the latest weekly GSC executive scorecard from SQLite")

    p_miss = sub.add_parser("gsc-missing", help="List active portfolio domains missing GSC service-account access")
    p_miss.add_argument("--sa", type=Path, default=None)

    args = parser.parse_args(argv)
    if args.cmd == "import-baseline":
        data = json.loads(args.json_file.read_text(encoding="utf-8"))
        ts = data.get("captured_at")
        label = data.get("cadence_baseline", "day_0")
        conn = connect(args.db)
        ids = {}
        for key in ("mediwells", "brazenkitchen"):
            if key in data:
                entry = dict(data[key])
                entry.setdefault("engines_probed", 5 if key == "mediwells" else 0)
                entry.setdefault("urls_cited", 0)
                ids[entry["domain"]] = record_snapshot(conn, entry["domain"], label, entry, captured_at=ts)
        conn.close()
        print(json.dumps({"db": str(args.db), "imported": ids}, indent=2))
        return 0
    if args.cmd == "run":
        print(json.dumps(run_cadence(args.domain, db_path=args.db, label=args.label), indent=2))
        return 0
    if args.cmd == "run-all":
        print(json.dumps(run_portfolio(db_path=args.db, label=args.label), indent=2))
        return 0
    if args.cmd == "history":
        print(json.dumps(list_history(args.domain, db_path=args.db), indent=2))
        return 0
    if args.cmd == "gsc-sync":
        res = sync_gsc_portfolio(db_path=args.db, sa_path=args.sa, label=args.label)
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            print(format_weekly_scorecard(load_latest_gsc_rows(args.db)))
            if res["missing_domains"]:
                print(
                    f"\nPending GSC access for `{res['service_account']}`: "
                    f"{len(res['missing_domains'])}/{res['total_portfolio']} active domains "
                    "(run `python3 cadence_tracker.py gsc-missing` for the per-account list)."
                )
        return 0
    if args.cmd == "scorecard":
        print(format_weekly_scorecard(load_latest_gsc_rows(args.db)))
        return 0
    if args.cmd == "gsc-missing":
        resolved_sa = resolve_service_account_path(args.sa)
        token, client_email = get_gsc_access_token(resolved_sa)
        props = list_gsc_properties(token)
        grouped: dict[str, list[str]] = {}
        for dom, meta in sorted(PORTFOLIO_ACCOUNT_MAP.items()):
            if dom not in props:
                key = f"{meta['chrome_slot']} ({meta['gsc_account']} / CF:{meta['cf_account']})"
                grouped.setdefault(key, []).append(dom)
        print(f"Service account: {client_email}")
        print(f"Authorized: {len(props)} / {len(PORTFOLIO_ACCOUNT_MAP)}")
        for group, doms in sorted(grouped.items()):
            print(f"\n{group} — {len(doms)} domains:")
            for dom in doms:
                print(f"  - {dom}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
