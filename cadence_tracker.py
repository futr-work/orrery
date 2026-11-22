#!/usr/bin/env python3
"""Orrery recurring baseline & weekly cadence tracker (SQLite-backed).

Stores Day-0 and weekly snapshots (GSC metrics, 5-engine RAG citation probes,
humanization scores, and RAG chunkability) inside Orrery's data directory:
  ~/Library/Application Support/Orrery/cadence_baselines.sqlite
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import rag_citation_probes
import recommendations

DEFAULT_DB = Path.home() / "Library" / "Application Support" / "Orrery" / "cadence_baselines.sqlite"

DEFAULT_TARGETS: dict[str, list[tuple[str, str]]] = {
    # Huw Cloudflare account (verified active zones)
    "mediwells.com": [
        ("https://mediwells.com/resources/glp-1-eating-plan-what-to-eat/", "GLP-1 eating plan what to eat"),
        ("https://mediwells.com/resources/protein-and-muscle-preservation-on-glp-1/", "protein and muscle preservation on GLP-1"),
        ("https://mediwells.com/resources/strength-training-and-exercise-routine-on-glp-1/", "strength training exercise routine on GLP-1"),
        ("https://mediwells.com/resources/foods-to-limit-and-nausea-friendly-meals-on-glp-1/", "foods to limit nausea friendly meals on GLP-1"),
        ("https://mediwells.com/resources/oral-wegovy-vs-injectable-wegovy/", "oral Wegovy vs injectable Wegovy"),
        ("https://mediwells.com/resources/glp-1-cost-insurance-vs-cash-pay-breakdown/", "GLP-1 weight loss cost insurance vs cash pay"),
    ],
    "quoteotter.com": [
        ("https://quoteotter.com/", "compare insurance quotes online"),
    ],
    "callexchange.io": [
        ("https://callexchange.io/", "pay per call marketplace TCPA consent verification"),
    ],
    "pearlfinancing.com": [
        ("https://pearlfinancing.com/", "small business and personal financing options"),
    ],
    "heritagefamilysolutions.com": [
        ("https://heritagefamilysolutions.com/", "final expense and family life insurance options"),
    ],
    "assuredfinalexpense.com": [
        ("https://assuredfinalexpense.com/", "final expense life insurance burial coverage quotes"),
    ],
    "healthcoveragepros.com": [
        ("https://healthcoveragepros.com/", "under 65 affordable health insurance plans"),
    ],
    "rxrev.com": [
        ("https://rxrev.com/", "telehealth prescription and pharmacy revenue platform"),
    ],
    # Walter Cloudflare account (verified active zones)
    "brazenkitchen.com": [
        ("https://brazenkitchen.com/vitamix-6300-review-is-the-vitamix-6300-good-youll-see/", "Vitamix 6300 review"),
        ("https://brazenkitchen.com/vitamix-5200-vs-vitamix-7500/", "Vitamix 5200 vs 7500"),
        ("https://brazenkitchen.com/8-easy-food-blender-tips/", "best blender setup tips"),
    ],
    "futr.work": [
        ("https://futr.work/", "autonomous AI agent pods and workflows"),
    ],
    "5bestsupplements.com": [
        ("https://5bestsupplements.com/", "best daily health supplements compared"),
    ],
    "golfinggurus.com": [
        ("https://golfinggurus.com/", "golf clubs and gear buying guides"),
    ],
    "nailfungusalert.com": [
        ("https://nailfungusalert.com/", "toenail fungus treatment options guide"),
    ],
    "backflowfittings.com": [
        ("https://backflowfittings.com/", "backflow preventer testing and fittings guide"),
    ],
    "solarpowersurvey.com": [
        ("https://solarpowersurvey.com/", "residential solar panel eligibility and savings survey"),
    ],
    "redcloudventures.co": [
        ("https://redcloudventures.co/", "Red Cloud Ventures digital portfolio"),
    ],
    # Netlify / Walter GSC verified owned
    "birthverse.com": [
        ("https://birthverse.com/", "life path and birth chart calculator"),
    ],
}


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
    conn.commit()
    return conn


def record_snapshot(conn: sqlite3.Connection, domain: str, label: str, payload: dict[str, Any], captured_at: str | None = None) -> int:
    ts = captured_at or datetime.now(timezone.utc).isoformat()
    cur = conn.execute(
        """
        INSERT INTO cadence_snapshots (
            domain, captured_at, label, sitemap_urls, gsc_clicks, gsc_impressions,
            gsc_indexed, gsc_not_indexed, engines_probed, urls_cited, payload_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            domain,
            ts,
            label,
            payload.get("sitemap_urls"),
            payload.get("gsc_3m_clicks"),
            payload.get("gsc_3m_impressions"),
            payload.get("gsc_indexed_pages"),
            payload.get("gsc_not_indexed_pages"),
            payload.get("engines_probed"),
            payload.get("urls_cited"),
            json.dumps(payload, sort_keys=True),
        ),
    )
    conn.commit()
    return int(cur.lastrowid)


def run_cadence(domain: str, db_path: Path = DEFAULT_DB, label: str = "weekly") -> dict[str, Any]:
    targets = DEFAULT_TARGETS.get(domain, [(f"https://{domain}/", domain)])
    pages = []
    urls_cited = 0
    engines_probed = 0
    sitemap_urls = None
    try:
        sm_req = urllib.request.Request(f"https://{domain}/sitemap.xml", headers={"User-Agent": "OrreryCadence/1.0"})
        sm_xml = urllib.request.urlopen(sm_req, timeout=10).read().decode("utf-8", errors="ignore")
        sitemap_urls = len(re.findall(r"<loc>", sm_xml))
    except Exception:
        sitemap_urls = None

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
        pages.append({
            "url": url,
            "query": query,
            "fetch_status": fetch_status,
            "words": hum["word_count"],
            "humanize_score": hum["humanization_score"],
            "rag_score": rag["rag_score"],
            "engines_cited": probe["engines_cited"],
        })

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
    return 1


if __name__ == "__main__":
    sys.exit(main())
