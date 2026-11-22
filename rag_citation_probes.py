from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


ENGINE_ENV_KEYS = {
    "perplexity_sonar": "PERPLEXITY_API_KEY",
    "tavily": "TAVILY_API_KEY",
    "brave": "BRAVE_API_KEY",
    "exa": "EXA_API_KEY",
    "gemini_grounding": "GEMINI_API_KEY",
}


def _norm_host(url: str) -> str:
    value = (url or "").strip().lower()
    if not value:
        return ""
    parsed = urllib.parse.urlparse(value if "://" in value else f"https://{value}")
    return (parsed.hostname or "").removeprefix("www.")


def _domain_cited(urls: list[str], target_domain: str) -> list[str]:
    target = _norm_host(target_domain)
    if not target:
        return []
    return [u for u in urls if _norm_host(u) == target or _norm_host(u).endswith("." + target)]


def _http_json(url: str, *, method: str = "GET", headers: dict[str, str] | None = None, payload: dict[str, Any] | None = None, timeout: int = 25) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req_headers = {"Accept": "application/json", **(headers or {})}
    if data is not None:
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def probe_perplexity_sonar(question: str, target_domain: str, api_key: str | None = None) -> dict[str, Any]:
    key = api_key or os.environ.get("PERPLEXITY_API_KEY", "").strip()
    if not key:
        return {"engine": "perplexity_sonar", "status": "not_configured", "env_key": "PERPLEXITY_API_KEY", "cited": False, "citations": []}
    try:
        res = _http_json(
            "https://api.perplexity.ai/chat/completions",
            method="POST",
            headers={"Authorization": f"Bearer {key}"},
            payload={
                "model": "sonar",
                "messages": [{"role": "user", "content": question}],
                "temperature": 0.1,
            },
        )
        citations = [str(u) for u in (res.get("citations") or []) if u]
        matched = _domain_cited(citations, target_domain)
        answer = ((res.get("choices") or [{}])[0].get("message") or {}).get("content", "")
        return {
            "engine": "perplexity_sonar",
            "status": "ok",
            "cited": bool(matched),
            "matched_urls": matched,
            "citations": citations[:12],
            "answer_excerpt": answer[:300],
        }
    except Exception as exc:
        return {"engine": "perplexity_sonar", "status": "error", "error": str(exc), "cited": False, "citations": []}


def probe_tavily(question: str, target_domain: str, api_key: str | None = None) -> dict[str, Any]:
    key = api_key or os.environ.get("TAVILY_API_KEY", "").strip()
    if not key:
        return {"engine": "tavily", "status": "not_configured", "env_key": "TAVILY_API_KEY", "cited": False, "citations": []}
    try:
        res = _http_json(
            "https://api.tavily.com/search",
            method="POST",
            payload={
                "api_key": key,
                "query": question,
                "search_depth": "advanced",
                "include_answer": True,
                "max_results": 10,
            },
        )
        citations = [str(item.get("url")) for item in (res.get("results") or []) if item.get("url")]
        matched = _domain_cited(citations, target_domain)
        return {
            "engine": "tavily",
            "status": "ok",
            "cited": bool(matched),
            "matched_urls": matched,
            "citations": citations[:10],
            "answer_excerpt": str(res.get("answer") or "")[:300],
        }
    except Exception as exc:
        return {"engine": "tavily", "status": "error", "error": str(exc), "cited": False, "citations": []}


def probe_brave(question: str, target_domain: str, api_key: str | None = None) -> dict[str, Any]:
    key = api_key or os.environ.get("BRAVE_API_KEY", "").strip()
    if not key:
        return {"engine": "brave", "status": "not_configured", "env_key": "BRAVE_API_KEY", "cited": False, "citations": []}
    try:
        qs = urllib.parse.urlencode({"q": question, "count": 10})
        res = _http_json(
            f"https://api.search.brave.com/res/v1/web/search?{qs}",
            method="GET",
            headers={"X-Subscription-Token": key},
        )
        web_results = (res.get("web") or {}).get("results") or []
        citations = [str(item.get("url")) for item in web_results if item.get("url")]
        matched = _domain_cited(citations, target_domain)
        return {
            "engine": "brave",
            "status": "ok",
            "cited": bool(matched),
            "matched_urls": matched,
            "citations": citations[:10],
            "answer_excerpt": str(web_results[0].get("description") or "")[:300] if web_results else "",
        }
    except Exception as exc:
        return {"engine": "brave", "status": "error", "error": str(exc), "cited": False, "citations": []}


