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
import glob
import http.server
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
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
DEFAULT_OAUTH_TOKENS_PATH = Path.home() / ".config" / "orrery" / "gsc_oauth_tokens.json"
DEFAULT_OAUTH_CLIENT_CANDIDATES = [
    Path.home() / ".config" / "orrery" / "gsc_client_secret.json",
    Path.home() / ".config" / "gws" / "client_secret.json",
]
KNOWN_GSC_ACCOUNTS: dict[str, str] = {
    "walter": "walterhudson462@gmail.com",
    "huw": "huw@quoteotter.com",
    "mediwells": "huw@mediwells.com",
}

# Path segments tracked separately inside a domain's weekly GSC numbers, e.g. a
# directory test living under one folder. Computed from the same page-level rows.
GSC_PATH_SEGMENTS: dict[str, list[tuple[str, str]]] = {
    "backflowfittings.com": [("Texas tester directory", "/testers/")],
}


# Canonical active portfolio map: domain -> {cf_account, gsc_account, chrome_slot}
# Covers all 52 active/live sites across Walter CF, Netlify/External, and Huw CF.
# Excludes cold-email redirect aliases and lost/dropped domains.
PORTFOLIO_ACCOUNT_MAP: dict[str, dict[str, str]] = {
    # Walter Cloudflare + Netlify / External (GSC /u/2 - walterhudson462@gmail.com)
    "birthverse.com": {"cf_account": "walter", "gsc_account": "walterhudson462@gmail.com", "chrome_slot": "/u/2"},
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
    "mediwells.com": {"cf_account": "huw", "gsc_account": "huw@mediwells.com", "chrome_slot": "/u/mediwells"},
    "pearlfinancing.com": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
    "quoteotter.com": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
    "rxrev.com": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
    "totalbenefitsguide.com": {"cf_account": "huw", "gsc_account": "huw@mediwells.com", "chrome_slot": "/u/mediwells"},
    "westhavenpartners.co": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
    "yellowstake.com": {"cf_account": "huw", "gsc_account": "huw@quoteotter.com", "chrome_slot": "/u/4"},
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
    "pearlfinancing.com": [
        ("https://pearlfinancing.com/", "small business working capital and SBA loans"),
        ("https://pearlfinancing.com/blog/equipment-financing-vs-leasing/", "equipment financing vs leasing small business"),
        ("https://pearlfinancing.com/blog/merchant-cash-advance-3-questions/", "questions before taking a merchant cash advance"),
    ],
    "heritagefamilysolutions.com": [
        ("https://heritagefamilysolutions.com/", "Medicare ACA and final expense insurance agents"),
        ("https://heritagefamilysolutions.com/guides/burial-insurance-for-seniors-over-70/", "burial insurance for seniors over 70 no waiting period"),
        ("https://heritagefamilysolutions.com/guides/medicare-advantage-vs-medigap-plan-g/", "Medicare Advantage vs Medigap Plan G 2026"),
    ],
    "callfinix.com": [
        ("https://callfinix.com/", "pay per call tracking and call margin ledger"),
    ],
    "westhavenpartners.co": [
        ("https://westhavenpartners.co/", "Westhaven Partners insurance distribution operating company"),
        ("https://westhavenpartners.co/insights/integrated-call-and-lead-marketplace-economics/", "integrated call and lead marketplace CPA CPC economics"),
    ],
    "assuredfinalexpense.com": [
        ("https://assuredfinalexpense.com/", "final expense life insurance burial coverage quotes"),
        ("https://assuredfinalexpense.com/guides/how-much-final-expense-insurance-do-i-need/", "average funeral cost 2026 how much final expense insurance"),
        ("https://assuredfinalexpense.com/guides/level-vs-graded-vs-guaranteed-issue-final-expense/", "level vs graded vs guaranteed issue final expense insurance"),
        ("https://assuredfinalexpense.com/guides/burial-insurance-rates-by-age-50-to-85/", "burial insurance rates by age 50 to 85 monthly cost table"),
        ("https://assuredfinalexpense.com/guides/final-expense-insurance-with-diabetes-or-copd/", "final expense insurance for diabetics COPD day one coverage"),
    ],
    "healthcoveragepros.com": [
        ("https://healthcoveragepros.com/", "under 65 affordable health insurance plans compared"),
        ("https://healthcoveragepros.com/guides/aca-bronze-vs-silver-vs-gold-and-csr-plans/", "ACA bronze vs silver vs gold CSR plans 2026"),
        ("https://healthcoveragepros.com/guides/aca-marketplace-vs-short-term-vs-cobra-health-insurance/", "ACA marketplace vs short term health insurance vs COBRA"),
        ("https://healthcoveragepros.com/guides/aca-subsidy-income-limits-2026/", "2026 ACA subsidy income limits federal poverty level chart"),
        ("https://healthcoveragepros.com/guides/special-enrollment-period-qualifying-life-events/", "ACA special enrollment period qualifying life events 60 day window"),
    ],
    "rxrev.com": [
        ("https://rxrev.com/", "RxRev medical practice revenue cycle denial management aging AR"),
        ("https://rxrev.com/services/", "medical billing denial management credentialing services for practices"),
        ("https://rxrev.com/resources/denial-queue-playbook/", "medical billing denial queue playbook reduce claim denials"),
    ],
    "brazenkitchen.com": [
        ("https://brazenkitchen.com/vitamix-6300-review-is-the-vitamix-6300-good-youll-see/", "Vitamix 6300 review specs pros cons"),
        ("https://brazenkitchen.com/vitamix-5200-vs-vitamix-7500/", "Vitamix 5200 vs 7500 comparison"),
        ("https://brazenkitchen.com/8-easy-food-blender-tips/", "best food blender layering tips"),
        ("https://brazenkitchen.com/magic-bullet-vs-nutribullet-which-blender-to-choose/", "Magic Bullet vs NutriBullet comparison"),
        ("https://brazenkitchen.com/masticating-juicer-vs-centrifugal-juicer-which-one-is-best/", "masticating vs centrifugal juicer yield comparison"),
    ],
    "supplementheadquarters.com": [
        ("https://supplementheadquarters.com/", "Supplement Headquarters vitamins protein brands directory"),
        ("https://supplementheadquarters.com/guides/read-a-supplement-label/", "how to read a supplement facts label serving size"),
        ("https://supplementheadquarters.com/guides/third-party-tested-supplement-certifications/", "USP Verified vs NSF Certified for Sport vs ConsumerLab supplements"),
        ("https://supplementheadquarters.com/guides/creatine-magnesium-omega-3-dosing-guide/", "creatine monohydrate magnesium glycinate omega-3 EPA DHA dosing guide"),
    ],
    "futr.work": [
        ("https://futr.work/", "modular AI pods for small business automation"),
        ("https://futr.work/compare/zapier-make", "futr.work vs Zapier and Make autonomous edge pods"),
        ("https://futr.work/missed-call-textback", "automated missed call text back AI pod"),
        ("https://futr.work/blog/death-of-zapier-autonomous-edge-pods", "replacing Zapier with Cloudflare Workers AI pods"),
    ],
    "5bestsupplements.com": [
        ("https://5bestsupplements.com/", "label-first supplement buying guides compared"),
        ("https://5bestsupplements.com/5-best-whey-protein-powders/", "whey protein powder label comparison amino spiking"),
        ("https://5bestsupplements.com/magnesium-glycinate-vs-citrate-vs-threonate/", "magnesium glycinate vs citrate vs threonate comparison"),
        ("https://5bestsupplements.com/creatine-monohydrate-vs-hcl-comparison/", "creatine monohydrate vs HCl dosing comparison"),
    ],
    "golfinggurus.com": [("https://golfinggurus.com/", "golf clubs and gear buying guides")],
    "nailfungusalert.com": [("https://nailfungusalert.com/", "toenail fungus treatment options guide")],
    "backflowfittings.com": [("https://backflowfittings.com/", "backflow preventer testing and fittings guide")],
    "solarpowersurvey.com": [
        ("https://solarpowersurvey.com/", "residential solar panel eligibility and property savings survey"),
        ("https://solarpowersurvey.com/solar-lease-vs-loan-vs-cash-purchase", "solar lease vs solar loan vs cash purchase 2026"),
        ("https://solarpowersurvey.com/solar-panel-payback-period-and-battery-cost", "solar panel payback period and home battery cost"),
    ],
    "redcloudventures.co": [("https://redcloudventures.co/", "Red Cloud Ventures digital portfolio")],
    "birthverse.com": [
        ("https://birthverse.com/", "birthday bible verse calculator find your birth verse"),
    ],
    "caryemergencytreeremoval.com": [
        ("https://caryemergencytreeremoval.com/", "24/7 emergency tree removal Cary NC"),
        ("https://caryemergencytreeremoval.com/fallen-tree-on-house/", "fallen tree on house removal Cary NC"),
        ("https://caryemergencytreeremoval.com/storm-damage-cleanup/", "storm damage tree cleanup Cary NC"),
        ("https://caryemergencytreeremoval.com/crane-assisted-tree-removal/", "crane assisted tree removal Cary NC"),
    ],
    "medsafewaste.com": [
        ("https://medsafewaste.com/", "medical waste disposal sharps pharmaceutical waste quotes"),
        ("https://medsafewaste.com/services/medical-waste-disposal/", "regulated medical waste disposal container pickup quotes"),
        ("https://medsafewaste.com/services/reusable-sharps-program/", "reusable sharps container exchange program clinics"),
    ],
    "shredmotoco.com": [
        ("https://shredmotoco.com/", "Shred Pegs Harley road racing M8 footpeg brackets"),
        ("https://shredmotoco.com/guides/m8-shred-brackets-fitment", "M8 Shred Brackets Low Rider S ST footpeg fitment"),
        ("https://shredmotoco.com/guides/harley-cornering-clearance-and-lean-angle", "how to increase lean angle Harley Low Rider ST Dyna pegs"),
        ("https://shredmotoco.com/guides/harley-floorboards-vs-mid-pegs-clearance", "Harley floorboards vs mid control pegs cornering clearance"),
    ],
    "aaa-credit.com": [("https://aaa-credit.com/", "credit repair and score rebuilding guide")],
    "applyforsavings.com": [("https://applyforsavings.com/", "best cash back apps and utility savings")],
    "fractionpath.com": [("https://fractionpath.com/", "FractionPath venture studio portfolio")],
    "yellowstake.com": [
        ("https://yellowstake.com/", "exclusive personal auto insurance leads for agencies"),
        ("https://yellowstake.com/guides/exclusive-vs-shared-auto-insurance-leads", "exclusive vs shared auto insurance leads"),
        ("https://yellowstake.com/guides/questions-to-ask-a-lead-vendor", "questions to ask an auto insurance lead vendor"),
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


def summarize_gsc_rows(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "found_pages": len(rows),
        "top10_pages": sum(1 for r in rows if float(r.get("position", 999)) <= 10.0),
        "top20_pages": sum(1 for r in rows if float(r.get("position", 999)) <= 20.0),
        "clicks": int(sum(r.get("clicks", 0) for r in rows)),
        "impressions": int(sum(r.get("impressions", 0) for r in rows)),
    }


def gsc_row_path(row: dict[str, Any]) -> str:
    keys = row.get("keys") or [""]
    return urllib.parse.urlparse(str(keys[0])).path or "/"


def summarize_gsc_segments(rows: list[dict[str, Any]], segments: list[tuple[str, str]]) -> dict[str, dict[str, int]]:
    return {
        name: summarize_gsc_rows([r for r in rows if gsc_row_path(r).startswith(prefix)])
        for name, prefix in segments
    }


def query_gsc_window(
    access_token: str,
    site_url: str,
    start_date: str,
    end_date: str,
    segments: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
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
    summary: dict[str, Any] = summarize_gsc_rows(rows)
    if segments:
        summary["segments"] = summarize_gsc_segments(rows, segments)
    return summary


def compute_gsc_windows(today: date | None = None) -> tuple[tuple[str, str], tuple[str, str]]:
    """Return ((prev_start, prev_end), (curr_start, curr_end)) accounting for ~48h GSC lag."""
    ref = today or date.today()
    curr_end = ref - timedelta(days=2)
    curr_start = curr_end - timedelta(days=6)
    prev_end = curr_start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=6)
    return (prev_start.isoformat(), prev_end.isoformat()), (curr_start.isoformat(), curr_end.isoformat())


def resolve_oauth_client_path(explicit: Path | None = None) -> Path:
    if explicit and explicit.exists():
        return explicit
    env_path = os.environ.get("GSC_OAUTH_CLIENT_SECRET_PATH")
    if env_path and Path(env_path).exists():
        return Path(env_path)
    for cand in DEFAULT_OAUTH_CLIENT_CANDIDATES:
        if cand.exists():
            return cand
    for pattern in (
        str(Path.home() / ".config" / "orrery" / "client_secret*.json"),
        str(Path.home() / ".config" / "claude-google-drive-credentials" / "client_secret*.json"),
        str(Path.home() / "Downloads" / "client_secret*.json"),
    ):
        for match in sorted(glob.glob(pattern)):
            p = Path(match)
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                if "installed" in raw:
                    return p
            except Exception:
                continue
    raise FileNotFoundError(
        "No Desktop OAuth client_secret JSON found. Save your Google Cloud OAuth Desktop "
        f"client JSON to {DEFAULT_OAUTH_CLIENT_CANDIDATES[0]} or pass --client-secret."
    )


def load_oauth_client_config(client_path: Path) -> dict[str, str]:
    raw = json.loads(client_path.read_text(encoding="utf-8"))
    cfg = raw.get("installed") or raw.get("web")
    if not cfg or not cfg.get("client_id") or not cfg.get("client_secret"):
        raise ValueError(f"Invalid OAuth client JSON: {client_path}")
    return {
        "client_id": cfg["client_id"],
        "client_secret": cfg["client_secret"],
        "auth_uri": cfg.get("auth_uri", "https://accounts.google.com/o/oauth2/auth"),
        "token_uri": cfg.get("token_uri", "https://oauth2.googleapis.com/token"),
        "project_id": cfg.get("project_id", ""),
    }


def load_oauth_tokens(tokens_path: Path = DEFAULT_OAUTH_TOKENS_PATH) -> dict[str, dict[str, Any]]:
    if not tokens_path.exists():
        return {}
    return json.loads(tokens_path.read_text(encoding="utf-8"))


def save_oauth_tokens(tokens: dict[str, dict[str, Any]], tokens_path: Path = DEFAULT_OAUTH_TOKENS_PATH) -> None:
    tokens_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tokens_path.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(tokens, fh, indent=2, sort_keys=True)
    os.chmod(str(tmp), 0o600)
    tmp.replace(tokens_path)


def refresh_oauth_access_token(entry: dict[str, Any]) -> str:
    client_path = Path(entry["client_secret_path"])
    cfg = load_oauth_client_config(client_path)
    req = urllib.request.Request(
        cfg["token_uri"],
        data=urllib.parse.urlencode(
            {
                "client_id": cfg["client_id"],
                "client_secret": cfg["client_secret"],
                "refresh_token": entry["refresh_token"],
                "grant_type": "refresh_token",
            }
        ).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode())["access_token"]


def run_gsc_oauth_flow(
    alias: str,
    email_hint: str | None = None,
    client_secret_path: Path | None = None,
    tokens_path: Path = DEFAULT_OAUTH_TOKENS_PATH,
    open_browser: bool = True,
    timeout_sec: int = 600,
) -> dict[str, Any]:
    resolved_client = resolve_oauth_client_path(client_secret_path)
    cfg = load_oauth_client_config(resolved_client)
    state = secrets.token_urlsafe(16)
    captured: dict[str, str] = {}

    class CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if "code" in qs:
                captured["code"] = qs["code"][0]
                captured["state"] = (qs.get("state") or [""])[0]
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(
                    f"<html><body style='font-family:system-ui;padding:2rem'>"
                    f"<h2>Orrery GSC OAuth connected ({alias})</h2>"
                    f"<p>You can close this tab and return to your terminal.</p></body></html>".encode()
                )
            else:
                captured["error"] = (qs.get("error") or ["unknown_error"])[0]
                self.send_response(400)
                self.end_headers()
                self.wfile.write(f"OAuth failed: {captured['error']}".encode())

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), CallbackHandler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/callback"
    hint = email_hint or KNOWN_GSC_ACCOUNTS.get(alias)
    params = {
        "client_id": cfg["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "https://www.googleapis.com/auth/webmasters.readonly",
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    if hint:
        params["login_hint"] = hint
    auth_url = f"{cfg['auth_uri']}?{urllib.parse.urlencode(params)}"
    print(f"\nAuthorize GSC account '{alias}' ({hint or 'choose account'}) using project '{cfg['project_id']}':")
    print(f"  {auth_url}\n")
    if open_browser:
        try:
            webbrowser.open(auth_url)
        except Exception:
            pass

    server.timeout = 1.0
    deadline = time.time() + timeout_sec
    while "code" not in captured and "error" not in captured and time.time() < deadline:
        server.handle_request()
    server.server_close()

    if "error" in captured:
        raise RuntimeError(f"Google OAuth returned error: {captured['error']}")
    if "code" not in captured:
        raise TimeoutError(f"Timed out waiting {timeout_sec}s for OAuth callback for '{alias}'.")
    if captured.get("state") != state:
        raise RuntimeError("OAuth state mismatch.")

    token_req = urllib.request.Request(
        cfg["token_uri"],
        data=urllib.parse.urlencode(
            {
                "code": captured["code"],
                "client_id": cfg["client_id"],
                "client_secret": cfg["client_secret"],
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            }
        ).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(token_req, timeout=20) as resp:
        tok_data = json.loads(resp.read().decode())

    refresh_token = tok_data.get("refresh_token")
    access_token = tok_data.get("access_token")
    if not refresh_token:
        raise RuntimeError("Google did not return a refresh_token (revoke prior app grant or retry with prompt=consent).")

    props = list_gsc_properties(access_token)
    tokens = load_oauth_tokens(tokens_path)
    tokens[alias] = {
        "email": hint or alias,
        "refresh_token": refresh_token,
        "client_secret_path": str(resolved_client),
        "project_id": cfg["project_id"],
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    save_oauth_tokens(tokens, tokens_path)
    return {
        "alias": alias,
        "email": hint or alias,
        "project_id": cfg["project_id"],
        "properties_found": len(props),
        "domains": sorted(props.keys()),
        "tokens_path": str(tokens_path),
    }


def collect_gsc_auth_sources(
    sa_path: Path | None = None,
    tokens_path: Path = DEFAULT_OAUTH_TOKENS_PATH,
) -> tuple[list[tuple[str, str]], list[dict[str, str]]]:
    """Return ([(source_label, access_token), ...], errors) across all OAuth accounts + optional SA."""
    sources: list[tuple[str, str]] = []
    errors: list[dict[str, str]] = []

    for alias, entry in sorted(load_oauth_tokens(tokens_path).items()):
        try:
            tok = refresh_oauth_access_token(entry)
            sources.append((f"oauth:{alias} ({entry.get('email', alias)})", tok))
        except Exception as exc:
            errors.append({"source": f"oauth:{alias}", "error": str(exc)})

    try:
        resolved_sa = resolve_service_account_path(sa_path)
        sa_tok, client_email = get_gsc_access_token(resolved_sa)
        sources.append((f"sa:{client_email}", sa_tok))
    except FileNotFoundError:
        if not sources:
            raise
    except Exception as exc:
        errors.append({"source": "service_account", "error": str(exc)})

    return sources, errors


def merge_gsc_sources(
    source_props: list[tuple[str, str, dict[str, str]]],
) -> dict[str, tuple[str, str, str]]:
    """Merge {domain: (site_url, access_token, source_label)} preferring sc-domain:."""
    merged: dict[str, tuple[str, str, str]] = {}
    for source_label, tok, props in source_props:
        for domain, site_url in props.items():
            if domain not in merged or (
                site_url.startswith("sc-domain:") and not merged[domain][0].startswith("sc-domain:")
            ):
                merged[domain] = (site_url, tok, source_label)
    return merged


def build_segment_payload(
    segments: list[tuple[str, str]], curr: dict[str, Any], prev: dict[str, Any]
) -> list[dict[str, Any]]:
    out = []
    for name, prefix in segments:
        c = (curr.get("segments") or {}).get(name, {})
        p = (prev.get("segments") or {}).get(name, {})
        out.append(
            {
                "name": name,
                "path_prefix": prefix,
                "found_pages": c.get("found_pages", 0),
                "prev_found_pages": p.get("found_pages", 0),
                "top10_pages": c.get("top10_pages", 0),
                "clicks_7d": c.get("clicks", 0),
                "prev_clicks_7d": p.get("clicks", 0),
                "impressions_7d": c.get("impressions", 0),
                "prev_impressions_7d": p.get("impressions", 0),
            }
        )
    return out


def sync_gsc_portfolio(
    db_path: Path = DEFAULT_DB,
    sa_path: Path | None = None,
    tokens_path: Path = DEFAULT_OAUTH_TOKENS_PATH,
    label: str = "gsc-weekly",
) -> dict[str, Any]:
    sources, errors = collect_gsc_auth_sources(sa_path=sa_path, tokens_path=tokens_path)
    source_props: list[tuple[str, str, dict[str, str]]] = []
    per_source_counts: dict[str, int] = {}

    for source_label, tok in sources:
        try:
            props = list_gsc_properties(tok)
            per_source_counts[source_label] = len(props)
            source_props.append((source_label, tok, props))
        except Exception as exc:
            errors.append({"source": source_label, "error": str(exc)})

    merged = merge_gsc_sources(source_props)
    (prev_start, prev_end), (curr_start, curr_end) = compute_gsc_windows()

    conn = connect(db_path)
    synced: list[dict[str, Any]] = []

    for domain, (site_url, tok, source_label) in sorted(merged.items()):
        try:
            segments = GSC_PATH_SEGMENTS.get(domain)
            curr = query_gsc_window(tok, site_url, curr_start, curr_end, segments)
            prev = query_gsc_window(tok, site_url, prev_start, prev_end, segments)
            sitemap_urls = count_sitemap_urls(domain)
            payload = {
                "domain": domain,
                "gsc_property": site_url,
                "gsc_source": source_label,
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
            if segments:
                payload["gsc_segments"] = build_segment_payload(segments, curr, prev)
            snap_id = record_snapshot(conn, domain, label, payload)
            synced.append({"snapshot_id": snap_id, **payload})
        except Exception as exc:
            errors.append({"domain": domain, "site_url": site_url, "source": source_label, "error": str(exc)})

    conn.close()
    missing = [d for d in sorted(PORTFOLIO_ACCOUNT_MAP) if d not in merged]
    return {
        "sources": per_source_counts,
        "window_curr": [curr_start, curr_end],
        "window_prev": [prev_start, prev_end],
        "authorized_count": len(merged),
        "total_portfolio": max(len(PORTFOLIO_ACCOUNT_MAP), len(merged)),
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
    segment_lines = []
    for r in rows:
        try:
            segs = json.loads(r.get("payload_json") or "{}").get("gsc_segments") or []
        except (TypeError, ValueError):
            segs = []
        for seg in segs:
            segment_lines.append(
                f"| {r['domain']}{seg['path_prefix']} ({seg['name']}) | "
                f"{seg['prev_found_pages']} -> {seg['found_pages']} | {seg['top10_pages']} | "
                f"{seg['impressions_7d']} (prev {seg['prev_impressions_7d']}) | "
                f"{seg['clicks_7d']} (prev {seg['prev_clicks_7d']}) |"
            )
    if segment_lines:
        lines.extend(
            [
                "",
                "Tracked sections:",
                "",
                "| Section | Found in Google (last week -> now) | In top 10 | Impressions (7 days) | Google visits (7 days) |",
                "|---|---|---:|---:|---:|",
                *segment_lines,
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

    p_auth = sub.add_parser("gsc-auth", help="Connect a Google account via OAuth2 (e.g. walter, huw, mediwells)")
    p_auth.add_argument("alias", help="Account alias (e.g. walter, huw, mediwells)")
    p_auth.add_argument("--email", default=None, help="Optional Google email login hint")
    p_auth.add_argument("--client-secret", type=Path, default=None, help="Path to Desktop OAuth client_secret JSON")
    p_auth.add_argument("--tokens", type=Path, default=DEFAULT_OAUTH_TOKENS_PATH)
    p_auth.add_argument("--no-browser", action="store_true", help="Print auth URL without auto-opening browser")

    p_gsc = sub.add_parser("gsc-sync", help="Sync 7d vs prior-7d GSC KPIs across all connected OAuth accounts + SA")
    p_gsc.add_argument("--sa", type=Path, default=None, help="Path to GSC service account JSON")
    p_gsc.add_argument("--tokens", type=Path, default=DEFAULT_OAUTH_TOKENS_PATH)
    p_gsc.add_argument("--label", default="gsc-weekly")
    p_gsc.add_argument("--json", action="store_true", help="Print JSON instead of markdown scorecard")

    sub.add_parser("scorecard", help="Render the latest weekly GSC executive scorecard from SQLite")

    p_miss = sub.add_parser("gsc-missing", help="List active portfolio domains not yet reachable via connected GSC auth")
    p_miss.add_argument("--sa", type=Path, default=None)
    p_miss.add_argument("--tokens", type=Path, default=DEFAULT_OAUTH_TOKENS_PATH)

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
    if args.cmd == "gsc-auth":
        res = run_gsc_oauth_flow(
            alias=args.alias,
            email_hint=args.email,
            client_secret_path=args.client_secret,
            tokens_path=args.tokens,
            open_browser=not args.no_browser,
        )
        print(json.dumps(res, indent=2))
        return 0
    if args.cmd == "gsc-sync":
        res = sync_gsc_portfolio(db_path=args.db, sa_path=args.sa, tokens_path=args.tokens, label=args.label)
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            print(format_weekly_scorecard(load_latest_gsc_rows(args.db), total_portfolio=res["total_portfolio"]))
            if res["sources"]:
                src_line = " | ".join(f"{k}: {v}" for k, v in res["sources"].items())
                print(f"\nConnected sources -> {src_line}")
            if res["missing_domains"]:
                print(
                    f"Unconnected active domains: {len(res['missing_domains'])}/{res['total_portfolio']} "
                    "(run `python3 cadence_tracker.py gsc-auth walter|huw|mediwells` or `gsc-missing`)."
                )
        return 0
    if args.cmd == "scorecard":
        print(format_weekly_scorecard(load_latest_gsc_rows(args.db)))
        return 0
    if args.cmd == "gsc-missing":
        sources, errs = collect_gsc_auth_sources(sa_path=args.sa, tokens_path=args.tokens)
        source_props = []
        for label, tok in sources:
            try:
                source_props.append((label, tok, list_gsc_properties(tok)))
            except Exception as exc:
                errs.append({"source": label, "error": str(exc)})
        merged = merge_gsc_sources(source_props)
        grouped: dict[str, list[str]] = {}
        for dom, meta in sorted(PORTFOLIO_ACCOUNT_MAP.items()):
            if dom not in merged:
                key = f"{meta['chrome_slot']} ({meta['gsc_account']} / CF:{meta['cf_account']})"
                grouped.setdefault(key, []).append(dom)
        print(f"Connected sources: {[s[0] for s in sources]}")
        print(f"Authorized: {len(merged)} / {len(PORTFOLIO_ACCOUNT_MAP)}")
        for group, doms in sorted(grouped.items()):
            print(f"\n{group} — {len(doms)} domains:")
            for dom in doms:
                print(f"  - {dom}")
        if errs:
            print("\nAuth warnings:", errs)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
