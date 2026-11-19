"""Normalize saved Google-snippet benchmark receipts into comparable observations."""
from datetime import datetime
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from scripts.run_question_benchmark import owned


NO_RETRIEVAL = {"pending", "search_failed", "no_usable_sources"}
ANSWER_STATES = {"completed", "answer_failed", "incomplete_answer", "invalid_citation"}
BASELINE = Path(__file__).resolve().parents[1] / "docs/inputs/callfinix-buyer-questions-v1.json"


def _required_text(row, key):
    value = row.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing benchmark {key}")
    return value


def _verified_score(row, key, expected):
    if key in row and row[key] is not expected:
        raise ValueError(f"Benchmark {key} does not match its evidence")
    return int(expected)


def governor_rows(path, domain, brand, legacy=False):
    rows = json.loads(path.read_text())
    if not isinstance(rows, list) or not rows or not isinstance(brand, str) or not brand.strip():
        raise ValueError("A nonempty question receipt and brand are required")
    if legacy:
        baseline = json.loads(BASELINE.read_text())
        if domain != baseline["domain"] or brand.casefold() != baseline["brand"].casefold():
            raise ValueError("Legacy input is limited to the Callfinix buyer benchmark")
        known_questions = {item["question"] for item in baseline["questions"]}

    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid benchmark row")
        question = _required_text(row, "question")
        if question in seen:
            raise ValueError("Duplicate benchmark question in a single run")
        seen.add(question)
        if legacy:
            if question not in known_questions or "domain" in row or "status" in row:
                raise ValueError("Unexpected legacy benchmark format or question")
            config, status = baseline, "completed"
        else:
            if row.get("domain") != domain or _required_text(row, "brand").casefold() != brand.casefold():
                raise ValueError("Benchmark domain or brand mismatch")
            config, status = row, row.get("status")
            if status in NO_RETRIEVAL:
                continue
            if status not in ANSWER_STATES:
                raise ValueError("Unknown question observation status")
        country = _required_text(config, "country")
        depth = config.get("depth")
        if not re.fullmatch(r"[a-z]{2}", country) or type(depth) is not int or not 1 <= depth <= 10:
            raise ValueError("Invalid search country or depth")
        label = _required_text(config, "question_set") + " " + _required_text(config, "version")
        method = f"Google snippets | {country.upper()} | depth {depth} | {label}"
        try:
            day = datetime.strptime(_required_text(row, "time_utc"), "%Y%m%d%H%M%S").date().isoformat()
        except ValueError as exc:
            raise ValueError("Invalid benchmark UTC time") from exc
        hits = row.get("sources")
        if row.get("search_status") != 200 or not isinstance(hits, list) or not 0 < len(hits) <= depth:
            raise ValueError("Missing or inconsistent search evidence")
        urls = []
        for hit in hits:
            if not isinstance(hit, dict):
                raise ValueError("Invalid search result")
            url = _required_text(hit, "url")
            parsed = urlsplit(url)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError("Invalid retrieved URL")
            urls.append(url)
        scope = dict(denominator=1, start_date=day, end_date=day, scope=question)
        retrieved = any(owned(url, domain) for url in urls)
        yield dict(scope, metric="aeo_retrieval", method=method, numerator=_verified_score(row, "retrieved", retrieved))
        if status in {"answer_failed", "incomplete_answer"}:
            continue
        model = _required_text(row, "actual_model")
        answer = _required_text(row, "answer")
        if not legacy and row.get("answer_status") != 200:
            raise ValueError("Missing successful inference status")
        answer_method = f"Governor {method} | {model} | brand={brand.casefold()}"
        mentioned = bool(re.search(r"\b" + re.escape(brand) + r"\b", answer, re.I))
        key = "callfinix_mentioned" if legacy else "mentioned"
        yield dict(scope, metric="aeo_mention", method=answer_method, numerator=_verified_score(row, key, mentioned))
        cited_urls = row.get("cited_urls")
        if not isinstance(cited_urls, list) or any(c not in urls for c in cited_urls):
            raise ValueError("Citations must refer to retrieved evidence")
        indices = list(dict.fromkeys(int(n) for n in re.findall(r"\[(\d+)\]", answer)))
        if status == "invalid_citation":
            continue
        if any(n < 1 or n > len(urls) for n in indices) or cited_urls != [urls[n-1] for n in indices]:
            raise ValueError("Saved citations do not match numbered citations in the answer")
        cited = any(owned(url, domain) for url in cited_urls)
        key = "callfinix_cited" if legacy else "cited"
        yield dict(scope, metric="aeo_citation", method=answer_method, numerator=_verified_score(row, key, cited))
