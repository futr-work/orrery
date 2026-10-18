"""Readable scan export from Orrery's own derived findings; no external analysis."""
from __future__ import annotations

import html
import urllib.parse
from typing import Any


def _text(value: Any) -> str:
    return html.escape(str(value if value is not None else "Unknown"), quote=True)


def _link(url: Any, label: Any = None) -> str:
    value = str(url or "")
    parsed = urllib.parse.urlsplit(value)
    name = _text(label if label is not None else value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        return name
    return f'<a href="{_text(value)}" target="_blank" rel="noreferrer">{name}</a>'


def render_scan_report(scan: dict[str, Any]) -> str:
    advice = scan.get("recommendations") or {}
    depth = advice.get("analysis_depth") or {}
    navigation = depth.get("navigation") or {}
    content = depth.get("content") or {}
    pages = scan.get("pages") or []
    coverage = scan.get("coverage") or {}
    complete = coverage.get("complete") is True
    active = scan.get("status") in {"queued", "running"}
    actions = [] if active else advice.get("actions") or []
    findings = scan.get("findings") or []
    site = urllib.parse.urlsplit(str(scan.get("url") or "")).hostname or "Website"
    coverage_label = "Crawl in progress" if active else "Discovered HTML crawl complete" if complete else "Incomplete or unknown crawl coverage"
    html_parts = [f'<header><p class="eyebrow">Orrery website report</p><h1>{_text(site)}</h1><p>{_text(coverage_label)}</p><p class="muted">Captured {_text(scan.get("completed_at") or scan.get("created_at"))} · Scan {_text(scan.get("id"))}</p><a href="/">Open Orrery</a></header>']
    html_parts.append('<section><h2>Summary</h2><div class="metrics">' + ''.join(f'<div><strong>{_text(value)}</strong><span>{_text(label)}</span></div>' for label, value in [("Pages checked", coverage.get("checked", len(pages))), ("Pending URLs", coverage.get("remaining")), ("Fetch failures", coverage.get("failed")), ("Recommended actions", len(actions))]) + '</div><p>Recommendations below come from captured site evidence and Orrery&#39;s versioned checks. A completed crawl is not a complete SEO or AI-visibility evaluation.</p></section>')
    nav_counts = f"{navigation.get('reachable')} reachable; {navigation.get('disconnected')} without a path" if navigation.get('status') == 'complete' else 'Reachability not established'
    html_parts.append(f'<section><h2>What Orrery checked</h2><div class="grid"><article><h3>Metadata</h3><p>{len(pages)} captured page records</p><p>Raw titles, headings, canonical fields and structured-data syntax.</p></article><article><h3>Captured navigation</h3><p>{_text(navigation.get("status", "unknown"))} · {_text(nav_counts)}</p><p>{_text(navigation.get("reason", "Link completeness is unknown."))}</p></article><article><h3>Captured content review</h3><p>{_text(content.get("status", "unknown"))} · {_text(content.get("pages"))} pages</p><p>{_text(content.get("reason", "Content review has not run."))}</p></article></div><p class="muted">Analysis version: {_text(depth.get("version", "legacy"))}. Existing captured evidence stays unchanged.</p><h3>Not run</h3><ul>' + ''.join('<li>' + _text(item) + '</li>' for item in depth.get('not_run', ["Rendered functionality", "Google indexing and search traffic", "Live answer-engine visibility"])) + '</ul></section>')
    html_parts.append('<section><h2>Prioritized actions</h2>')
    if not actions:
        html_parts.append('<p>No issues were flagged by the checks performed.' + (' Crawl and analysis are still in progress.' if active else ' Review the unchecked areas above before concluding the site needs no work.') + '</p>')
    for index, action in enumerate(actions, 1):
        kind = str(action.get("observation_status") or "review_proposal").replace('_', ' ')
        html_parts.append(f'<article class="action"><p class="eyebrow">Action {index} · {_text(kind)}</p><h3>{_text(action.get("title"))}</h3><p><strong>Why:</strong> {_text(action.get("reason") or action.get("problem"))}</p><p><strong>Change:</strong> {_text(action.get("proposed_action"))}</p><p><strong>Verify:</strong> {_text(action.get("verification_plan"))}</p><details><summary>Evidence and affected pages</summary><ul>')
        for evidence in action.get("evidence") or []:
            html_parts.append('<li>' + _link(evidence.get('url')) + ' · ' + _text(evidence.get('field')) + ': ' + _text(evidence.get('observed')) + '</li>')
        html_parts.append('</ul><p>Affected pages:</p><ul>' + ''.join('<li>'+_link(url)+'</li>' for url in action.get('affected_urls', [])) + '</ul></details><p class="muted">Search, citation and conversion impact: unmeasured.</p></article>')
    html_parts.append('</section><section><h2>Recorded raw findings</h2><ul>' + ''.join('<li><strong>'+_text(item.get('title'))+'</strong>: '+_text(item.get('summary'))+'</li>' for item in findings) + '</ul></section>')
    html_parts.append('<section><h2>Coverage and scope</h2><p>' + ' · '.join(_text(key)+': '+_text(coverage.get(key)) for key in ('discovered', 'checked', 'remaining', 'failed', 'blocked', 'skipped', 'sitemaps_checked')) + '</p><p>Query variants and filtered URLs may be excluded. JavaScript-only navigation and private pages are outside this capture. Graph findings describe paths among captured HTML pages, not Google indexing. Content review proposals do not establish false claims, duplicate-content penalties or missing material outside captured passages.</p></section>')
    html_parts.append('<section><h2>Page inventory</h2><details><summary>Show all '+str(len(pages))+' page records</summary><div class="table-wrap"><table><thead><tr><th>Page</th><th>HTTP</th><th>Body words</th><th>Title</th></tr></thead><tbody>')
    for page in pages:
        html_parts.append('<tr><td>'+_link(page.get('url'))+'</td><td>'+_text(page.get('status_code'))+'</td><td>'+_text((page.get('content_evidence') or {}).get('word_count'))+'</td><td>'+_text(page.get('title'))+'</td></tr>')
    html_parts.append('</tbody></table></div></details></section>')
    style = """*{box-sizing:border-box}body{margin:0;background:#f5f7fa;color:#172137;font:16px/1.6 -apple-system,BlinkMacSystemFont,Segoe UI,sans-serif}main{max-width:1120px;margin:auto;padding:32px 24px 64px;min-width:0}h1{font-size:38px;line-height:1.15;overflow-wrap:anywhere}h2{font-size:24px;line-height:1.3}h3{font-size:18px;line-height:1.4}.eyebrow{color:#3158d5;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:1px}.muted{color:#586579;font-size:13px}section{background:white;border:1px solid #e0e5ed;border-radius:12px;padding:24px;margin:20px 0;min-width:0}.grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:20px}.grid>*{min-width:0}.metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}.metrics strong{display:block;font-size:30px}.metrics span{display:block;font-size:13px;color:#586579}.action{padding:20px 0;border-top:1px solid #e0e5ed;overflow-wrap:anywhere}.action:first-of-type{border-top:0}a{color:#3158d5;overflow-wrap:anywhere}details{margin:14px 0}summary{cursor:pointer;font-weight:600}.table-wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px}td,th{text-align:left;padding:10px;border-bottom:1px solid #e0e5ed;vertical-align:top;overflow-wrap:anywhere}td:first-child{min-width:220px}p,li{overflow-wrap:anywhere}@media(max-width:680px){main{padding:20px 16px}.grid{grid-template-columns:minmax(0,1fr)}.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}section{padding:18px}h1{font-size:30px}}@media print{body{background:white;font-size:11px}main{padding:0}.action{break-inside:avoid}h2,h3{break-after:avoid}section{border-radius:0;padding:14px}.grid{display:block}.table-wrap{overflow:visible}}"""
    return '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+_text(site)+' | Orrery scan report</title><style>'+style+'</style></head><body><main>'+''.join(html_parts)+'</main></body></html>'