def probe_gemini_grounding(question: str, target_domain: str, api_key: str | None = None) -> dict[str, Any]:
    key = api_key or os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return {"engine": "gemini_grounding", "status": "not_configured", "env_key": "GEMINI_API_KEY", "cited": False, "citations": []}
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={urllib.parse.quote(key)}"
        res = _http_json(
            url,
            method="POST",
            payload={
                "contents": [{"parts": [{"text": question}]}],
                "tools": [{"google_search": {}}],
            },
        )
        cand = (res.get("candidates") or [{}])[0]
        meta = cand.get("groundingMetadata") or {}
        chunks = meta.get("groundingChunks") or []
        citations: list[str] = []
        titles: list[str] = []
        for ch in chunks:
            web = ch.get("web") or {}
            if web.get("uri"):
                citations.append(str(web["uri"]))
            if web.get("title"):
                titles.append(str(web["title"]))
        target = _norm_host(target_domain)
        matched = _domain_cited(citations, target_domain)
        if not matched and target:
            matched = [t for t in titles if target in t.lower()]
        parts = (cand.get("content") or {}).get("parts") or []
        answer = " ".join(str(p.get("text") or "") for p in parts).strip()
        return {
            "engine": "gemini_grounding",
            "status": "ok",
            "cited": bool(matched),
            "matched_urls": matched,
            "citations": citations[:10],
            "source_domains": titles[:10],
            "answer_excerpt": answer[:300],
        }
    except Exception as exc:
        return {"engine": "gemini_grounding", "status": "error", "error": str(exc), "cited": False, "citations": []}


def probe_exa(question: str, target_domain: str, api_key: str | None = None) -> dict[str, Any]:
    key = api_key or os.environ.get("EXA_API_KEY", "").strip()
    if not key:
        return {"engine": "exa", "status": "not_configured", "env_key": "EXA_API_KEY", "cited": False, "citations": []}
    try:
        res = _http_json(
            "https://api.exa.ai/search",
            method="POST",
            headers={"x-api-key": key},
            payload={
                "query": question,
                "type": "auto",
                "numResults": 10,
                "contents": {"highlights": {"numSentences": 2}},
            },
        )
        results = res.get("results") or []
        citations = [str(item.get("url")) for item in results if item.get("url")]
        matched = _domain_cited(citations, target_domain)
        excerpt = ""
        if results:
            highlights = results[0].get("highlights") or []
            excerpt = str(highlights[0] if highlights else results[0].get("title") or "")[:300]
        return {
            "engine": "exa",
            "status": "ok",
            "cited": bool(matched),
            "matched_urls": matched,
            "citations": citations[:10],
            "answer_excerpt": excerpt,
        }
    except Exception as exc:
        return {"engine": "exa", "status": "error", "error": str(exc), "cited": False, "citations": []}


PROBES = {
    "perplexity_sonar": probe_perplexity_sonar,
    "tavily": probe_tavily,
    "brave": probe_brave,
    "exa": probe_exa,
    "gemini_grounding": probe_gemini_grounding,
}


def probe_rag_citations(question: str, target_domain: str, engines: list[str] | None = None) -> dict[str, Any]:
    selected = engines or list(PROBES.keys())
    results = [PROBES[name](question, target_domain) for name in selected if name in PROBES]
    configured = [r for r in results if r["status"] != "not_configured"]
    cited_by = [r["engine"] for r in results if r.get("cited")]
    missing_keys = [r["env_key"] for r in results if r["status"] == "not_configured" and r.get("env_key")]
    return {
        "question": question,
        "target_domain": _norm_host(target_domain),
        "engines_probed": len(configured),
        "engines_cited": cited_by,
        "missing_infisical_keys": missing_keys,
        "results": results,
    }


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python3 rag_citation_probes.py <question> <target_domain>", file=sys.stderr)
        sys.exit(2)
    print(json.dumps(probe_rag_citations(sys.argv[1], sys.argv[2]), indent=2))
